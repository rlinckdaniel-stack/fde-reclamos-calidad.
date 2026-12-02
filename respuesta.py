"""responder(entrada): Entrada de la PE2 (+ usuario) -> Salida de la PE2 + fuentes, solo con lo recuperado.

Flujo:
 1. buscar() con el rol del usuario (permisos aplicados en la base).
 2. Chequeo de evidencia ANTES de llamar al modelo: si no hay fragmentos, si un identificador
    de la consulta (lote, reclamo, producto, norma) no aparece en lo recuperado, o si la
    cobertura de términos es baja -> requiere_humano = True y NO se llama al modelo.
 3. Prompt = reglas PE2 + CONTEXTO numerado [1..k]. El modelo devuelve el JSON de Salida
    citando [n] en respuesta_sugerida.
 4. Validación: Salida (contrato PE2, con anti-invención de lote) + toda cita [n] debe existir.
    Sin citas válidas o confianza < 0,5 -> requiere_humano = True.
"""
from __future__ import annotations

import json
import os
import re
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..contrato import Entrada, Salida
from ..motor import extraer_json
from ..proveedores import ErrorProveedor, RespuestaLLM
from .busqueda import buscar
from .permisos import Usuario
from .texto import codigos, normalizar, raiz, tokenizar

K_CONTEXTO = 4
UMBRAL_COBERTURA = 0.6   # fracción de términos de la consulta presentes en el mejor fragmento
UMBRAL_CONFIANZA = 0.5   # misma regla operativa que la PE2 (decidir_accion)


# ---------- contrato PE3 (extiende la PE2 sin romperla) ----------
class EntradaRAG(Entrada):
    """La Entrada de la PE2 más quién pregunta: el rol decide qué documentos se pueden leer."""
    usuario: Usuario


class Fuente(BaseModel):
    n: int
    documento: str
    seccion: str
    fragmento_id: str
    puntaje: float


class RespuestaRAG(BaseModel):
    model_config = ConfigDict(extra="forbid")
    salida: Optional[Salida] = None
    fuentes: list[Fuente] = Field(default_factory=list)
    requiere_humano: bool
    motivo: str
    proveedor: str = ""


# ---------- prompt ----------
SISTEMA_RAG = """Sos el asistente del área de Calidad de Laminados Industriales S.A. (LISA). Respondés \
consultas sobre reclamos y certificados usando EXCLUSIVAMENTE los fragmentos del CONTEXTO.

Reglas:
1. Respondé SOLO con un objeto JSON con las claves del contrato: tipo, categoria_defecto, lote, \
producto, evidencia_faltante, prioridad, resumen, respuesta_sugerida, confianza (mismos valores \
permitidos que en la PE2).
2. En "respuesta_sugerida" usá solo datos del CONTEXTO y citá cada dato con el número del \
fragmento entre corchetes, por ejemplo [2]. No uses conocimiento propio.
3. Si el CONTEXTO no alcanza para responder, poné confianza <= 0.3 y decí que Calidad lo confirmará. \
Nunca inventes tolerancias, valores, lotes ni plazos.
4. No prometas notas de crédito, reposiciones ni plazos de compensación: requieren aprobación humana."""


def construir_prompt(entrada: Entrada, fragmentos: list[dict]) -> str:
    contexto = "\n\n".join(f"[{i}] ({f['documento']} · {f['seccion']})\n{f['texto']}"
                           for i, f in enumerate(fragmentos, start=1))
    return (f"CONTEXTO:\n{contexto}\n\n"
            f"Cliente: {entrada.cliente}\nCanal: {entrada.canal.value}\n"
            f"Fecha de recepción: {entrada.fecha_recepcion.isoformat()}\n"
            f"Mensaje:\n\"\"\"{entrada.mensaje}\"\"\"\n\nDevolvé el JSON.")


# ---------- chequeo de evidencia ----------
def evaluar_evidencia(consulta: str, fragmentos: list[dict]) -> tuple[bool, str]:
    if not fragmentos:
        return False, "no hay fragmentos que el rol pueda leer para esta consulta"
    texto_rec = normalizar(" ".join(f["texto"] for f in fragmentos))
    faltan = [c for c in codigos(consulta) if normalizar(c) not in texto_rec]
    if faltan:
        return False, f"los identificadores {faltan} no aparecen en los documentos recuperados"
    terminos = {raiz(t) for t in tokenizar(consulta) if len(t) >= 4 or any(c.isdigit() for c in t)}
    if not terminos:
        return False, "la consulta no tiene términos de contenido"
    mejor = max(len(terminos & {raiz(t) for t in tokenizar(f["texto"])}) / len(terminos) for f in fragmentos)
    if mejor < UMBRAL_COBERTURA:
        return False, f"cobertura de la consulta {mejor:.0%} < {UMBRAL_COBERTURA:.0%} en el mejor fragmento"
    return True, f"evidencia suficiente (cobertura {mejor:.0%})"


# ---------- proveedores ----------
class ProveedorExtractivo:
    """Proveedor offline y determinístico con la interfaz de la PE2 (completar). Solo ve el prompt,
    igual que un LLM: elige las oraciones del CONTEXTO más parecidas al mensaje y las cita.
    Se usa en tests y cuando no hay API key. No 'razona': es una línea base."""
    nombre, modelo = "extractivo", "extractivo-offline"

    def completar(self, sistema: str, mensajes: list[dict]) -> RespuestaLLM:
        prompt = mensajes[-1]["content"]
        contexto, _, resto = prompt.partition("\n\nCliente: ")
        mensaje = resto.split('Mensaje:\n"""', 1)[1].rsplit('"""', 1)[0]
        frags = re.findall(r"\[(\d+)\] \([^)]*\)\n(.*?)(?=\n\n\[\d+\] \(|\Z)", contexto.removeprefix("CONTEXTO:\n"), re.S)
        q = {raiz(t) for t in tokenizar(mensaje)}
        cods = [normalizar(c) for c in codigos(mensaje)]
        candidatas = []
        for n, texto in frags:
            cuerpo = re.sub(r"^\[[^\]]*\]\s*", "", texto)
            for linea in cuerpo.split("\n"):
                # si la línea menciona un código de la consulta se toma ENTERA (un registro no se parte:
                # partirlo mezcla el estado de un reclamo con el de otro)
                if cods and any(c in normalizar(linea) for c in cods):
                    unidades = [linea]
                else:
                    unidades = re.split(r"(?<=[a-záéíóú%)])[.]\s+(?=[A-ZÁÉÍÓÚ¿])", linea)
                for o in unidades:
                    toks = {raiz(t) for t in tokenizar(o)}
                    s = len(q & toks) + 3 * sum(c in normalizar(o) for c in cods)
                    candidatas.append((s, -int(n), o.strip().rstrip(".") + ".", n))
        candidatas.sort(reverse=True)
        elegidas = []
        for c in candidatas:
            if c[0] > 0 and not any(c[2][:60] in e[2] or e[2][:60] in c[2] for e in elegidas):
                elegidas.append(c)
            if len(elegidas) == 2:
                break
        respuesta = " ".join(f"{o} [{n}]" for _, _, o, n in elegidas) or "Calidad lo confirmará con el documento vigente."
        lotes = re.findall(r"LT-20\d{2}-\d{4,6}", mensaje)
        m = normalizar(mensaje)
        tipo = ("pedido_certificado" if "certificado" in m else
                "reclamo_producto" if any(w in m for w in ("reclamo", "defecto", "vinieron", "vienen")) and lotes else
                "consulta_tecnica")
        salida = {
            "tipo": tipo,
            "categoria_defecto": "otro" if tipo == "reclamo_producto" else "no_aplica",
            "lote": lotes[0] if lotes else None, "producto": None,
            "evidencia_faltante": ["numero_lote"] if tipo == "pedido_certificado" and not lotes else [],
            "prioridad": "baja" if tipo != "reclamo_producto" else "media",
            "resumen": (mensaje[:280] + "…") if len(mensaje) > 280 else mensaje.ljust(20, "."),
            "respuesta_sugerida": ("Según la documentación vigente de LISA: " + respuesta)[:1200].ljust(40, "."),
            "confianza": 0.8 if elegidas else 0.2,
        }
        return RespuestaLLM(json.dumps(salida, ensure_ascii=False), len(prompt) // 4, 120, "end_turn")


def proveedor_por_defecto():
    """LLM real (proveedores de la PE2) si hay API key; si no, el extractivo offline."""
    eleccion = os.getenv("RAG_PROVEEDOR", "auto")
    if eleccion == "extractivo" or (eleccion == "auto" and not (os.getenv("ANTHROPIC_API_KEY") or os.getenv("OPENAI_API_KEY"))):
        return ProveedorExtractivo()
    from ..config import Config
    from ..proveedores import crear_proveedor
    c = Config()
    return crear_proveedor(c.proveedor, c.modelo, c.max_tokens, c.temperatura, c.timeout_s)


# ---------- responder ----------
def responder(entrada: EntradaRAG | dict, proveedor=None, k: int = K_CONTEXTO, config: str = "A",
              coleccion=None) -> RespuestaRAG:
    entrada = entrada if isinstance(entrada, EntradaRAG) else EntradaRAG.model_validate(entrada)
    proveedor = proveedor or proveedor_por_defecto()
    fragmentos = buscar(entrada.mensaje, entrada.usuario, k=k, config=config, coleccion=coleccion)

    ok, motivo = evaluar_evidencia(entrada.mensaje, fragmentos)
    if not ok:  # no se llama al modelo: no hay nada para inventar
        return RespuestaRAG(requiere_humano=True, motivo=motivo, proveedor=proveedor.nombre)

    try:
        r = proveedor.completar(SISTEMA_RAG, [{"role": "user", "content": construir_prompt(entrada, fragmentos)}])
        salida = Salida.model_validate(extraer_json(r.texto), context={"mensaje": entrada.mensaje})
    except (ErrorProveedor, ValueError, ValidationError) as e:
        return RespuestaRAG(requiere_humano=True, motivo=f"la respuesta del modelo no validó: {str(e)[:200]}",
                            proveedor=proveedor.nombre)

    citas = sorted({int(n) for n in re.findall(r"\[(\d+)\]", salida.respuesta_sugerida)})
    invalidas = [n for n in citas if not 1 <= n <= len(fragmentos)]
    fuentes = [Fuente(n=n, documento=fragmentos[n - 1]["documento"], seccion=fragmentos[n - 1]["seccion"],
                      fragmento_id=fragmentos[n - 1]["fragmento_id"], puntaje=fragmentos[n - 1]["puntaje"])
               for n in citas if n not in invalidas]
    if invalidas or not fuentes:
        return RespuestaRAG(salida=salida, requiere_humano=True, proveedor=proveedor.nombre,
                            motivo="la respuesta no cita fuentes válidas del contexto")
    if salida.confianza < UMBRAL_CONFIANZA:
        return RespuestaRAG(salida=salida, fuentes=fuentes, requiere_humano=True, proveedor=proveedor.nombre,
                            motivo=f"confianza {salida.confianza} < {UMBRAL_CONFIANZA}")
    return RespuestaRAG(salida=salida, fuentes=fuentes, requiere_humano=False, motivo=motivo,
                        proveedor=proveedor.nombre)
