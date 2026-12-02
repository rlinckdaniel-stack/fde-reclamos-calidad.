"""Funciones de embedding.

- "chroma-default" (por defecto): el modelo ONNX all-MiniLM-L6-v2 que trae ChromaDB.
- "lsa" (respaldo offline): TF-IDF de palabras + SVD truncada a 16 dimensiones (análisis semántico
  latente) entrenado sobre el corpus en la ingesta. Ignora los códigos (ver tokenizar_palabras). Corre sin internet y es reproducible, pero es un modelo semántico
  débil: sirve para el checkpoint, no para producción.
- "st:<modelo>": sentence-transformers, p. ej. st:intfloat/multilingual-e5-small.
Los vectores se calculan acá y se pasan a Chroma como `embeddings=`/`query_embeddings=`,
así el código no depende de la API de embedding functions, que cambió entre versiones.
"""
from __future__ import annotations

import os
import pickle
from pathlib import Path

import numpy as np

from .texto import tokenizar


def tokenizar_palabras(texto: str) -> list[str]:
    """Solo palabras (sin tokens con dígitos). Emula un modelo preentrenado general, que no
    aprendió los identificadores internos del cliente: para él RC-2026-0147 y RC-2026-0151
    son casi lo mismo. Así la comparación vectorial vs. híbrida no queda inflada a favor del vector."""
    return [t for t in tokenizar(texto) if not any(c.isdigit() for c in t)]


class EmbeddingLSA:
    nombre = "lsa"

    def __init__(self, dimensiones: int | None = None):
        dimensiones = dimensiones or int(os.getenv("RAG_LSA_DIM", "16"))
        self.dimensiones = dimensiones
        self._tfidf = None
        self._svd = None

    def ajustar(self, textos: list[str]) -> "EmbeddingLSA":
        from sklearn.decomposition import TruncatedSVD
        from sklearn.feature_extraction.text import TfidfVectorizer

        self._tfidf = TfidfVectorizer(tokenizer=tokenizar_palabras, lowercase=False, token_pattern=None,
                                      sublinear_tf=True, min_df=1)
        X = self._tfidf.fit_transform(textos)
        n = max(2, min(self.dimensiones, X.shape[0] - 1, X.shape[1] - 1))
        self._svd = TruncatedSVD(n_components=n, random_state=42).fit(X)
        return self

    def __call__(self, textos: list[str]) -> list[list[float]]:
        V = self._svd.transform(self._tfidf.transform(textos))
        V = V / np.clip(np.linalg.norm(V, axis=1, keepdims=True), 1e-12, None)
        return V.tolist()


class EmbeddingExterno:
    def __init__(self, nombre: str):
        self.nombre = nombre
        if nombre == "chroma-default":
            from chromadb.utils import embedding_functions

            self._f = embedding_functions.DefaultEmbeddingFunction()
        elif nombre.startswith("st:"):
            from sentence_transformers import SentenceTransformer

            modelo = SentenceTransformer(nombre[3:])
            self._f = lambda xs: modelo.encode(list(xs), normalize_embeddings=True)
        else:
            raise ValueError(f"RAG_EMBEDDINGS desconocido: {nombre}")

    def ajustar(self, textos):  # modelos preentrenados: no se ajustan
        return self

    def __call__(self, textos: list[str]) -> list[list[float]]:
        return [list(map(float, v)) for v in self._f(list(textos))]


def crear_embedding(nombre: str | None = None):
    """Por defecto el modelo preentrenado de ChromaDB (all-MiniLM-L6-v2, ONNX). Si no se puede cargar
    (sin chromadb o sin internet para bajar el modelo) cae a LSA offline y lo avisa."""
    nombre = nombre or os.getenv("RAG_EMBEDDINGS", "chroma-default")
    if nombre == "lsa":
        return EmbeddingLSA()
    try:
        return EmbeddingExterno(nombre)
    except Exception as e:  # noqa: BLE001
        import sys
        print(f"AVISO: no se pudo cargar el embedding '{nombre}' ({e}); se usa LSA offline", file=sys.stderr)
        return EmbeddingLSA()


def guardar(emb, ruta: Path) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(emb, EmbeddingLSA):
        ruta.write_bytes(pickle.dumps(emb))
    else:
        ruta.write_text(emb.nombre, encoding="utf-8")


def cargar(ruta: Path):
    datos = ruta.read_bytes()
    try:
        return pickle.loads(datos)
    except Exception:
        return EmbeddingExterno(datos.decode())
