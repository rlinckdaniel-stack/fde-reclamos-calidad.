"""BM25 Okapi (implementación propia, sin dependencias) sobre los fragmentos permitidos."""
from __future__ import annotations

import math
from collections import Counter


class BM25:
    def __init__(self, corpus_tokens: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.tf = [Counter(t) for t in corpus_tokens]
        self.largos = [len(t) for t in corpus_tokens]
        self.prom = sum(self.largos) / max(len(self.largos), 1)
        n = len(corpus_tokens)
        df = Counter(term for t in corpus_tokens for term in set(t))
        self.idf = {term: math.log(1 + (n - f + 0.5) / (f + 0.5)) for term, f in df.items()}

    def puntajes(self, consulta: list[str]) -> list[float]:
        out = []
        for tf, largo in zip(self.tf, self.largos):
            s = 0.0
            for term in consulta:
                f = tf.get(term, 0)
                if f:
                    s += self.idf[term] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * largo / self.prom))
            out.append(s)
        return out
