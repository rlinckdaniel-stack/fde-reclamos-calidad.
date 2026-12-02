"""Ingesta: documentos -> limpieza -> fragmentos -> embeddings -> ChromaDB con metadatos.

Uso (un solo comando):
    python -m src.rag.ingesta                       # documentos/ con configuración A
    python -m src.rag.ingesta --config B --carpeta documentos
"""
from __future__ import annotations

import argparse
import sys
import time
from collections import Counter
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    __package__ = "src.rag"

from . import almacen, embeddings
from .documentos import leer_carpeta
from .fragmentado import CONFIGS, fragmentar
from .permisos import metadatos_de_roles

CARPETA_DEFECTO = almacen.RAIZ / "documentos"


def nombre_coleccion(config: str) -> str:
    return f"lisa_calidad_{config}"


def ingestar(carpeta: str | Path = CARPETA_DEFECTO, config: str = "A", ruta_db: Path | None = None,
             verbose: bool = False):
    """Lee la carpeta de documentos y devuelve la colección de ChromaDB (se recrea desde cero)."""
    t0 = time.perf_counter()
    cfg = CONFIGS[config]
    docs = leer_carpeta(carpeta)
    ids, textos, metas = [], [], []
    for d in docs:
        roles_meta = metadatos_de_roles(d.roles)
        for f in fragmentar(d, cfg):
            ids.append(f.fragmento_id)
            textos.append(f.texto)
            metas.append({"documento": d.codigo, "titulo": d.titulo, "archivo": d.archivo,
                          "revision": d.revision, "seccion": f.seccion, "fragmento_id": f.fragmento_id,
                          "orden": f.orden, "config_fragmentado": cfg.nombre, **roles_meta})

    emb = embeddings.crear_embedding().ajustar(textos)
    vectores = emb(textos)

    cli = almacen.cliente(ruta_db)
    nombre = nombre_coleccion(config)
    try:
        cli.delete_collection(nombre)  # ingesta idempotente: misma entrada -> misma colección
    except Exception:
        pass
    col = cli.get_or_create_collection(nombre, metadata={"hnsw:space": "cosine"}, embedding_function=None)
    col.add(ids=ids, documents=textos, metadatas=metas, embeddings=vectores)
    embeddings.guardar(emb, Path(ruta_db or almacen.DIR_DB) / f"{nombre}.emb")

    if verbose:
        por_doc = Counter(m["documento"] for m in metas)
        print(f"Backend: {almacen.BACKEND} | embeddings: {emb.nombre} ({len(vectores[0])} dim)")
        print(f"Config {cfg.nombre}: {cfg.estrategia}, tamaño {cfg.tamano} car., solape {cfg.solape}")
        for d in docs:
            print(f"  {d.codigo:<13} {por_doc[d.codigo]:>3} fragmentos  roles={','.join(d.roles)}")
        print(f"Colección '{nombre}': {col.count()} fragmentos de {len(docs)} documentos "
              f"en {time.perf_counter() - t0:.2f} s")
    return col


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Ingesta de documentos LISA a ChromaDB")
    p.add_argument("--carpeta", default=str(CARPETA_DEFECTO))
    p.add_argument("--config", choices=list(CONFIGS), default="A")
    p.add_argument("--todas", action="store_true", help="ingesta las dos configuraciones (A y B)")
    a = p.parse_args(argv)
    for c in (CONFIGS if a.todas else [a.config]):
        ingestar(a.carpeta, c, verbose=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
