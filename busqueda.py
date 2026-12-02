"""Búsqueda híbrida con permisos: vectorial (ChromaDB) + BM25, fusionadas con Reciprocal Rank Fusion.

Regla de oro: el filtro por rol viaja como `where` en las DOS consultas a la base
(`collection.query` para el vector y `collection.get` para armar el índice BM25). Ningún
fragmento no permitido sale de la base, así que no hay nada que "filtrar después".
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from . import almacen, embeddings
from .bm25 import BM25
from .ingesta import nombre_coleccion
from .permisos import Usuario, filtro_rol
from .texto import codigos, tokenizar

K_RRF = 60          # constante estándar de RRF (Cormack et al., 2009)
CANDIDATOS = 20     # cuántos candidatos trae cada buscador antes de fusionar
PESO_BM25_CODIGO = 2.0  # si la consulta trae un identificador exacto, BM25 pesa el doble en la fusión


@lru_cache(maxsize=8)
def _coleccion_y_embedding(config: str, ruta_db: str):
    nombre = nombre_coleccion(config)
    col = almacen.cliente(Path(ruta_db)).get_collection(nombre, embedding_function=None)
    emb = embeddings.cargar(Path(ruta_db) / f"{nombre}.emb")
    return col, emb


def limpiar_cache():
    _coleccion_y_embedding.cache_clear()


def _vectorial(col, emb, consulta: str, where: dict, n: int) -> list[dict]:
    r = col.query(query_embeddings=emb([consulta]), n_results=n, where=where,
                  include=["documents", "metadatas", "distances"])
    return [{"id": i, "texto": d, "meta": m, "sim": 1 - dist}
            for i, d, m, dist in zip(r["ids"][0], r["documents"][0], r["metadatas"][0], r["distances"][0])]


def _bm25(col, consulta: str, where: dict, n: int) -> list[dict]:
    r = col.get(where=where, include=["documents", "metadatas"])  # solo lo permitido sale de la base
    if not r["ids"]:
        return []
    indice = BM25([tokenizar(t) for t in r["documents"]])
    pts = indice.puntajes(tokenizar(consulta))
    orden = sorted(range(len(pts)), key=lambda i: -pts[i])[:n]
    return [{"id": r["ids"][i], "texto": r["documents"][i], "meta": r["metadatas"][i], "bm25": pts[i]}
            for i in orden if pts[i] > 0]


def buscar(consulta: str, usuario: Usuario, k: int = 4, modo: str = "hibrida", config: str = "A",
           coleccion=None, ruta_db: Path | None = None) -> list[dict]:
    """Devuelve hasta k fragmentos permitidos para el rol: documento, fragmento_id, texto, puntaje."""
    if coleccion is None:
        col, emb = _coleccion_y_embedding(config, str(ruta_db or almacen.DIR_DB))
    else:
        col, emb = coleccion, embeddings.cargar(Path(ruta_db or almacen.DIR_DB) / f"{coleccion.name}.emb")
    where = filtro_rol(usuario)
    n = max(CANDIDATOS, k)

    vec = _vectorial(col, emb, consulta, where, n) if modo in ("hibrida", "vectorial") else []
    lex = _bm25(col, consulta, where, n) if modo in ("hibrida", "bm25") else []

    peso_bm25 = PESO_BM25_CODIGO if codigos(consulta) else 1.0
    fusion: dict[str, dict] = {}
    for lista, clave, peso in ((vec, "rank_vectorial", 1.0), (lex, "rank_bm25", peso_bm25)):
        for pos, item in enumerate(lista, start=1):
            e = fusion.setdefault(item["id"], {"item": item, "puntaje": 0.0, "rank_vectorial": None, "rank_bm25": None})
            e["puntaje"] += peso / (K_RRF + pos)
            e[clave] = pos
    orden = sorted(fusion.values(), key=lambda e: -e["puntaje"])[:k]
    return [{
        "documento": e["item"]["meta"]["documento"],
        "fragmento_id": e["item"]["id"],
        "seccion": e["item"]["meta"]["seccion"],
        "texto": e["item"]["texto"],
        "puntaje": round(e["puntaje"], 5),
        "rank_vectorial": e["rank_vectorial"],
        "rank_bm25": e["rank_bm25"],
    } for e in orden]
