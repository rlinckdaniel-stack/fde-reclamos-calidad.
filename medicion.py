"""Medición top-k sobre las 10 preguntas de prueba, con las dos configuraciones de fragmentado.

Aciertos:
 - normal / restringida (con el rol autorizado): el documento esperado está entre los k primeros.
 - sin_respuesta: responder() devuelve requiere_humano = True.
 - restringida con el rol SIN permiso: ningún fragmento del documento en resultados (fuga = 0).

Uso: python -m src.rag.medicion [--k 3]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    __package__ = "src.rag"

from . import almacen
from .busqueda import buscar, limpiar_cache
from .fragmentado import CONFIGS
from .ingesta import ingestar
from .permisos import Usuario
from .respuesta import responder

PREGUNTAS = almacen.RAIZ / "consultas" / "preguntas_pe3.json"


def cargar_preguntas(ruta: Path = PREGUNTAS) -> list[dict]:
    return json.loads(Path(ruta).read_text(encoding="utf-8"))


def _entrada(p: dict, rol: str) -> dict:
    return {"cliente": "Prueba PE3", "canal": "email", "fecha_recepcion": "2026-11-30",
            "mensaje": p["pregunta"], "usuario": {"id": "eval", "rol": rol}}


def medir(config: str, k: int = 3, modo: str = "hibrida", preguntas=None) -> dict:
    preguntas = preguntas or cargar_preguntas()
    detalle, aciertos, fugas = [], 0, 0
    for p in preguntas:
        fila = {"id": p["id"], "tipo": p["tipo"]}
        if p["documento_esperado"] is None:
            r = responder(_entrada(p, p["rol"]), config=config)
            fila.update(acierto=r.requiere_humano, obtenido="requiere_humano" if r.requiere_humano else "respondió")
        else:
            res = buscar(p["pregunta"], Usuario(id="eval", rol=p["rol"]), k=k, modo=modo, config=config)
            docs = list(dict.fromkeys(f["documento"] for f in res))
            pos = docs.index(p["documento_esperado"]) + 1 if p["documento_esperado"] in docs else None
            frag = [i for i, f in enumerate(res, 1) if p.get("evidencia") and p["evidencia"] in f["texto"]]
            fila.update(acierto=pos is not None, posicion=pos, obtenido=docs,
                        frag_top1=bool(frag and frag[0] == 1), frag_topk=bool(frag))
            if p.get("rol_sin_permiso"):
                res2 = buscar(p["pregunta"], Usuario(id="eval", rol=p["rol_sin_permiso"]), k=k, modo=modo, config=config)
                fuga = any(f["documento"] == p["documento_esperado"] for f in res2)
                fugas += fuga
                fila["fuga_rol_sin_permiso"] = fuga
        aciertos += fila["acierto"]
        detalle.append(fila)
    con_doc = [d for d in detalle if d["tipo"] != "sin_respuesta"]
    return {"config": config, "modo": modo, "k": k, "aciertos": aciertos, "total": len(detalle),
            "hit_at_k_docs": sum(d["acierto"] for d in con_doc), "n_docs": len(con_doc),
            "mrr": round(sum(1 / d["posicion"] for d in con_doc if d.get("posicion")) / len(con_doc), 3),
            "frag_top1": sum(d.get("frag_top1", False) for d in con_doc),
            "frag_topk": sum(d.get("frag_topk", False) for d in con_doc),
            "abstenciones_ok": sum(d["acierto"] for d in detalle if d["tipo"] == "sin_respuesta"),
            "fugas": fugas, "detalle": detalle}


def comparar(k: int = 3) -> list[dict]:
    resultados = []
    for c in CONFIGS:
        ingestar(config=c)
        limpiar_cache()
        for modo in ("vectorial", "hibrida"):
            resultados.append(medir(c, k=k, modo=modo))
    return resultados


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--k", type=int, default=3)
    a = p.parse_args(argv)
    res = comparar(a.k)
    print(f"{'config':<7}{'modo':<11}{'doc@'+str(a.k):<7}{'frag@1':<8}{'frag@'+str(a.k):<8}{'abst.':<7}{'fugas':<7}total/10")
    for r in res:
        print(f"{r['config']:<7}{r['modo']:<11}{r['hit_at_k_docs']}/{r['n_docs']:<5}{r['frag_top1']}/{r['n_docs']:<6}"
              f"{r['frag_topk']}/{r['n_docs']:<6}{r['abstenciones_ok']}/2{'':<4}{r['fugas']:<7}{r['aciertos']}/{r['total']}")
    salida = almacen.RAIZ / "resultados" / "medicion_pe3.json"
    salida.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
