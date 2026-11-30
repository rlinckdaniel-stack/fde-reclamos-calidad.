"""Evidencia del manejo de errores del motor (salida real de la terminal).

    python scripts/demo_errores.py

Casos:
  A. Entrada inválida (fecha futura y mensaje corto): se rechaza antes de llamar al modelo.
  B. Error de la API real: se llama a Anthropic con una API key inválida -> 401 capturado.
  C. Salida inválida dos veces: proveedor de prueba que devuelve un JSON que viola el
     contrato (lote inventado, prioridad fuera del Enum, textos cortos y
     confianza > 1) -> registra campos, reintenta
     una vez y devuelve un error estructurado. Es el mismo código del motor; solo
     se reemplaza la respuesta del modelo para forzar el caso de forma reproducible.
Guarda todo en resultados/ejecucion_errores.log.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from scripts.medir import Tee  # noqa: E402
from src.config import Config  # noqa: E402
from src.motor import Motor, configurar_logging  # noqa: E402
from src.proveedores import RespuestaLLM  # noqa: E402

RES = RAIZ / "resultados"
CONSULTA = json.loads((RAIZ / "consultas" / "consultas_pe2.json").read_text(encoding="utf-8"))[0]["entrada"]


class ProveedorQueAlucina:
    """Simula un modelo que inventa el lote y no respeta la coherencia del contrato."""

    nombre, modelo = "prueba", "claude-haiku-4-5"

    def completar(self, sistema, mensajes):
        malo = {"tipo": "reclamo_producto", "categoria_defecto": "no_aplica", "lote": "LT-2026-99999",
                "producto": "chapa 1,6 mm", "evidencia_faltante": [], "prioridad": "urgente",
                "resumen": "Chapas onduladas", "respuesta_sugerida": "Lo vemos.", "confianza": 1.3}
        return RespuestaLLM(json.dumps(malo, ensure_ascii=False), 0, 0, "end_turn")


def main() -> int:
    RES.mkdir(exist_ok=True)
    fh = open(RES / "ejecucion_errores.log", "w", encoding="utf-8")
    sys.stdout = Tee(sys.__stdout__, fh)
    sys.stderr = Tee(sys.__stderr__, fh)
    configurar_logging()

    print("$ python scripts/demo_errores.py")
    print("\n=== A. Entrada inválida ===")
    malo = dict(CONSULTA, fecha_recepcion=(date.today() + timedelta(days=3)).isoformat(), mensaje="chapas mal")
    print(Motor().procesar(malo).model_dump_json(indent=2, exclude_none=True))

    print("\n=== B. Error de la API real (API key inválida) ===")
    clave_real = os.environ.get("ANTHROPIC_API_KEY")
    os.environ["ANTHROPIC_API_KEY"] = "sk-ant-clave-invalida-demo"
    try:
        r = Motor(config=Config(proveedor="anthropic")).procesar(CONSULTA)
        print(r.model_dump_json(indent=2, exclude_none=True))
    finally:
        if clave_real is None:
            os.environ.pop("ANTHROPIC_API_KEY", None)
        else:
            os.environ["ANTHROPIC_API_KEY"] = clave_real

    print("\n=== C. Salida inválida en ambos intentos (proveedor de prueba) ===")
    r = Motor(proveedor=ProveedorQueAlucina(), config=Config(proveedor="prueba")).procesar(CONSULTA)
    print(r.model_dump_json(indent=2, exclude_none=True))

    sys.stdout, sys.stderr = sys.__stdout__, sys.__stderr__
    fh.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
