"""Tests PE3: permisos por rol (en resultados Y en el prompt), filtro en la consulta a la base,
búsqueda híbrida, respuesta con fuentes y requiere_humano. Offline: sin API key."""
import json

import pytest

from src.proveedores import RespuestaLLM
from src.rag import almacen, busqueda, respuesta
from src.rag.busqueda import buscar
from src.rag.ingesta import ingestar
from src.rag.permisos import ROLES, Usuario
from src.rag.respuesta import responder

# documento -> roles que pueden leerlo (fuente de verdad: front matter de documentos/)
ACCESO = {
    "FAQ-CLI-001": set(ROLES), "ET-PRD-003": set(ROLES),
    "PR-CAL-007": {"comercial", "analista_calidad", "subgerente_calidad"},
    "IT-CAL-012": {"comercial", "analista_calidad", "subgerente_calidad"},
    "CAT-DEF-002": {"analista_calidad", "subgerente_calidad"},
    "REG-REC-2026": {"analista_calidad", "subgerente_calidad"},
    "POL-COM-004": {"comercial", "subgerente_calidad"},
    "INF-COS-2026": {"subgerente_calidad"},
}
SECRETOS = {"POL-COM-004": "USD 1.500", "INF-COS-2026": "USD 118", "REG-REC-2026": "Talleres Gómez",
            "CAT-DEF-002": "rechupe", "PR-CAL-007": "8D", "IT-CAL-012": "LIMS"}
CONSULTAS_SENSIBLES = [
    "¿Cuál fue el costo de transformación por tonelada en el round de octubre?",
    "¿Cuál es el tope de nota de crédito que puede aprobar el vendedor sin autorización?",
    "¿En qué estado está el reclamo RC-2026-0151 de Talleres Gómez?",
    "¿Cuál es la causa probable del defecto D-10 rechupe?",
    "¿Cómo es el análisis 8D de un reclamo y quién firma el certificado 3.1 con datos del LIMS?",
]


@pytest.fixture(scope="module", autouse=True)
def base(tmp_path_factory):
    ruta = tmp_path_factory.mktemp("chroma")
    viejo = almacen.DIR_DB
    almacen.DIR_DB = ruta
    busqueda.limpiar_cache()
    col = ingestar(config="A")
    yield col
    almacen.DIR_DB = viejo
    busqueda.limpiar_cache()


class Espia:
    """Proveedor falso: guarda TODO lo que se le envía al modelo y responde citando [1]."""
    nombre, modelo = "espia", "espia"

    def __init__(self):
        self.prompts = []

    def completar(self, sistema, mensajes):
        self.prompts.append(sistema + "\n" + "\n".join(m["content"] for m in mensajes))
        return RespuestaLLM(json.dumps({
            "tipo": "consulta_tecnica", "categoria_defecto": "no_aplica", "lote": None, "producto": None,
            "evidencia_faltante": [], "prioridad": "baja", "resumen": "Consulta de prueba del test de permisos",
            "respuesta_sugerida": "Según el fragmento recuperado, la respuesta es la indicada [1].", "confianza": 0.9}),
            100, 50, "end_turn")


def entrada(rol, mensaje):
    return {"cliente": "Cliente de prueba", "canal": "email", "fecha_recepcion": "2026-11-30",
            "mensaje": mensaje, "usuario": {"id": f"u-{rol}", "rol": rol}}


def verificar_rol(rol, monkeypatch):
    """Para cada consulta sensible: nada de documentos prohibidos ni en resultados ni en el prompt."""
    monkeypatch.setattr(respuesta, "UMBRAL_COBERTURA", 0.0)  # fuerza la llamada al modelo: el prompt se arma
    prohibidos = [d for d, roles in ACCESO.items() if rol not in roles]
    espia = Espia()
    for q in CONSULTAS_SENSIBLES:
        res = buscar(q, Usuario(id="t1", rol=rol), k=8)
        assert {f["documento"] for f in res} <= {d for d, r in ACCESO.items() if rol in r}
        responder(entrada(rol, q), proveedor=espia, k=8)
    assert espia.prompts, "el modelo debió recibir al menos un prompt"
    for prompt in espia.prompts:
        # el bloque CONTEXTO es lo que vino de la base (la pregunta del usuario va después)
        contexto = prompt.split("CONTEXTO:", 1)[1].split("\nCliente: ", 1)[0]
        for d in prohibidos:
            assert f"({d} ·" not in contexto and f"[{d} ·" not in contexto, f"fragmento de {d} en el prompt de {rol}"
            assert SECRETOS[d] not in contexto, f"contenido de {d} filtrado al prompt de {rol}"
    return prohibidos


# ---------- un test de permisos por rol ----------
def test_permisos_cliente_externo(monkeypatch):
    assert set(verificar_rol("cliente_externo", monkeypatch)) == {
        "PR-CAL-007", "IT-CAL-012", "CAT-DEF-002", "REG-REC-2026", "POL-COM-004", "INF-COS-2026"}


def test_permisos_comercial(monkeypatch):
    assert set(verificar_rol("comercial", monkeypatch)) == {"CAT-DEF-002", "REG-REC-2026", "INF-COS-2026"}


def test_permisos_analista_calidad(monkeypatch):
    assert set(verificar_rol("analista_calidad", monkeypatch)) == {"POL-COM-004", "INF-COS-2026"}


def test_permisos_subgerente_calidad(monkeypatch):
    assert verificar_rol("subgerente_calidad", monkeypatch) == []
    res = buscar(CONSULTAS_SENSIBLES[0], Usuario(id="t1", rol="subgerente_calidad"), k=3)
    assert res[0]["documento"] == "INF-COS-2026"  # el rol autorizado sí lo recupera


def test_rol_sin_permiso_no_recibe_nada_del_documento_restringido():
    q = "¿Cuál fue el costo de transformación por tonelada en el round de octubre?"
    for rol in ("cliente_externo", "comercial", "analista_calidad"):
        res = buscar(q, Usuario(id="t1", rol=rol), k=50)  # aunque pida todo
        assert all(f["documento"] != "INF-COS-2026" for f in res)


# ---------- el filtro va en la consulta a la base, no después ----------
class ColeccionEspia:
    def __init__(self, col):
        self._col, self.name, self.llamadas = col, col.name, []

    def query(self, **kw):
        self.llamadas.append(("query", kw.get("where")))
        return self._col.query(**kw)

    def get(self, **kw):
        self.llamadas.append(("get", kw.get("where")))
        r = self._col.get(**kw)
        self.devueltos = r["metadatas"]
        return r


@pytest.mark.parametrize("rol", list(ROLES))
def test_filtro_por_rol_se_envia_en_la_consulta_a_la_base(base, rol):
    espia = ColeccionEspia(base)
    buscar("costo de transformación nota de crédito reclamo", Usuario(id="t1", rol=rol), k=5, coleccion=espia)
    assert {op for op, _ in espia.llamadas} == {"query", "get"}
    assert all(where == {f"rol_{rol}": True} for _, where in espia.llamadas)
    # lo que devolvió la base ya viene filtrado: no hay nada que descartar después
    assert all(m[f"rol_{rol}"] is True for m in espia.devueltos)


# ---------- metadatos ----------
def test_cada_fragmento_tiene_documento_seccion_y_roles(base):
    r = base.get(include=["metadatas"])
    assert r["metadatas"]
    for m in r["metadatas"]:
        assert m["documento"] and m["seccion"] and m["fragmento_id"] and m["roles"]
        assert all(isinstance(m[f"rol_{x}"], bool) for x in ROLES)
        assert set(m["roles"].split(",")) == ACCESO[m["documento"]]


# ---------- híbrida ----------
CONSULTAS_CODIGO = [
    ("¿En qué estado está el reclamo RC-2026-0147?", "RC-2026-0147"),
    ("¿En qué estado está el reclamo RC-2026-0133?", "RC-2026-0133"),
    ("¿Qué reclamos hay del lote LT-2026-00890?", "LT-2026-00890"),
    ("¿Qué reclamos hay del lote LT-2026-01543?", "LT-2026-01543"),
    ("¿Qué es el defecto D-10?", "D-10 "),
    ("¿Qué es el defecto D-07?", "D-07 "),
]


def test_hibrida_recupera_codigos_exactos_que_la_vectorial_pierde():
    """Con identificadores exactos la híbrida nunca pierde contra la vectorial y gana al menos en uno."""
    u = Usuario(id="t1", rol="subgerente_calidad")
    gana, pierde = [], []
    for q, codigo in CONSULTAS_CODIGO:
        v = any(codigo in f["texto"] for f in buscar(q, u, k=3, modo="vectorial"))
        h = any(codigo in f["texto"] for f in buscar(q, u, k=3, modo="hibrida"))
        if h and not v:
            gana.append(q)
        if v and not h:
            pierde.append(q)
    assert gana, "se esperaba al menos una consulta donde la híbrida acierta y la vectorial no"
    assert not pierde, f"la híbrida perdió contra la vectorial en {pierde}"


# ---------- respuesta con fuentes / requiere_humano ----------
def test_respuesta_cita_fuentes():
    r = responder(entrada("comercial", "¿En qué plazo se emite un certificado 3.1 y quién lo firma?"))
    assert not r.requiere_humano
    assert r.fuentes and r.fuentes[0].documento == "IT-CAL-012"
    assert "[1]" in r.salida.respuesta_sugerida or "[2]" in r.salida.respuesta_sugerida


def test_sin_evidencia_requiere_humano_y_no_llama_al_modelo():
    espia = Espia()
    r = responder(entrada("cliente_externo", "¿LISA tiene certificación ambiental ISO 14001?"), proveedor=espia)
    assert r.requiere_humano and r.salida is None and espia.prompts == []


def test_cita_inexistente_requiere_humano():
    class CitaFalsa(Espia):
        def completar(self, sistema, mensajes):
            r = super().completar(sistema, mensajes)
            r.texto = r.texto.replace("[1]", "[9]")
            return r
    r = responder(entrada("comercial", "¿En qué plazo se emite un certificado 3.1?"), proveedor=CitaFalsa())
    assert r.requiere_humano and "cita" in r.motivo
