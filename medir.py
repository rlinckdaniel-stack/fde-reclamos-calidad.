"""Corre el motor sobre las 5 consultas de la PE2 y guarda la tabla de medición.

    python scripts/medir.py

Genera en resultados/:
  - mediciones.json / mediciones.csv / mediciones.md  (tabla + promedios + comparación con metas PE1)
  - ejecucion_medicion.log                            (salida real de la terminal)
"""
from __future__ import annotations

import csv
import json
import logging
import statistics as st
import sys
from datetime import datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from src.config import (  # noqa: E402
    META_COSTO_USD, META_EXACTITUD, META_INVENTADOS, META_LATENCIA_MS, Config)
from src.motor import Motor, configurar_logging  # noqa: E402

RES = RAIZ / "resultados"


class Tee:
    """Escribe a la terminal y a un archivo a la vez (evidencia de la salida real)."""

    def __init__(self, *streams):
        self.streams = streams

    def write(self, s):
        for x in self.streams:
            x.write(s)
            x.flush()

    def flush(self):
        for x in self.streams:
            x.flush()


def main() -> int:
    RES.mkdir(exist_ok=True)
    consultas = json.loads((RAIZ / "consultas" / "consultas_pe2.json").read_text(encoding="utf-8"))
    archivo_log = open(RES / "ejecucion_medicion.log", "w", encoding="utf-8")
    sys.stdout = Tee(sys.__stdout__, archivo_log)
    sys.stderr = Tee(sys.__stderr__, archivo_log)
    configurar_logging(logging.INFO)

    cfg = Config()
    print(f"$ python scripts/medir.py   # {datetime.now():%Y-%m-%d %H:%M:%S} | {cfg.proveedor}/{cfg.modelo}")
    motor = Motor(config=cfg)
    filas = []
    for q in consultas:
        print(f"\n=== Consulta {q['id']}: {q['descripcion']} ===")
        r = motor.procesar(q["entrada"])
        m = r.metricas
        tipo = r.salida.tipo.value if r.ok else None
        lote = r.salida.lote if r.ok else None
        fila = {
            "id": q["id"],
            "consulta": q["descripcion"],
            "valido": r.ok,
            "intentos": m.intentos,
            "tokens_entrada": m.tokens_entrada,
            "tokens_salida": m.tokens_salida,
            "costo_usd": m.costo_usd,
            "latencia_ms": m.latencia_ms,
            "tipo_obtenido": tipo,
            "tipo_correcto": bool(r.ok and tipo in q["esperado"]["tipo"]),
            "esperado_tipo": q["esperado"]["tipo"],
            "lote_obtenido": lote,
            "lote_correcto": bool(r.ok and lote == q["esperado"]["lote"]),
            "campos_fallidos": r.error.campos_fallidos if r.error else [],
            "tipo_error": r.error.tipo_error if r.error else None,
        }
        filas.append(fila)
        print(r.model_dump_json(indent=2, exclude_none=True))

    n = len(filas)
    prom = {
        "tokens_entrada": st.mean(f["tokens_entrada"] for f in filas),
        "tokens_salida": st.mean(f["tokens_salida"] for f in filas),
        "costo_usd": st.mean(f["costo_usd"] for f in filas),
        "latencia_ms": st.mean(f["latencia_ms"] for f in filas),
        "latencia_max_ms": max(f["latencia_ms"] for f in filas),
        "tasa_validas": sum(f["valido"] for f in filas) / n,
        "exactitud_tipo": sum(f["tipo_correcto"] for f in filas) / n,
        "exactitud_lote": sum(f["lote_correcto"] for f in filas) / n,
        "lotes_inventados": sum(1 for f in filas if f["valido"] and f["lote_obtenido"]
                                and not f["lote_correcto"]),
        "rechazos_por_invencion": sum(1 for f in filas if "lote" in f["campos_fallidos"]),
    }
    metas = {
        "latencia_ms": META_LATENCIA_MS,
        "exactitud": META_EXACTITUD,
        "inventados": META_INVENTADOS,
        "costo_usd": META_COSTO_USD,
    }
    comparacion = {
        "latencia_promedio_cumple": prom["latencia_ms"] < META_LATENCIA_MS,
        "latencia_max_cumple": prom["latencia_max_ms"] < META_LATENCIA_MS,
        "exactitud_tipo_cumple": prom["exactitud_tipo"] >= META_EXACTITUD,
        "inventados_cumple": prom["lotes_inventados"] <= META_INVENTADOS,
        "costo_cumple": None if META_COSTO_USD is None else prom["costo_usd"] <= META_COSTO_USD,
    }
    salida = {"fecha": datetime.now().isoformat(timespec="seconds"), "proveedor": cfg.proveedor,
              "modelo": cfg.modelo, "filas": filas, "promedios": prom, "metas": metas,
              "comparacion": comparacion}
    (RES / "mediciones.json").write_text(json.dumps(salida, indent=2, ensure_ascii=False), encoding="utf-8")

    with open(RES / "mediciones.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=[k for k in filas[0] if k != "campos_fallidos"])
        w.writeheader()
        for f in filas:
            w.writerow({k: v for k, v in f.items() if k != "campos_fallidos"})

    si = lambda b: "Sí" if b else "No"  # noqa: E731
    md = ["| # | Consulta | ¿Validó? | Tokens (entrada / salida) | Costo USD | Latencia ms |",
          "|---|---|---|---|---|---|"]
    for f in filas:
        md.append(f"| {f['id']} | {f['consulta']} | {si(f['valido'])} ({f['intentos']} int.) | "
                  f"{f['tokens_entrada']} / {f['tokens_salida']} | {f['costo_usd']:.6f} | {f['latencia_ms']:.0f} |")
    md.append(f"| | **Promedio** | **{prom['tasa_validas']:.0%}** | **{prom['tokens_entrada']:.0f} / "
              f"{prom['tokens_salida']:.0f}** | **{prom['costo_usd']:.6f}** | **{prom['latencia_ms']:.0f}** |")
    (RES / "mediciones.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    print("\n" + "\n".join(md))
    print(f"\nExactitud de clasificación: {prom['exactitud_tipo']:.0%} (meta PE1 ≥ {META_EXACTITUD:.0%}) | "
          f"lotes inventados: {prom['lotes_inventados']} (meta 0) | "
          f"latencia máx: {prom['latencia_max_ms']:.0f} ms (meta HU1 < {META_LATENCIA_MS:.0f} ms)")
    print(f"Resultados guardados en {RES.relative_to(RAIZ)}/")
    sys.stdout, sys.stderr = sys.__stdout__, sys.__stderr__
    archivo_log.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
