"""Arma el PDF de 2 páginas de la PE2 a partir de las ejecuciones reales.

    python scripts/medir.py          # 1) mediciones reales
    python scripts/demo_errores.py   # 2) evidencia de errores
    git tag pe2                      # 3) etiqueta
    python scripts/generar_pdf.py    # 4) -> FDE_PE2_Linck_Daniel.pdf
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (KeepTogether, PageBreak, Paragraph, Preformatted, SimpleDocTemplate,
                                Spacer, Table, TableStyle)

RAIZ = Path(__file__).resolve().parent.parent
RES = RAIZ / "resultados"
SALIDA_PDF = RAIZ / "FDE_PE2_Linck_Daniel.pdf"
URL_REPO_DEFECTO = "https://github.com/rlinckdaniel-stack/fde-reclamos-calidad"


def url_repo() -> str:
    """Link del repo: REPO_URL del entorno, si no el remote 'origin' de git, si no el valor por defecto."""
    import os
    url = os.getenv("REPO_URL", "").strip() or sh("git remote get-url origin")
    url = url.removesuffix(".git") if url else URL_REPO_DEFECTO
    if url.startswith("git@github.com:"):
        url = "https://github.com/" + url.split(":", 1)[1]
    return url

AZUL = colors.HexColor("#1F3A5F")
GRIS = colors.HexColor("#F2F4F7")

ss = getSampleStyleSheet()
H1 = ParagraphStyle("h1", parent=ss["Heading1"], fontSize=12.5, leading=15, spaceAfter=2, textColor=AZUL)
H2 = ParagraphStyle("h2", parent=ss["Heading2"], fontSize=9.5, leading=11.5, spaceBefore=4, spaceAfter=2,
                    textColor=AZUL)
P = ParagraphStyle("p", parent=ss["BodyText"], fontSize=7.8, leading=9.6, alignment=TA_LEFT, spaceAfter=2)
PC = ParagraphStyle("pc", parent=P, fontSize=7, leading=8.4)
MONO = ParagraphStyle("mono", fontName="Courier", fontSize=6.1, leading=7.0, textColor=colors.HexColor("#E5E7EB"))


def terminal(texto: str, ancho: float) -> Table:
    """Bloque estilo terminal (fondo oscuro) con la salida real."""
    t = Table([[Preformatted(texto, MONO)]], colWidths=[ancho])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#111827")),
                           ("LEFTPADDING", (0, 0), (-1, -1), 4), ("TOPPADDING", (0, 0), (-1, -1), 3),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    return t


def sh(cmd: str) -> str:
    try:
        return subprocess.run(cmd, shell=True, cwd=RAIZ, capture_output=True, text=True, timeout=20).stdout.strip()
    except Exception as e:  # pragma: no cover
        return f"(no se pudo ejecutar '{cmd}': {e})"


def recortar(lineas: list[str], ancho: int = 128, maximo: int = 30) -> str:
    out = [ln if len(ln) <= ancho else ln[: ancho - 1] + "…" for ln in lineas]
    if len(out) > maximo:
        out = out[: maximo - 1] + [f"... ({len(lineas) - maximo + 1} líneas más en el log)"]
    return "\n".join(out)


def seccion(log: str, inicio: str) -> list[str]:
    """Líneas de un bloque '=== ... ===' del log que empieza con `inicio`."""
    lineas, dentro = [], False
    for ln in log.splitlines():
        if ln.startswith("=== "):
            if dentro:
                break
            dentro = ln.startswith(inicio)
        if dentro:
            lineas.append(ln)
    return lineas


def compactar_json(lineas: list[str], claves: tuple[str, ...]) -> list[str]:
    """Del bloque del log, conserva las líneas de log y solo las claves JSON pedidas
    (con sus listas completas), para que entre en la página."""
    out, en_lista = [], False
    for ln in lineas:
        s = ln.strip()
        if en_lista:
            out.append(ln)
            en_lista = not s.startswith("]")
            continue
        if s.startswith('"'):
            if s.split('"')[1] in claves:
                out.append(ln)
                en_lista = s.endswith("[")
        elif s not in ("{", "}", "},", "]", "],") and not s.startswith(("{", "}")):
            out.append(ln)
    return out


def tabla(datos, anchos, encabezado=True, fuente=7.0):
    t = Table(datos, colWidths=anchos, repeatRows=1 if encabezado else 0)
    est = [("FONT", (0, 0), (-1, -1), "Helvetica", fuente), ("VALIGN", (0, 0), (-1, -1), "TOP"),
           ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#C9CED6")),
           ("TOPPADDING", (0, 0), (-1, -1), 1.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5),
           ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3)]
    if encabezado:
        est += [("BACKGROUND", (0, 0), (-1, 0), AZUL), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", fuente)]
    t.setStyle(TableStyle(est))
    return t


def main() -> int:
    faltan = [f for f in ("mediciones.json", "ejecucion_medicion.log", "ejecucion_errores.log") if not (RES / f).exists()]
    if faltan:
        print(f"Faltan {faltan} en resultados/. Corré primero scripts/medir.py y scripts/demo_errores.py")
        return 1
    med = json.loads((RES / "mediciones.json").read_text(encoding="utf-8"))
    log_ok = (RES / "ejecucion_medicion.log").read_text(encoding="utf-8")
    log_err = (RES / "ejecucion_errores.log").read_text(encoding="utf-8")
    prom, metas, comp, filas = med["promedios"], med["metas"], med["comparacion"], med["filas"]

    doc = SimpleDocTemplate(str(SALIDA_PDF), pagesize=A4, leftMargin=13 * mm, rightMargin=13 * mm,
                            topMargin=10 * mm, bottomMargin=9 * mm, title="FDE_PE2_Linck_Daniel",
                            author="Daniel R. Linck")
    W = A4[0] - 26 * mm
    h = []

    # ---------------- Página 1 ----------------
    URL_REPO = url_repo()
    # Primera línea del PDF: link al repositorio (el PDF es el único archivo que se entrega)
    h.append(Paragraph(f"<b>Repositorio (tag pe2):</b> <link href='{URL_REPO}/tree/pe2' color='blue'>"
                       f"<u>{URL_REPO}</u></link>", ParagraphStyle("repo", parent=P, fontSize=9, leading=11)))
    h.append(Paragraph("FDE_PE2_Linck_Daniel – Motor LLM base y validación estructurada", H1))
    h.append(Paragraph(
        f"<b>Alumno:</b> Daniel R. Linck · <b>Caso:</b> asistente de reclamos de calidad y pedidos de certificados "
        f"(LISA, datos ficticios) · <b>Modelo:</b> {med['proveedor']}/{med['modelo']} · <b>Medición:</b> {med['fecha'][:16].replace('T', ' ')}",
        P))
    h.append(Paragraph(
        "<b>Qué hace:</b> recibe el mensaje de un cliente (mail, WhatsApp o teléfono), lo clasifica separando "
        "pedidos de certificado de reclamos (hallazgo 4 de la PE1), extrae lote/producto/defecto <b>sin inventar</b> "
        "(riesgo 1) y lista la evidencia que falta para pedirla en el primer contacto (cuello de botella: paso 3).", P))

    h.append(Paragraph("1. Contrato de datos (src/contrato.py, Pydantic v2)", H2))
    ent = [["Entrada", "Tipo y regla"],
           ["cliente", "str, 2–120 caracteres"],
           ["canal", "Enum: email | whatsapp | telefono"],
           ["fecha_recepcion", "date obligatoria, no futura (hallazgo 5)"],
           ["mensaje", "str, 15–4000 caracteres"]]
    sal = [["Salida", "Tipo y regla"],
           ["tipo", "Enum: reclamo_producto | pedido_certificado | consulta_tecnica | otra"],
           ["categoria_defecto", "Enum: espesor | planitud | terminacion | dimensiones | otro | no_aplica"],
           ["lote", "patrón ^LT-20\\d{2}-\\d{4,6}$ o null; debe figurar en el mensaje"],
           ["producto", "str ≤ 80 o null"],
           ["evidencia_faltante", "lista Enum: fotos_con_escala | numero_lote | mediciones | cantidad_afectada"],
           ["prioridad", "Enum: alta | media | baja"],
           ["resumen / respuesta_sugerida", "str 20–300 / 40–1200 caracteres"],
           ["confianza", "float, rango 0 a 1"]]
    ent = [ent[0]] + [[Paragraph(escape(a), PC), Paragraph(escape(b), PC)] for a, b in ent[1:]]
    sal = [sal[0]] + [[Paragraph(escape(a), PC), Paragraph(escape(b), PC)] for a, b in sal[1:]]
    anchos_e, anchos_s = [24 * mm, 50 * mm], [33 * mm, W - 74 * mm - 33 * mm - 3 * mm]
    fila_tablas = Table([[tabla(ent, anchos_e, fuente=6.6), tabla(sal, anchos_s, fuente=6.6)]],
                        colWidths=[74 * mm + 3 * mm, W - 77 * mm])
    fila_tablas.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                     ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    h.append(fila_tablas)
    h.append(Paragraph(
        "<b>Reglas cruzadas:</b> (1) un reclamo_producto exige categoría ≠ no_aplica, y cualquier otro tipo exige "
        "no_aplica; (2) reclamo o certificado sin lote ⇒ evidencia_faltante debe incluir numero_lote; "
        "(3) <b>anti-invención</b>: el lote devuelto se compara con el mensaje original (contexto de validación) y, si "
        "no aparece, se rechaza. <code>extra='forbid'</code> rechaza claves no previstas.", PC))

    h.append(Paragraph("2. Ejecución exitosa (salida real de la terminal, consulta 1)", H2))
    ok_lineas = seccion(log_ok, "=== Consulta 1")
    ok_lineas = compactar_json(ok_lineas, ("ok", "tipo", "categoria_defecto", "lote", "evidencia_faltante",
                                           "prioridad", "confianza", "tokens_entrada", "tokens_salida",
                                           "costo_usd", "latencia_ms", "intentos", "resumen"))
    h.append(terminal("$ python scripts/medir.py\n" + recortar(ok_lineas, maximo=22), W))

    h.append(Paragraph("3. Ejecuciones con error (salida real de la terminal: scripts/demo_errores.py)", H2))
    b = seccion(log_err, "=== B.")
    b = [ln for ln in b if not ln.strip().startswith(("{", "}", '"metricas', '"proveedor', '"modelo', '"tokens',
                                                       '"costo', '"latencia', '"ok"', '"accion', '"campos'))]
    c = seccion(log_err, "=== C.")
    c = [ln for ln in c if " motor |" in ln or ln.startswith("===")]
    c_json = [ln for ln in seccion(log_err, "=== C.")
              if ln.strip().startswith(('"tipo_error"', '"intentos"', '"accion"'))]
    c_json = list(dict.fromkeys(c_json))
    h.append(terminal(recortar(b, maximo=9) + "\n" + recortar(c + c_json, maximo=26), W))
    h.append(PageBreak())

    # ---------------- Página 2 ----------------
    h.append(Paragraph("4. Medición sobre 5 consultas reales del caso (scripts/medir.py)", H2))
    si = lambda x: "Sí" if x else "No"  # noqa: E731
    datos = [["#", "Consulta", "¿Validó?", "Tipo obtenido", "Tokens (ent. / sal.)", "Costo USD", "Latencia ms"]]
    for f in filas:
        datos.append([str(f["id"]), Paragraph(escape(f["consulta"]), PC),
                      f"{si(f['valido'])} ({f['intentos']} int.)",
                      Paragraph(escape(f["tipo_obtenido"] or f"error: {f['tipo_error']}"), PC),
                      f"{f['tokens_entrada']} / {f['tokens_salida']}", f"{f['costo_usd']:.6f}",
                      f"{f['latencia_ms']:.0f}"])
    datos.append(["", Paragraph("<b>Promedio</b>", PC), f"{prom['tasa_validas']:.0%}",
                  f"acierto {prom['exactitud_tipo']:.0%}",
                  f"{prom['tokens_entrada']:.0f} / {prom['tokens_salida']:.0f}", f"{prom['costo_usd']:.6f}",
                  f"{prom['latencia_ms']:.0f}"])
    t = tabla(datos, [6 * mm, 62 * mm, 18 * mm, 30 * mm, 27 * mm, 20 * mm, W - 163 * mm])
    t.setStyle(TableStyle([("BACKGROUND", (0, -1), (-1, -1), GRIS), ("FONT", (0, -1), (-1, -1), "Helvetica-Bold", 7)]))
    h.append(t)

    ok = lambda b: "<font color='#15803D'><b>cumple</b></font>" if b else "<font color='#B91C1C'><b>no cumple</b></font>"  # noqa: E731
    costo_mes = prom["costo_usd"] * 10
    comp_rows = [
        ["Indicador (origen en PE1)", "Meta", "Medido PE2", "Resultado"],
        ["Latencia por consulta (HU1, criterio 3)", f"< {metas['latencia_ms'] / 1000:.0f} s",
         f"prom. {prom['latencia_ms'] / 1000:.2f} s · máx. {prom['latencia_max_ms'] / 1000:.2f} s",
         Paragraph(ok(comp["latencia_max_cumple"]), PC)],
        ["Valores inventados (KPI técnico)", "0", f"{prom['lotes_inventados']} lotes inventados entregados",
         Paragraph(ok(comp["inventados_cumple"]), PC)],
        ["Exactitud (KPI técnico ≥ 95 %)*", f"≥ {metas['exactitud']:.0%}",
         f"clasificación {prom['exactitud_tipo']:.0%} · lote {prom['exactitud_lote']:.0%} (n=5)",
         Paragraph(ok(comp["exactitud_tipo_cumple"]) + " (indicativo)", PC)],
        ["Costo por consulta", "sin meta en PE1",
         f"USD {prom['costo_usd']:.5f} (≈ USD {costo_mes:.3f}/mes a 10 consultas)",
         Paragraph("a definir", PC)],
    ]
    h.append(Spacer(1, 3))
    h.append(tabla(comp_rows, [52 * mm, 26 * mm, 70 * mm, W - 148 * mm]))
    h.append(Paragraph(
        "* El KPI técnico de la PE1 mide exactitud de respuestas <i>que citan el documento vigente</i> sobre 40 "
        "preguntas validadas por el subgerente. En PE2 el motor todavía no tiene documentos (llegan en PE3), así que "
        "con n=5 solo es una señal: mide acierto de clasificación y de lote, no exactitud técnica. Se evaluará en PE6.",
        PC))

    malas = [f for f in filas if not f["tipo_correcto"]]
    if malas:
        txt = []
        for f in malas:
            bloque = "\n".join(seccion(log_ok, f"=== Consulta {f['id']}"))
            mc = re.search(r'"confianza": ([0-9.]+)', bloque)
            conf = f" con confianza {mc.group(1)}" if mc else ""
            txt.append(f"#{f['id']} ({f['consulta']}): se esperaba "
                       f"{' o '.join(f.get('esperado_tipo', []) or ['otra categoría'])}, "
                       f"el modelo devolvió <b>{f['tipo_obtenido'] or f['tipo_error']}</b>{conf}")
        h.append(Paragraph("<b>Hallazgo:</b> " + "; ".join(txt) + ". La salida es válida para el contrato pero "
                           "incorrecta para el negocio: la validación estructural no detecta errores de criterio. "
                           "Acción para PE3: si confianza &lt; 0,5, derivar a la analista en lugar de proponer respuesta.",
                           PC))

    h.append(Paragraph("5. Estructura del repositorio y etiqueta pe2 (salida real de git)", H2))
    tag = sh("git tag --list pe2") or "(sin tag pe2: ejecutar `git tag pe2`)"
    commit = sh("git log -1 --format='%h %ad %s' --date=short pe2 2>/dev/null || git log -1 --format='%h %ad %s' --date=short")
    archivos = sh("git ls-files") or sh("find . -type f -not -path './.git/*' | sort")
    arbol = "$ git tag --list pe2\n" + tag + f"\n$ git log -1 --oneline pe2\n{commit}\n$ git ls-files\n" + archivos
    lineas = arbol.splitlines()
    mitad = (len(lineas) + 1) // 2
    izq, der = lineas[:mitad], lineas[mitad:]
    izq = [ln if len(ln) <= 60 else ln[:59] + "…" for ln in izq]
    dos_col = "\n".join(f"{a:<62}{b}" for a, b in zip(izq, der + [""] * (len(izq) - len(der))))
    h.append(terminal(dos_col, W))

    h.append(Paragraph("6. Decisiones y trade-offs", H2))
    h.append(Paragraph(
        f"<b>Modelo: {med['modelo']}.</b> La tarea es de clasificación y extracción sobre mensajes cortos (unas 10 "
        f"consultas/mes según la PE1), no de razonamiento largo: un modelo chico alcanza y responde rápido, que es "
        f"lo que pide HU1 (&lt; 10 s). Precio publicado: USD 1 / 5 por millón de tokens de entrada/salida; a "
        f"USD {prom['costo_usd']:.5f} por consulta el costo mensual es irrelevante frente a 45 min de armado manual "
        f"por certificado. Un modelo más grande se justificaría recién si en PE3/PE6 la exactitud con documentos "
        f"queda por debajo del 95 %. La abstracción de proveedor (src/proveedores.py) permite cambiar a OpenAI "
        f"editando LLM_PROVIDER y LLM_MODEL en el .env, sin tocar el motor. Temperatura 0 para respuestas "
        f"reproducibles.", P))
    h.append(Paragraph(
        "<b>Prompt de sistema (src/prompts.py, plantilla separada, v1.0).</b> Le da al modelo un rol acotado "
        "(recepción de Calidad, no responde al cliente), la lista cerrada de claves y valores del contrato con "
        "criterios de prioridad, y tres prohibiciones que vienen de los riesgos de la PE1: no inventar ni completar "
        "lotes, no dar tolerancias ni valores de ensayo (todavía no hay documentos) y no prometer notas de crédito, "
        "reposiciones ni plazos (requieren aprobación humana, HU2). Además le pide la evidencia faltante en un solo "
        "mensaje, para atacar los 1,8 pedidos de evidencia por reclamo.", P))
    h.append(Paragraph(
        "<b>Cuando la salida no valida:</b> el motor registra en el log cada campo que falló con el valor recibido, "
        "reintenta <u>una</u> vez enviándole al modelo esos errores por campo y, si vuelve a fallar, devuelve un "
        "<code>ErrorEstructurado</code> (tipo_error, campos_fallidos, intentos, acción = derivar_a_analista): "
        "<b>nunca</b> se usa una salida no validada; el caso pasa a la analista como hoy. Los errores de la API (429, "
        "sin conexión, 5xx) se reintentan una vez con espera; la API key inválida (401) no se reintenta. Trade-off: "
        "el reintento duplica tokens y latencia de ese caso, pero acota el costo a 2 llamadas como máximo.", P))

    doc.build(h)
    paginas = sh(f"python -c \"from pypdf import PdfReader;print(len(PdfReader('{SALIDA_PDF}').pages))\"")
    print(f"PDF generado: {SALIDA_PDF.name}" + (f" ({paginas} páginas)" if paginas else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
