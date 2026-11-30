"""Tests offline (sin API key): contrato, reintento y errores estructurados."""
import json
import sys
import types

import pytest
from pydantic import ValidationError

from src.config import Config, calcular_costo_usd
from src.contrato import Entrada, Salida
from src.motor import Motor, extraer_json
from src.proveedores import ErrorProveedor, RespuestaLLM

MENSAJE = "Las chapas del lote LT-2026-01543 vienen onduladas, la línea está parada."
ENTRADA = {"cliente": "Metalúrgica Andina", "canal": "whatsapp", "fecha_recepcion": "2026-11-18",
           "mensaje": MENSAJE}
OK = {"tipo": "reclamo_producto", "categoria_defecto": "planitud", "lote": "LT-2026-01543",
      "producto": "chapa laminada", "evidencia_faltante": ["fotos_con_escala", "cantidad_afectada"],
      "prioridad": "alta", "resumen": "Chapas del lote LT-2026-01543 con ondulación; línea parada.",
      "respuesta_sugerida": "Gracias por avisarnos. Para analizarlo, ¿nos envían fotos con escala y la cantidad?",
      "confianza": 0.9}


class Falso:
    nombre, modelo = "prueba", "claude-haiku-4-5"

    def __init__(self, respuestas):
        self.respuestas = list(respuestas)
        self.llamadas = []

    def completar(self, sistema, mensajes):
        self.llamadas.append(list(mensajes))
        r = self.respuestas.pop(0)
        if isinstance(r, Exception):
            raise r
        return RespuestaLLM(r if isinstance(r, str) else json.dumps(r), 500, 150, "end_turn")


def motor(respuestas):
    return Motor(proveedor=Falso(respuestas), config=Config(proveedor="prueba", modelo="claude-haiku-4-5"))


# ---------- contrato ----------
def test_salida_valida():
    s = Salida.model_validate(OK, context={"mensaje": MENSAJE})
    assert s.tipo.value == "reclamo_producto"


@pytest.mark.parametrize("campo,valor", [
    ("tipo", "queja"),                 # Enum
    ("confianza", 1.4),                # rango
    ("lote", "2026-1543"),             # patrón
    ("resumen", "corto"),              # largo mínimo
    ("categoria_defecto", "no_aplica"),  # regla cruzada
])
def test_reglas_de_validacion(campo, valor):
    with pytest.raises(ValidationError):
        Salida.model_validate({**OK, campo: valor}, context={"mensaje": MENSAJE})


def test_lote_inventado_se_rechaza():
    with pytest.raises(ValidationError, match="inventado"):
        Salida.model_validate({**OK, "lote": "LT-2026-99999"}, context={"mensaje": MENSAJE})


def test_sin_lote_exige_pedirlo():
    with pytest.raises(ValidationError, match="numero_lote"):
        Salida.model_validate({**OK, "lote": None}, context={"mensaje": MENSAJE})


def test_entrada_fecha_futura():
    with pytest.raises(ValidationError):
        Entrada.model_validate({**ENTRADA, "fecha_recepcion": "2099-01-01"})


# ---------- motor ----------
def test_ok_primer_intento_y_metricas():
    r = motor([OK]).procesar(ENTRADA)
    assert r.ok and r.metricas.intentos == 1
    assert r.metricas.tokens_entrada == 500 and r.metricas.tokens_salida == 150
    assert r.metricas.costo_usd == pytest.approx(calcular_costo_usd("claude-haiku-4-5", 500, 150))
    assert r.metricas.latencia_ms >= 0


def test_reintento_corrige_y_acumula_tokens():
    m = motor([{**OK, "prioridad": "urgente"}, OK])
    r = m.procesar(ENTRADA)
    assert r.ok and r.metricas.intentos == 2 and r.metricas.tokens_entrada == 1000
    # el reintento le pasa al modelo el campo que falló
    assert "prioridad" in m.proveedor.llamadas[1][-1]["content"]


def test_dos_fallas_error_estructurado_con_campos():
    r = motor([{**OK, "confianza": 2}, {**OK, "confianza": 2, "tipo": "x"}]).procesar(ENTRADA)
    assert not r.ok and r.error.tipo_error == "validacion" and r.error.intentos == 2
    assert set(r.error.campos_fallidos) >= {"confianza", "tipo"}
    assert r.error.accion == "derivar_a_analista"


def test_json_roto():
    r = motor(["no es json", "tampoco"]).procesar(ENTRADA)
    assert not r.ok and r.error.tipo_error == "json_invalido"


def test_json_con_fences():
    assert extraer_json("```json\n{\"a\": 1}\n```") == {"a": 1}


def test_error_api_reintentable(monkeypatch):
    monkeypatch.setattr("src.motor.ESPERA_REINTENTO_S", 0)
    r = motor([ErrorProveedor("limite_uso", "429", True), OK]).procesar(ENTRADA)
    assert r.ok and r.metricas.intentos == 2


def test_error_api_no_reintentable():
    r = motor([ErrorProveedor("autenticacion", "401", False)]).procesar(ENTRADA)
    assert not r.ok and r.error.tipo_error == "autenticacion" and r.error.intentos == 1


def test_entrada_invalida_no_llama_al_modelo():
    m = motor([])
    r = m.procesar({**ENTRADA, "canal": "fax"})
    assert not r.ok and r.error.tipo_error == "entrada_invalida" and "canal" in r.error.campos_fallidos
    assert m.proveedor.llamadas == []


# ---------- proveedor Anthropic con SDK simulado (verifica el mapeo de usage y errores) ----------
def _sdk_falso(comportamiento):
    sdk = types.ModuleType("anthropic")

    class APIStatusError(Exception):
        def __init__(self, msg, status_code=500):
            super().__init__(msg)
            self.status_code = status_code

    class RateLimitError(APIStatusError): ...
    class AuthenticationError(APIStatusError): ...
    class APIConnectionError(Exception): ...

    class Mensajes:
        def create(self, **kw):
            assert kw["model"] and kw["system"] and kw["messages"]
            if comportamiento == "429":
                raise RateLimitError("rate", 429)
            if comportamiento == "red":
                raise APIConnectionError("sin red")
            blk = types.SimpleNamespace(type="text", text=json.dumps(OK))
            return types.SimpleNamespace(content=[blk], stop_reason="end_turn",
                                         usage=types.SimpleNamespace(input_tokens=812, output_tokens=233))

    class Anthropic:
        def __init__(self, **kw):
            self.messages = Mensajes()

    for c in (APIStatusError, RateLimitError, AuthenticationError, APIConnectionError, Anthropic):
        setattr(sdk, c.__name__, c)
    return sdk


@pytest.mark.parametrize("comp,tipo", [("ok", None), ("429", "limite_uso"), ("red", "conexion")])
def test_proveedor_anthropic(monkeypatch, comp, tipo):
    monkeypatch.setitem(sys.modules, "anthropic", _sdk_falso(comp))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setattr("src.motor.ESPERA_REINTENTO_S", 0)
    r = Motor(config=Config(proveedor="anthropic", modelo="claude-haiku-4-5")).procesar(ENTRADA)
    if tipo is None:
        assert r.ok and r.metricas.tokens_entrada == 812 and r.metricas.tokens_salida == 233
    else:
        assert not r.ok and r.error.tipo_error == tipo and r.error.intentos == 2


def test_falta_api_key(monkeypatch):
    monkeypatch.setitem(sys.modules, "anthropic", _sdk_falso("ok"))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    r = Motor(config=Config(proveedor="anthropic")).procesar(ENTRADA)
    assert not r.ok and r.error.tipo_error == "autenticacion"
