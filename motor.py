"""Motor LLM base – PE2 – Asistente de reclamos y certificados (LISA).

Recibe una consulta (Entrada), llama a un modelo real, valida la respuesta
contra Salida y devuelve un Resultado con métricas (tokens, costo, latencia).

Uso:
    python -m src.motor --cliente "Metalúrgica Andina" --canal email \
        --fecha 2026-11-20 --mensaje "Las chapas del lote LT-2026-01543 vienen onduladas..."
    python -m src.motor --archivo consultas/consultas_pe2.json --id 1
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import sys
import time
from datetime import date
from pathlib import Path

if __package__ in (None, ""):  # permite también `python src/motor.py`
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = "src"

from pydantic import ValidationError

from .config import Config, calcular_costo_usd
from .contrato import Entrada, ErrorEstructurado, Metricas, Resultado, Salida
from .prompts import SISTEMA, VERSION_PROMPT, armar_correccion, armar_mensaje_usuario
from .proveedores import ErrorProveedor, Proveedor, crear_proveedor

log = logging.getLogger("motor")

MAX_INTENTOS = 2  # 1 intento + 1 reintento (consigna PE2)
ESPERA_REINTENTO_S = 2.0


# ---------- utilidades ----------
def extraer_json(texto: str) -> dict:
    """Saca el objeto JSON de la respuesta (tolera ```json ... ``` o texto alrededor)."""
    t = texto.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    ini, fin = t.find("{"), t.rfind("}")
    if ini == -1 or fin <= ini:
        raise ValueError("la respuesta no contiene un objeto JSON")
    return json.loads(t[ini : fin + 1])


def campos_de_error(exc: ValidationError) -> tuple[list[str], list[str]]:
    """Devuelve (campos que fallaron, descripciones legibles por campo)."""
    campos, detalles = [], []
    for err in exc.errors():
        campo = ".".join(str(p) for p in err["loc"])
        msg = err["msg"].removeprefix("Value error, ")
        if not campo:  # errores de reglas cruzadas: "campo: explicación"
            campo = msg.split(":", 1)[0].strip() if ":" in msg else "__modelo__"
        campos.append(campo)
        recibido = err.get("input")
        recibido_txt = f" (recibido: {recibido!r})" if not isinstance(recibido, dict) else ""
        detalles.append(f"{campo}: {msg}{recibido_txt}")
    return list(dict.fromkeys(campos)), detalles


# ---------- motor ----------
class Motor:
    def __init__(self, proveedor: Proveedor | None = None, config: Config | None = None):
        self.config = config or Config()
        self.proveedor = proveedor  # se crea al primer uso (permite inyectar uno falso en tests)

    def _get_proveedor(self) -> Proveedor:
        if self.proveedor is None:
            c = self.config
            self.proveedor = crear_proveedor(c.proveedor, c.modelo, c.max_tokens, c.temperatura, c.timeout_s)
        return self.proveedor

    def procesar(self, datos: dict | Entrada) -> Resultado:
        c = self.config
        met = Metricas(proveedor=c.proveedor, modelo=c.modelo)

        # 1) Validar la entrada
        try:
            entrada = datos if isinstance(datos, Entrada) else Entrada.model_validate(datos)
        except ValidationError as e:
            campos, detalles = campos_de_error(e)
            log.error("Entrada inválida. Campos: %s", campos)
            for d in detalles:
                log.error("  - %s", d)
            return Resultado(ok=False, metricas=met, error=ErrorEstructurado(
                tipo_error="entrada_invalida", mensaje="; ".join(detalles),
                campos_fallidos=campos, intentos=0, reintentable=False))

        try:
            proveedor = self._get_proveedor()
        except ErrorProveedor as e:
            log.error("No se pudo inicializar el proveedor: %s", e.mensaje)
            return Resultado(ok=False, metricas=met, error=ErrorEstructurado(
                tipo_error=e.tipo, mensaje=e.mensaje, intentos=0, reintentable=e.reintentable))
        except (ImportError, ValueError) as e:
            log.error("Configuración inválida: %s", e)
            return Resultado(ok=False, metricas=met, error=ErrorEstructurado(
                tipo_error="configuracion", mensaje=f"{e} (¿corriste pip install -r requirements.txt?)",
                intentos=0, reintentable=False))

        mensajes = [{"role": "user", "content": armar_mensaje_usuario(
            entrada.cliente, entrada.canal.value, entrada.fecha_recepcion.isoformat(), entrada.mensaje)}]
        log.info("Consulta de '%s' por %s | modelo=%s | prompt=%s",
                 entrada.cliente, entrada.canal.value, c.modelo, VERSION_PROMPT)

        t_total = time.perf_counter()
        ultimo_error: ErrorEstructurado | None = None

        for intento in range(1, MAX_INTENTOS + 1):
            met.intentos = intento
            t0 = time.perf_counter()
            # 2) Llamada real al modelo
            try:
                resp = proveedor.completar(SISTEMA, mensajes)
            except ErrorProveedor as e:
                log.error("Intento %d: error de API [%s] %s", intento, e.tipo, e.mensaje)
                ultimo_error = ErrorEstructurado(tipo_error=e.tipo, mensaje=e.mensaje,
                                                 intentos=intento, reintentable=e.reintentable)
                if e.reintentable and intento < MAX_INTENTOS:
                    log.warning("Reintentando en %.0f s...", ESPERA_REINTENTO_S)
                    time.sleep(ESPERA_REINTENTO_S)
                    continue
                break

            # 3) Medición con el campo usage
            met.tokens_entrada += resp.tokens_entrada
            met.tokens_salida += resp.tokens_salida
            met.costo_usd = calcular_costo_usd(c.modelo, met.tokens_entrada, met.tokens_salida)
            log.info("Intento %d: %d ms | tokens in/out %d/%d | stop=%s", intento,
                     round((time.perf_counter() - t0) * 1000), resp.tokens_entrada,
                     resp.tokens_salida, resp.stop_reason)

            # 4) Validación contra Salida
            try:
                datos_salida = extraer_json(resp.texto)
                salida = Salida.model_validate(datos_salida, context={"mensaje": entrada.mensaje})
            except (ValueError, json.JSONDecodeError) as e:
                if isinstance(e, ValidationError):
                    campos, detalles = campos_de_error(e)
                    tipo = "validacion"
                else:
                    campos, detalles = ["__json__"], [f"__json__: {e}"]
                    tipo = "json_invalido"
                log.warning("Intento %d: la salida NO validó. Campos que fallaron: %s", intento, campos)
                for d in detalles:
                    log.warning("  - %s", d)
                ultimo_error = ErrorEstructurado(tipo_error=tipo, mensaje="; ".join(detalles),
                                                 campos_fallidos=campos, intentos=intento, reintentable=False)
                if intento < MAX_INTENTOS:
                    log.warning("Reintentando con los errores por campo como corrección...")
                    mensajes += [{"role": "assistant", "content": resp.texto},
                                 {"role": "user", "content": armar_correccion(detalles)}]
                continue

            met.latencia_ms = round((time.perf_counter() - t_total) * 1000, 1)
            met.costo_usd = round(met.costo_usd, 6)
            log.info("OK: salida validada en %d intento(s) | %.1f ms | USD %.6f",
                     intento, met.latencia_ms, met.costo_usd)
            return Resultado(ok=True, salida=salida, metricas=met)

        met.latencia_ms = round((time.perf_counter() - t_total) * 1000, 1)
        met.costo_usd = round(met.costo_usd, 6)
        log.error("FALLÓ tras %d intento(s): %s -> se deriva a la analista", met.intentos,
                  ultimo_error.tipo_error if ultimo_error else "desconocido")
        return Resultado(ok=False, error=ultimo_error, metricas=met)


# ---------- CLI ----------
def configurar_logging(nivel: int = logging.INFO) -> None:
    logging.basicConfig(level=nivel, format="%(asctime)s %(levelname)-7s %(name)s | %(message)s",
                        datefmt="%H:%M:%S", stream=sys.stderr, force=True)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Motor LLM PE2 – reclamos y certificados LISA")
    p.add_argument("--archivo", help="JSON con una lista de consultas")
    p.add_argument("--id", type=int, help="id de la consulta dentro de --archivo")
    p.add_argument("--cliente")
    p.add_argument("--canal", default="email")
    p.add_argument("--fecha", default=date.today().isoformat())
    p.add_argument("--mensaje")
    a = p.parse_args(argv)
    configurar_logging()

    if a.archivo:
        consultas = json.loads(Path(a.archivo).read_text(encoding="utf-8"))
        sel = [q for q in consultas if a.id is None or q["id"] == a.id]
        if not sel:
            p.error(f"no hay consulta con id={a.id}")
        datos = sel[0]["entrada"]
    else:
        datos = {"cliente": a.cliente, "canal": a.canal, "fecha_recepcion": a.fecha, "mensaje": a.mensaje}

    res = Motor().procesar(datos)
    print(res.model_dump_json(indent=2, exclude_none=True))
    return 0 if res.ok else 1


if __name__ == "__main__":
    sys.exit(main())
