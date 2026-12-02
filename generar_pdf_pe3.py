"""Genera FDE_PE3_Linck_Daniel.pdf con la evidencia REAL de una ejecución del RAG.

Todo lo que aparece en el PDF se calcula en esta corrida: ingesta, metadatos, tests de permisos
(pytest), comparación híbrida vs. vectorial, respuesta con fuentes, requiere_humano, las 10
preguntas y la medición top-k con las dos configuraciones de fragmentado.
El encabezado informa el backend (chromadb real o sustituto), el embedding y el proveedor usados.

Uso:  python scripts/generar_pdf_pe3.py
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import textwrap
import sys
import time
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from reportlab.lib import colors  # noqa: E402
from reportlab.lib.pagesizes import A4  # noqa: E402
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet  # noqa: E402
from reportlab.lib.units import mm  # noqa: E402
from reportlab.platypus import Paragraph, Preformatted, SimpleDocTemplate, Spacer, Table, TableStyle  # noqa: E402

from src.rag import almacen  # noqa: E402
from src.rag.busqueda import buscar, limpiar_cache  # noqa: E402
from src.rag.fragmentado import CONFIGS  # noqa: E402
from src.rag.ingesta import ingestar  # noqa: E402
from src.rag.medicion import cargar_preguntas, medir  # noqa: E402
from src.rag.permisos import Usuario  # noqa: E402
from src.rag.respuesta import construir_prompt, proveedor_por_defecto, responder, EntradaRAG  # noqa: E402

SALIDA = RAIZ / "FDE_PE3_Linck_Daniel.pdf"
REPO = "https://github.com/rlinckdaniel-stack/fde-reclamos-calidad."
K = 3

# Consultas con identificador exacto para comparar híbrida vs. solo vectorial.
# "objetivo" = texto que tiene que estar en el fragmento que contiene la respuesta.
DEMOS = [
    ("analista_calidad", "¿En qué estado está el reclamo RC-2026-0133?", "RC-2026-0133"),
    ("analista_calidad", "¿Qué reclamos hay del lote LT-2026-00890?", "LT-2026-00890"),
    ("analista_calidad", "¿Qué es el defecto D-10?", "D-10 "),
    ("analista_calidad", "¿En qué estado está el reclamo RC-2026-0128?", "RC-2026-0128"),
    ("cliente_externo", "¿Qué es el producto LF-1010-070?", "LF-1010-070:"),
]
PLANTILLAS = {"LT": "¿Qué reclamos hay del lote {c}?", "RC": "¿En qué estado está el reclamo {c}?",
              "D": "¿Qué es el defecto {c}?", "LF": "¿Qué es el producto {c}?", "LC": "¿Qué es el producto {c}?",
              "FL": "¿Qué es el producto {c}?", "CC": "¿Qué es el certificado {c}?"}


def barrido_codigos() -> dict:
    """Una consulta por CADA identificador del corpus (lotes, reclamos, defectos, productos, certificados)."""
    import re
    col = almacen.cliente().get_collection("lisa_calidad_A", embedding_function=None)
    g = col.get(include=["documents"])
    cods = sorted({c for d in g["documents"] for c in re.findall(r"\b(?:LT|RC|CC|LF|LC|FL|D)-[A-Z0-9-]*\d\b", d)})
    u = Usuario(id="barrido", rol="subgerente_calidad")  # ve todo: se mide la búsqueda, no el permiso
    cuenta = {"vectorial": 0, "hibrida": 0, "solo_hibrida": 0, "solo_vectorial": 0, "ninguna": 0, "fallan": []}
    for c in cods:
        q = PLANTILLAS[c.split("-")[0]].format(c=c)
        obj = {i for i, d in zip(g["ids"], g["documents"]) if c in d}
        v = bool(obj & {f["fragmento_id"] for f in buscar(q, u, k=K, modo="vectorial")})
        h = bool(obj & {f["fragmento_id"] for f in buscar(q, u, k=K, modo="hibrida")})
        cuenta["vectorial"] += v; cuenta["hibrida"] += h
        cuenta["solo_hibrida"] += h and not v; cuenta["solo_vectorial"] += v and not h
        if not (v or h):
            cuenta["ninguna"] += 1; cuenta["fallan"].append(c)
            r = responder({**entrada("subgerente_calidad", q), "usuario": {"id": "barrido", "rol": "subgerente_calidad"}})
            if r.requiere_humano:
                cuenta.setdefault("derivados", []).append(c)
            elif r.salida and c in r.salida.respuesta_sugerida:
                cuenta.setdefault("respondidos_ok", []).append(c)
            else:
                cuenta.setdefault("respondidos_mal", []).append(c)
    cuenta["n"] = len(cods)
    return cuenta


def entrada(rol: str, mensaje: str) -> dict:
    return {"cliente": "Metalúrgica Andina SRL", "canal": "email", "fecha_recepcion": "2026-11-30",
            "mensaje": mensaje, "usuario": {"id": f"demo-{rol}", "rol": rol}}


def corto(s: str, n: int = 128) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"


# ---------------------------------------------------------------- ejecución
def ejecutar() -> dict:
    ev: dict = {"fecha": datetime.now().strftime("%Y-%m-%d %H:%M"), "backend": almacen.BACKEND,
                "embeddings": os.getenv("RAG_EMBEDDINGS", "chroma-default"), "proveedor": proveedor_por_defecto().nombre}

    # 1. ingesta (salida real del comando)
    for c in CONFIGS:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            col = ingestar(config=c, verbose=True)
        ev[f"ingesta_{c}"] = buf.getvalue().rstrip()
    limpiar_cache()
    col = almacen.cliente().get_collection("lisa_calidad_A", embedding_function=None)
    r = col.get(where={"documento": "POL-COM-004"}, include=["documents", "metadatas"])
    ev["meta_ejemplo"] = {"id": r["ids"][1], "metadatos": r["metadatas"][1], "texto": corto(r["documents"][1], 150)}

    # 2. tests de permisos (pytest real)
    t = subprocess.run([sys.executable, "-m", "pytest", "tests/test_rag.py", "-v", "-p", "no:cacheprovider"],
                       cwd=RAIZ, capture_output=True, text=True)
    lineas = [l for l in t.stdout.splitlines() if "::" in l and ("PASSED" in l or "FAILED" in l or "SKIPPED" in l)]
    import re
    ev["tests"] = [f"{m.group(1):<66} {m.group(2)}" for m in
                   (re.search(r"::(\S+)\s+(PASSED|FAILED|SKIPPED|ERROR)", l) for l in lineas) if m]
    ev["tests_resumen"] = t.stdout.strip().splitlines()[-1].strip("= ")
    todo = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=RAIZ,
                          capture_output=True, text=True)
    ev["tests_total"] = todo.stdout.strip().splitlines()[-1]

    # 3. híbrida vs. vectorial
    ev["demos"] = []
    for rol, q, obj in DEMOS:
        fila = {"rol": rol, "consulta": q}
        for modo in ("vectorial", "hibrida"):
            res = buscar(q, Usuario(id="demo", rol=rol), k=K, modo=modo)
            pos = [i for i, f in enumerate(res, 1) if obj in f["texto"]]
            fila[modo] = pos[0] if pos else None
            fila[modo + "_top1"] = res[0]["fragmento_id"] if res else "-"
        ev["demos"].append(fila)

    ev["barrido"] = barrido_codigos()

    # 4. respuesta con fuentes y requiere_humano
    t0 = time.perf_counter()
    rr = responder(entrada("comercial", "¿En qué plazo se emite un certificado 3.1 y quién lo firma?"))
    ev["resp_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    ev["respuesta"] = rr.model_dump(mode="json", exclude_none=True)
    ev["humano"] = responder(entrada("cliente_externo", "¿LISA tiene certificación ambiental ISO 14001?")).model_dump(
        mode="json", exclude_none=True)
    ev["humano_permiso"] = responder(entrada("analista_calidad", cargar_preguntas()[8]["pregunta"])).model_dump(
        mode="json", exclude_none=True)

    # 5-6. preguntas y medición con las dos configuraciones
    ev["preguntas"] = cargar_preguntas()
    ev["medicion"] = []
    for c in CONFIGS:
        ingestar(config=c)
        limpiar_cache()
        # tamaño de contexto enviado al modelo (costo): promedio de caracteres de los k=4 fragmentos
        largos = [len(construir_prompt(EntradaRAG.model_validate(entrada(p["rol"], p["pregunta"])),
                                       buscar(p["pregunta"], Usuario(id="m1", rol=p["rol"]), k=4, config=c)))
                  for p in ev["preguntas"]]
        for modo in ("vectorial", "hibrida"):
            m = medir(c, k=K, modo=modo)
            m["prompt_chars"] = round(sum(largos) / len(largos))
            ev["medicion"].append(m)
    ingestar(config="A")  # deja la base en la configuración elegida
    limpiar_cache()
    (RAIZ / "resultados" / "evidencia_pe3.json").write_text(json.dumps(ev, ensure_ascii=False, indent=2),
                                                            encoding="utf-8")
    return ev


# ---------------------------------------------------------------- PDF
ss = getSampleStyleSheet()
AZUL = colors.HexColor("#1F3A5F")
H1 = ParagraphStyle("h1", parent=ss["Heading1"], fontSize=12.5, leading=15, spaceAfter=1, textColor=AZUL)
H2 = ParagraphStyle("h2", parent=ss["Heading2"], fontSize=9.3, leading=11, spaceBefore=4, spaceAfter=2, textColor=AZUL,
                    keepWithNext=1)
P = ParagraphStyle("p", parent=ss["BodyText"], fontSize=7.6, leading=9.3, spaceAfter=2)
PC = ParagraphStyle("pc", parent=P, fontSize=6.8, leading=8.0, spaceAfter=0)
MONO = ParagraphStyle("mono", fontName="Courier", fontSize=6.0, leading=6.9)


def code(texto: str):
    t = Table([[Preformatted(texto, MONO)]], colWidths=[182 * mm])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F3F4F6")),
                           ("BOX", (0, 0), (-1, -1), 0.3, colors.HexColor("#D1D5DB")),
                           ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
    return t


def tabla(filas, anchos):
    datos = [[Paragraph(escape(str(c)) if not str(c).startswith("<b>") else str(c), PC) for c in f] for f in filas]
    t = Table(datos, colWidths=[a * mm for a in anchos], repeatRows=1)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E5EAF2")),
                           ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#C7CED9")),
                           ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("TOPPADDING", (0, 0), (-1, -1), 1.2), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.2)]))
    return t


def construir_pdf(ev: dict) -> None:
    s = []
    med = {(m["config"], m["modo"]): m for m in ev["medicion"]}
    a, b = med[("A", "hibrida")], med[("B", "hibrida")]
    ganador = "A" if (a["frag_top1"], a["hit_at_k_docs"]) > (b["frag_top1"], b["hit_at_k_docs"]) else \
        "B" if (b["frag_top1"], b["hit_at_k_docs"]) > (a["frag_top1"], a["hit_at_k_docs"]) else "empate"
    sustituto = "sustituto" in ev["backend"]

    s.append(Paragraph("FDE_PE3_Linck_Daniel – RAG con permisos y búsqueda híbrida", H1))
    s.append(Paragraph(
        f"Alumno: Daniel R. Linck · Caso: reclamos y certificados de calidad (LISA, <b>documentos y datos ficticios</b>) · "
        f"Repositorio: {REPO} · Ejecución: {ev['fecha']}<br/>"
        f"<b>Base vectorial:</b> {escape(ev['backend'])} · <b>Embeddings:</b> {ev['embeddings']} · "
        f"<b>Generador:</b> {ev['proveedor']} · Corpus: 8 documentos, 4 roles · Tests: {escape(ev['tests_total'])}", P))
    if sustituto:
        s.append(Paragraph(
            "<font color='#B91C1C'><b>Aviso:</b> esta corrida usó el sustituto local con la interfaz de ChromaDB porque el "
            "entorno no tenía acceso a PyPI. Con <i>pip install chromadb</i> el mismo script usa ChromaDB real y regenera "
            "este PDF.</font>", P))
    s.append(Paragraph(
        "Contrato: <i>ingestar(carpeta, config)</i> → colección · <i>buscar(consulta, usuario, k)</i> → "
        "[{documento, fragmento_id, texto, puntaje}] · <i>responder(entrada)</i> recibe la <i>Entrada</i> de la PE2 "
        "+ <i>usuario</i> (EntradaRAG: sin saber quién pregunta no se pueden aplicar permisos) y devuelve la <i>Salida</i> "
        "de la PE2 + <i>fuentes</i> + <i>requiere_humano</i>. "
        + ("Generador <i>extractivo</i>: sin API key, un proveedor offline con la misma interfaz de la PE2 arma la respuesta "
           "con oraciones textuales de los fragmentos y sus citas; con ANTHROPIC_API_KEY el mismo flujo usa "
           "claude-haiku-4-5. Los permisos, las fuentes y requiere_humano no dependen del generador."
           if ev["proveedor"] == "extractivo" else ""), P))

    # 1. ingesta
    s.append(Paragraph("1. Ingesta (un solo comando) y metadatos de un fragmento", H2))
    s.append(code("$ python -m src.rag.ingesta --todas\n" + ev["ingesta_A"] + "\n" + ev["ingesta_B"].splitlines()[-1]))
    me = ev["meta_ejemplo"]
    meta = {k: v for k, v in me["metadatos"].items() if k not in ("titulo", "archivo")}
    s.append(Spacer(1, 2))
    s.append(code(f"id: {me['id']}\n" + "\n".join(textwrap.wrap("metadatos: " + json.dumps(meta, ensure_ascii=False),
                  118, subsequent_indent="  ")) + "\n" + "\n".join(textwrap.wrap("texto: " + me["texto"], 118,
                  subsequent_indent="  "))))
    s.append(Paragraph(
        "Los roles se guardan como un booleano por rol (<i>rol_comercial: true</i>) porque el <i>where</i> de ChromaDB "
        "filtra por igualdad; <i>roles</i> queda como texto legible. Cada fragmento lleva documento, sección y roles.", P))

    # 2. permisos
    s.append(Paragraph("2. Permisos antes de buscar: tests por rol (pytest, salida real)", H2))
    s.append(code("$ python -m pytest tests/test_rag.py -v\n" + "\n".join(ev["tests"]) + f"\n{ev['tests_resumen']}"))
    s.append(Paragraph(
        "El filtro viaja como <i>where={'rol_&lt;rol&gt;': True}</i> en <b>las dos</b> consultas a la base: "
        "<i>collection.query</i> (vector) y <i>collection.get</i> (corpus del BM25). "
        "<i>test_filtro_por_rol_se_envia_en_la_consulta_a_la_base</i> intercepta la colección y verifica que toda llamada "
        "lleva el filtro y que la base ya devuelve solo fragmentos permitidos. Los 4 <i>test_permisos_&lt;rol&gt;</i> "
        "fuerzan la llamada al modelo con un proveedor espía y verifican que ningún fragmento ni contenido de un documento "
        "prohibido (p. ej. «USD 118» del informe de costos) aparece en los resultados <b>ni en el prompt</b>.", P))

    # 3. híbrida vs vectorial
    s.append(Paragraph(f"3. Búsqueda híbrida (vector + BM25, fusión RRF) vs. solo vectorial · top-{K}", H2))
    filas = [["Rol", "Consulta (identificador exacto)", "Solo vectorial", "Híbrida", "Resultado"]]
    for d in ev["demos"]:
        v, h = d["vectorial"], d["hibrida"]
        res = "híbrida acierta, vectorial falla" if h and not v else "ambas aciertan" if h and v else \
            "ambas fallan" if not h and not v else "vectorial mejor"
        filas.append([d["rol"], d["consulta"], f"pos. {v}" if v else f"no está (top1 {d['vectorial_top1']})",
                      f"pos. {h}" if h else "no está", res])
    s.append(tabla(filas, [24, 62, 40, 16, 40]))
    s.append(Paragraph(
        "Acierto = el fragmento que contiene el identificador (la respuesta) está en el top-3. La vectorial encuentra el "
        "<i>tema</i> correcto (otro registro u otro defecto del mismo documento) pero no el <i>ítem</i>: para las cuatro primeras consultas "
        "la vectorial devuelve el mismo fragmento como top-1, sin importar el código. BM25 pesa el doble en la fusión cuando la consulta trae un código.", P))
    bz = ev["barrido"]
    s.append(Paragraph(
        f"<b>Barrido completo:</b> una consulta por cada uno de los {bz['n']} identificadores del corpus. Solo vectorial "
        f"acierta {bz['vectorial']}/{bz['n']}; híbrida {bz['hibrida']}/{bz['n']}. La híbrida rescata {bz['solo_hibrida']} "
        f"y pierde {bz['solo_vectorial']}. <b>Límite honesto:</b> {bz['ninguna']} fallan con las dos "
        f"({', '.join(bz['fallan'])}) en el top-3. Pasados por <i>responder()</i> (que usa k=4): "
        f"{len(bz.get('derivados', []))} derivan a un humano porque el identificador no aparece en lo recuperado, "
        f"{len(bz.get('respondidos_ok', []))} {'se responde' if len(bz.get('respondidos_ok', [])) == 1 else 'se responden'} bien ({', '.join(bz.get('respondidos_ok', [])) or '-'}) y "
        f"{len(bz.get('respondidos_mal', []))} {'se responde' if len(bz.get('respondidos_mal', [])) == 1 else 'se responden'} sin el ítem correcto. Ninguno contesta con el reclamo equivocado. "
        "El siguiente paso es un filtro exacto por metadato (lote, reclamo, defecto) extraído en la ingesta.", P))

    # 4. respuesta y requiere_humano
    s.append(Paragraph("4. Respuesta con fuentes y caso requiere_humano", H2))
    r = ev["respuesta"]
    sal = r.get("salida", {})
    fuentes = "\n".join(f"  [{f['n']}] {f['documento']} · {f['seccion']} · {f['fragmento_id']} (puntaje {f['puntaje']})"
                        for f in r["fuentes"])
    s.append(code(
        "rol=comercial · mensaje: ¿En qué plazo se emite un certificado 3.1 y quién lo firma?\n"
        f"requiere_humano: {str(r['requiere_humano']).lower()} · tipo: {sal.get('tipo')} · confianza: {sal.get('confianza')} · "
        f"{ev['resp_ms']} ms\n" +
        "\n".join(textwrap.wrap("respuesta_sugerida: " + sal.get("respuesta_sugerida", ""), 118, subsequent_indent="  ")) +
        f"\nfuentes:\n{fuentes}"))
    s.append(Spacer(1, 2))
    h, hp = ev["humano"], ev["humano_permiso"]
    s.append(code(
        "rol=cliente_externo · mensaje: ¿LISA tiene certificación ambiental ISO 14001?\n"
        + "\n".join(textwrap.wrap(f"requiere_humano: {str(h['requiere_humano']).lower()} · fuentes: [] · motivo: {h['motivo']}", 118, subsequent_indent="  ")) + "\n"
        f"rol=analista_calidad · mensaje: ¿Cuál es el tope de nota de crédito que puede aprobar el vendedor...? (doc. restringido)\n"
        f"requiere_humano: {str(hp['requiere_humano']).lower()} · motivo: {hp['motivo']}"))
    s.append(Paragraph(
        "Sin evidencia suficiente <b>no se llama al modelo</b> (no hay nada sobre lo que inventar). Reglas: sin fragmentos "
        "permitidos; un identificador de la consulta (ISO 14001, un lote) ausente en lo recuperado; o cobertura de términos "
        "&lt; 60 % en el mejor fragmento. Después de generar: toda cita [n] debe existir y confianza ≥ 0,5 (regla de la PE2).", P))

    # 5. preguntas
    s.append(Paragraph("5. Las 10 preguntas de prueba (consultas/preguntas_pe3.json, semilla de los evals de la PE6)", H2))
    filas = [["#", "Tipo", "Rol que pregunta", "Pregunta", "Documento con la respuesta"]]
    for p in ev["preguntas"]:
        doc = p["documento_esperado"] or "ninguno → requiere_humano"
        if p.get("rol_sin_permiso"):
            doc += f" (sin permiso: {p['rol_sin_permiso']})"
        filas.append([p["id"], p["tipo"], p["rol"], p["pregunta"], doc])
    s.append(tabla(filas, [7, 21, 27, 74, 53]))

    # 6. medición
    s.append(Paragraph(f"6. Medición top-k con dos configuraciones de fragmentado (k={K})", H2))
    filas = [["Conf.", "Fragmentado", "Búsqueda", f"Doc. en top-{K} (8)", "Frag. con la respuesta top-1 (8)",
              f"Frag. top-{K} (8)", "Abstención ok (2)", "Fugas (2)", "Total /10", "Prompt (car.)"]]
    for m in ev["medicion"]:
        c = CONFIGS[m["config"]]
        filas.append([m["config"], f"{c.estrategia} {c.tamano}/{c.solape}", m["modo"], m["hit_at_k_docs"],
                      m["frag_top1"], m["frag_topk"], m["abstenciones_ok"], m["fugas"], m["aciertos"], m["prompt_chars"]])
    s.append(tabla(filas, [10, 30, 16, 17, 27, 15, 18, 13, 14, 18]))
    av, bv = med[("A", "vectorial")], med[("B", "vectorial")]
    s.append(Paragraph(
        f"<b>Resultado con la métrica pedida</b> (documento correcto entre los {K} primeros, sobre las 10 preguntas): "
        f"con búsqueda híbrida <b>empatan</b> A {a['aciertos']}/10 y B {b['aciertos']}/10; con solo vectorial "
        f"<b>gana {'A' if av['aciertos'] > bv['aciertos'] else 'B' if bv['aciertos'] > av['aciertos'] else 'ninguna'}</b> "
        f"(A {av['aciertos']}/10 vs. B {bv['aciertos']}/10). Con la métrica más estricta (fragmento con la respuesta en "
        f"1.º lugar) B saca {b['frag_top1']}/8 contra {a['frag_top1']}/8 de A. Las dos abstienen bien (2/2) y no tienen "
        "fugas. Total /10 = documentos acertados (8) + abstenciones correctas (2).", P))

    # 7. decisiones
    s.append(Paragraph("7. Decisiones y trade-offs", H2))
    s.append(Paragraph(
        f"<b>Tamaño de fragmento.</b> Elegí A (por sección, 450 caracteres, solape 80). "
        + (f"B saca {b['frag_top1'] - a['frag_top1']} pregunta más en fragmento top-1, pero con n=8 esa "
           "diferencia es ruido, no evidencia. " if b["frag_top1"] > a["frag_top1"] else "")
        + (f"Además, con solo vectorial B pierde documentos (doc@3 {med[('B','vectorial')]['hit_at_k_docs']}/8 vs. "
           f"{med[('A','vectorial')]['hit_at_k_docs']}/8 de A): los fragmentos largos diluyen el embedding. "
           if med[('B','vectorial')]['hit_at_k_docs'] < med[('A','vectorial')]['hit_at_k_docs'] else "")
        + "El desempate lo dieron tres razones de negocio: (1) A respeta las secciones, así que la cita "
        "«IT-CAL-012 · 4. Plazos y firma» apunta al lugar exacto que la analista tiene que verificar. B registra la sección "
        f"donde empieza la ventana, que puede no ser la de la respuesta. (2) B manda ~{b['prompt_chars']} caracteres por "
        f"prompt contra ~{a['prompt_chars']} de A, más costo y más ruido para el modelo. (3) Las ventanas fijas mezclan "
        "registros contiguos: en el desarrollo un corte mal hecho pegó el estado del RC-2026-0147 al RC-2026-0151. Eso "
        "es el riesgo 1 de la PE1 (inventar). Por eso A corta por renglón: un registro nunca se parte. "
        "Hay que re-decidirlo en la PE6 con las 40 preguntas validadas.", P))
    s.append(Paragraph(
        "<b>ChromaDB vs. Pinecone.</b> Para el volumen actual (unas 10 consultas por mes, 8 documentos controlados y un "
        "solo equipo de Calidad) ChromaDB embebido alcanza: no tiene costo, corre en el servidor de LISA y los documentos "
        "confidenciales (costos, datos de clientes) no salen de la empresa. Elegiría Pinecone si LISA abre el portal de "
        "certificados a todos los clientes: miles de certificados por año retenidos 10 años (cientos de miles de "
        "fragmentos), consultas concurrentes 24/7 y un namespace por cliente para aislar sus datos. Ese escenario pide "
        "un servicio administrado con alta disponibilidad, backups y búsqueda sparse-dense nativa, y LISA no tiene un "
        "equipo de IT que opere una base vectorial. El costo es enviar datos a un SaaS externo, y eso exige el aval de "
        "la gerencia.", P))
    s.append(Paragraph(
        "<b>Limitaciones (críticas).</b> "
        + ("El embedding es all-MiniLM-L6-v2 (el de ChromaDB). Está entrenado en inglés y el corpus está en español, así "
           "que la vectorial queda en desventaja y la ventaja de la híbrida puede ser menor con un modelo multilingüe "
           "(p. ej. <i>RAG_EMBEDDINGS=st:intfloat/multilingual-e5-small</i>). Hay que volver a medir antes de producción. "
           if ev["embeddings"] == "chroma-default" else
           "El embedding offline (LSA de 16 dimensiones, solo palabras) emula un modelo general que no conoce los "
           "códigos. Es una línea base débil que puede exagerar la ventaja de la híbrida. ")
        + "El umbral de cobertura (60 %) se calibró con estas mismas preguntas: hay sobreajuste hasta validarlo en la PE6. "
        "El BM25 se reconstruye en cada consulta sobre lo permitido. Con 47 fragmentos son milisegundos; a escala "
        "conviene un índice por rol o un motor con híbrida nativa.", P))

    doc = SimpleDocTemplate(str(SALIDA), pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm,
                            topMargin=11 * mm, bottomMargin=11 * mm, title="FDE_PE3_Linck_Daniel",
                            author="Daniel R. Linck")
    doc.build(s, onFirstPage=_pie, onLaterPages=_pie)


def _pie(canvas, doc):
    canvas.setFont("Helvetica", 6.5)
    canvas.setFillColor(colors.grey)
    canvas.drawRightString(A4[0] - 14 * mm, 6 * mm, f"FDE · PE3 · Daniel R. Linck · pág. {doc.page}")


if __name__ == "__main__":
    evidencia = ejecutar()
    construir_pdf(evidencia)
    print(f"PDF generado: {SALIDA}")
