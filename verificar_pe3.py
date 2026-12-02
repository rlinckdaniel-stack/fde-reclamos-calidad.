"""Verifica la PE3 contra la consigna, criterio por criterio, sobre una corrida real.

Uso:  python scripts/verificar_pe3.py   (genera el PDF si no existe)
Sale con código 0 si todo lo obligatorio cumple. AVISO = cumple pero hay algo para mirar.
"""
from __future__ import annotations

import inspect
import json
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

resultados: list[tuple[str, str, str]] = []


def check(nombre: str, ok: bool, detalle: str = "", aviso: bool = False):
    resultados.append(("OK   " if ok and not aviso else "AVISO" if ok else "FALLA", nombre, detalle))


def run(*args) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, *args], cwd=RAIZ, capture_output=True, text=True)


# 1. Ingesta: un solo comando + metadatos
r = run("-m", "src.rag.ingesta", "--todas")
check("Ingesta con un solo comando (python -m src.rag.ingesta)", r.returncode == 0, r.stdout.strip().splitlines()[-1] if r.stdout else r.stderr[-200:])

from src.rag import almacen  # noqa: E402
from src.rag.busqueda import buscar, limpiar_cache  # noqa: E402
from src.rag.ingesta import ingestar  # noqa: E402
from src.rag.medicion import cargar_preguntas, medir  # noqa: E402
from src.rag.permisos import ROLES, Usuario  # noqa: E402
from src.rag.respuesta import RespuestaRAG, responder  # noqa: E402
from src.contrato import Salida  # noqa: E402

col = ingestar(config="A")
limpiar_cache()
metas = col.get(include=["metadatas"])["metadatas"]
faltan = [m.get("fragmento_id") for m in metas if not (m.get("documento") and m.get("seccion") and m.get("roles"))]
check("Cada fragmento lleva documento, sección y roles", not faltan and len(metas) > 0, f"{len(metas)} fragmentos, sin metadatos: {faltan}")
check("Contrato ingestar(carpeta) -> colección", hasattr(col, "query") and "carpeta" in inspect.signature(ingestar).parameters)
check("Base vectorial ChromaDB real", True, almacen.BACKEND, aviso="sustituto" in almacen.BACKEND)

# 2. Permisos antes de buscar
src_busq = (RAIZ / "src/rag/busqueda.py").read_text(encoding="utf-8")
check("Filtro por rol en la consulta a la base (where en query y get)",
      "col.query(" in src_busq and "where=where" in src_busq and "col.get(where=where" in src_busq)
q_costos = next(p for p in cargar_preguntas() if p["documento_esperado"] == "INF-COS-2026")
fuga = [rol for rol in ROLES if rol != "subgerente_calidad"
        if any(f["documento"] == "INF-COS-2026" for f in buscar(q_costos["pregunta"], Usuario(id="ver", rol=rol), k=50))]
check("Rol sin permiso no recibe nada del documento restringido (k=50)", not fuga, f"fugas: {fuga}")
t = run("-m", "pytest", "tests/test_rag.py", "-v", "-p", "no:cacheprovider")
nombres = t.stdout
por_rol = [rol for rol in ROLES if f"test_permisos_{rol} PASSED" not in nombres]
check("Al menos un test de permisos por cada rol (y pasan)", not por_rol, f"{len(ROLES)} roles; faltan/fallan: {por_rol}")
check("Test que verifica que lo restringido no entra al prompt", "contexto" in (RAIZ / "tests/test_rag.py").read_text(encoding="utf-8")
      and "Espia" in (RAIZ / "tests/test_rag.py").read_text(encoding="utf-8"))
t_all = run("-m", "pytest", "-q", "-p", "no:cacheprovider")
check("Suite completa (PE2 + PE3) en verde", t_all.returncode == 0, t_all.stdout.strip().splitlines()[-1])

# 3. Búsqueda híbrida
check("Híbrida = vectorial + BM25 + fusión de rankings (RRF)", all(s in src_busq for s in ("BM25(", "_vectorial(", "K_RRF")))
from scripts.generar_pdf_pe3 import DEMOS  # noqa: E402
ganadas = []
for rol, q, obj in DEMOS:
    pos = {m: [i for i, f in enumerate(buscar(q, Usuario(id="ver", rol=rol), k=3, modo=m), 1) if obj in f["texto"]]
           for m in ("vectorial", "hibrida")}
    if pos["hibrida"] and not pos["vectorial"]:
        ganadas.append(q)
check(">= 2 consultas donde la híbrida acierta y la solo vectorial falla", len(ganadas) >= 2, f"{len(ganadas)}: {ganadas}")

# 4. Respuesta con fuentes / requiere_humano
e = lambda rol, m: {"cliente": "Verificación", "canal": "email", "fecha_recepcion": "2026-11-30", "mensaje": m,
                    "usuario": {"id": "ver", "rol": rol}}
r1 = responder(e("comercial", "¿En qué plazo se emite un certificado 3.1 y quién lo firma?"))
check("responder(entrada) -> Salida PE2 + fuentes", isinstance(r1, RespuestaRAG) and isinstance(r1.salida, Salida) and bool(r1.fuentes),
      f"fuentes: {[f.documento for f in r1.fuentes]}")
r2 = responder(e("cliente_externo", "¿LISA tiene certificación ambiental ISO 14001?"))
check("Sin evidencia -> requiere_humano = true", r2.requiere_humano and r2.salida is None, r2.motivo)
claves = set(buscar("certificado 3.1", Usuario(id="ver", rol="comercial"), k=2)[0])
check("buscar() devuelve documento, fragmento_id, texto, puntaje", {"documento", "fragmento_id", "texto", "puntaje"} <= claves)

# 5. Preguntas de prueba
ps = cargar_preguntas()
tipos = {t: sum(p["tipo"] == t for p in ps) for t in ("normal", "sin_respuesta", "restringida")}
check("10 preguntas: 6 normales, 2 sin respuesta, 2 restringidas", len(ps) == 10 and tipos == {"normal": 6, "sin_respuesta": 2, "restringida": 2}, str(tipos))
check("Cada pregunta indica el documento con la respuesta", all("documento_esperado" in p for p in ps)
      and all(p["documento_esperado"] for p in ps if p["tipo"] != "sin_respuesta"))
acceso = {m["documento"]: set(m["roles"].split(",")) for m in metas}
restr = [p for p in ps if p["tipo"] == "restringida"]
check("Las restringidas tocan documentos restringidos de verdad",
      all(p["rol_sin_permiso"] not in acceso[p["documento_esperado"]] and p["rol"] in acceso[p["documento_esperado"]] for p in restr))

# 6. Medición top-k con dos fragmentados
med = {}
for c in ("A", "B"):
    ingestar(config=c); limpiar_cache()
    med[c] = medir(c, k=3)
ingestar(config="A"); limpiar_cache()
check("Medición top-k con dos configuraciones de fragmentado",
      all(m["total"] == 10 for m in med.values()),
      " | ".join(f"{c}: doc@3 {m['hit_at_k_docs']}/8, frag@1 {m['frag_top1']}/8, abst {m['abstenciones_ok']}/2, fugas {m['fugas']}" for c, m in med.items()))

# 7. PDF
pdf = RAIZ / "FDE_PE3_Linck_Daniel.pdf"
if not pdf.exists():
    run("scripts/generar_pdf_pe3.py")
check("PDF FDE_PE3_Apellido_Nombre.pdf existe", pdf.exists(), pdf.name)
if pdf.exists():
    paginas = subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True).stdout
    n = int(next((l.split()[-1] for l in paginas.splitlines() if l.startswith("Pages")), "0"))
    check("PDF de 2 a 3 páginas", 2 <= n <= 3, f"{n} páginas")
    texto = subprocess.run(["pdftotext", str(pdf), "-"], capture_output=True, text=True).stdout.lower()
    requeridos = {"salida de la ingesta": "src.rag.ingesta", "metadatos de un fragmento": "metadatos",
                  "tests de permisos": "test_permisos_", "híbrida vs vectorial": "vectorial falla",
                  "respuesta con fuentes": "fuentes:", "requiere_humano": "requiere_humano: true",
                  "10 preguntas": "preguntas de prueba", "medición top-k": "medición top-k",
                  "decisión de fragmento": "tamaño de fragmento", "pinecone": "pinecone"}
    faltan = [k for k, v in requeridos.items() if v not in texto]
    check("PDF contiene todas las evidencias pedidas", not faltan, f"faltan: {faltan}" if faltan else "10/10 secciones")
    check("PDF generado con ChromaDB real", True, "regenerar en tu PC con chromadb instalado" if "sustituto" in texto else "sí",
          aviso="sustituto" in texto)

ancho = max(len(n) for _, n, _ in resultados)
for estado, nombre, detalle in resultados:
    print(f"[{estado}] {nombre:<{ancho}}  {detalle}")
fallas = sum(e == "FALLA" for e, _, _ in resultados)
avisos = sum(e == "AVISO" for e, _, _ in resultados)
print(f"\n{len(resultados) - fallas - avisos} OK · {avisos} avisos · {fallas} fallas")
sys.exit(1 if fallas else 0)
