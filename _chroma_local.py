"""Sustituto mínimo de ChromaDB con la misma interfaz (PersistentClient, Collection.add/query/get/count).

Existe solo porque el entorno donde se generó parte de la evidencia no tenía acceso a PyPI.
Implementa lo que usa el módulo RAG: espacio coseno, filtros `where` por igualdad/$eq/$and/$in
aplicados ANTES de calcular similitudes (igual que Chroma), y persistencia en disco.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

__version__ = "local-0.1"


def _cumple(meta: dict, where: dict | None) -> bool:
    if not where:
        return True
    for clave, cond in where.items():
        if clave == "$and":
            if not all(_cumple(meta, c) for c in cond):
                return False
        elif clave == "$or":
            if not any(_cumple(meta, c) for c in cond):
                return False
        elif isinstance(cond, dict):
            op, val = next(iter(cond.items()))
            v = meta.get(clave)
            ok = {"$eq": v == val, "$ne": v != val, "$in": v in val, "$nin": v not in val}.get(op)
            if ok is None:
                raise ValueError(f"operador no soportado: {op}")
            if not ok:
                return False
        elif meta.get(clave) != cond:
            return False
    return True


class Collection:
    def __init__(self, nombre: str, ruta: Path, metadata: dict | None = None):
        self.name, self._ruta, self.metadata = nombre, ruta, metadata or {}
        self._ids, self._docs, self._metas, self._embs = [], [], [], []
        if ruta.exists():
            d = json.loads(ruta.read_text(encoding="utf-8"))
            self._ids, self._docs, self._metas = d["ids"], d["documents"], d["metadatas"]
            self._embs, self.metadata = d["embeddings"], d.get("metadata", {})

    def _guardar(self):
        self._ruta.write_text(json.dumps({"ids": self._ids, "documents": self._docs, "metadatas": self._metas,
                                          "embeddings": self._embs, "metadata": self.metadata}), encoding="utf-8")

    def count(self) -> int:
        return len(self._ids)

    def add(self, ids, documents, metadatas, embeddings):
        if len(set(ids) | set(self._ids)) != len(ids) + len(self._ids):
            raise ValueError("ids duplicados")
        self._ids += list(ids); self._docs += list(documents)
        self._metas += list(metadatas); self._embs += [list(map(float, e)) for e in embeddings]
        self._guardar()

    def get(self, where=None, include=("documents", "metadatas"), ids=None):
        idx = [i for i, m in enumerate(self._metas)
               if _cumple(m, where) and (ids is None or self._ids[i] in ids)]
        r = {"ids": [self._ids[i] for i in idx]}
        r["documents"] = [self._docs[i] for i in idx] if "documents" in include else None
        r["metadatas"] = [self._metas[i] for i in idx] if "metadatas" in include else None
        return r

    def query(self, query_embeddings, n_results=10, where=None, include=("documents", "metadatas", "distances")):
        idx = [i for i, m in enumerate(self._metas) if _cumple(m, where)]  # filtro ANTES de rankear
        out = {"ids": [], "documents": [], "metadatas": [], "distances": []}
        for q in query_embeddings:
            if not idx:
                for k in out:
                    out[k].append([])
                continue
            E = np.array([self._embs[i] for i in idx]); qv = np.array(q)
            sims = E @ qv / (np.linalg.norm(E, axis=1) * np.linalg.norm(qv) + 1e-12)
            orden = np.argsort(-sims)[:n_results]
            out["ids"].append([self._ids[idx[j]] for j in orden])
            out["documents"].append([self._docs[idx[j]] for j in orden])
            out["metadatas"].append([self._metas[idx[j]] for j in orden])
            out["distances"].append([float(1 - sims[j]) for j in orden])
        return out


class PersistentClient:
    def __init__(self, path: str):
        self._dir = Path(path); self._dir.mkdir(parents=True, exist_ok=True)

    def _ruta(self, nombre):
        return self._dir / f"{nombre}.local.json"

    def get_or_create_collection(self, name, metadata=None, embedding_function=None):
        return Collection(name, self._ruta(name), metadata)

    def get_collection(self, name, embedding_function=None):
        if not self._ruta(name).exists():
            raise ValueError(f"Collection {name} does not exist.")
        return Collection(name, self._ruta(name))

    def delete_collection(self, name):
        if self._ruta(name).exists():
            self._ruta(name).unlink()
