"""Acceso a la base vectorial.

Usa ChromaDB (PersistentClient). Si `chromadb` no está instalado, cae a un sustituto local con
la MISMA interfaz (src/rag/_chroma_local.py) y lo informa: `BACKEND` queda en "chroma-local".
La evidencia de la entrega imprime el backend usado, así nunca se confunde uno con otro.
Forzar el sustituto: RAG_BACKEND=local.
"""
from __future__ import annotations

import os
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
DIR_DB = Path(os.getenv("RAG_DB_DIR", RAIZ / "chroma_db"))


def _backend():
    if os.getenv("RAG_BACKEND", "").lower() != "local":
        try:
            import chromadb

            return chromadb, f"chromadb {chromadb.__version__}"
        except ImportError:
            pass
    from . import _chroma_local

    return _chroma_local, "chroma-local (sustituto: chromadb no instalado)"


_mod, BACKEND = _backend()


def cliente(ruta: Path | None = None):
    ruta = Path(ruta or DIR_DB)
    ruta.mkdir(parents=True, exist_ok=True)
    return _mod.PersistentClient(path=str(ruta))
