"""Normalización y tokenización compartidas por BM25, embeddings y chequeo de evidencia.

Los códigos del negocio (LT-2026-01543, RC-2026-0147, LF-1010-070, D-07) se conservan como
un solo token y además se agregan sus partes: así "LF-1010-070" matchea exacto y "1010" también.
"""
from __future__ import annotations

import re
import unicodedata

STOPWORDS = set("""
a al algo algun alguna algunas alguno algunos ante antes aqui asi aun cada como con contra cual cuales
cuando cuanto cuantos cuantas cuanta de del desde donde dos el ella ellas ellos en entre era es esa esas ese eso esos esta
estan estas este esto estos fue fueron ha han hay hasta la las le les lo los mas me mi mis muy nada ni no nos nuestra
nuestro o os otra otro para pero poco por porque puede pueden que quien se sea segun ser si sin sobre son su sus
tambien tan te tiene tienen todo todos tu un una unas uno unos y ya yo hola buen buenos dia dias gracias
necesito necesitamos quiero queremos saber pueden podrian favor
""".split())

_TOKEN = re.compile(r"[a-z0-9]+(?:[-./,][a-z0-9]+)*")
_CODIGO = re.compile(r"\b[A-Za-z]{1,5}-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*\b|\b\d{4,}\b")


def normalizar(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto.lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def tokenizar(texto: str, quitar_stopwords: bool = True) -> list[str]:
    salida: list[str] = []
    for tok in _TOKEN.findall(normalizar(texto)):
        partes = re.split(r"[-./,]", tok)
        candidatos = [tok] + (partes if len(partes) > 1 else [])
        for c in candidatos:
            if not c or (quitar_stopwords and c in STOPWORDS) or (len(c) < 2 and not c.isdigit()):
                continue
            salida.append(c)
    return salida


def codigos(texto: str) -> list[str]:
    """Identificadores exactos mencionados (lotes, reclamos, productos, normas, defectos)."""
    vistos = []
    for m in _CODIGO.findall(texto):
        if any(ch.isdigit() for ch in m) and m.upper() not in vistos:
            vistos.append(m.upper())
    return vistos


def raiz(token: str) -> str:
    """Raíz muy simple (prefijo de 5 letras) para comparar plural/singular y conjugaciones."""
    return token if any(c.isdigit() for c in token) else token[:5]
