"""Dos estrategias de fragmentado para comparar en la medición top-k.

A (por_seccion): respeta los títulos ##; si una sección supera `tamano` caracteres se parte en
   ventanas con `solape`, cortando en límite de oración. Cada fragmento lleva su sección.
B (ventana_fija): concatena el documento y corta ventanas fijas de `tamano` caracteres con
   `solape`, sin mirar secciones (la sección registrada es la del inicio del fragmento).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .documentos import Documento


@dataclass(frozen=True)
class ConfigFragmentado:
    nombre: str
    estrategia: str  # por_seccion | ventana_fija
    tamano: int
    solape: int


CONFIGS = {
    "A": ConfigFragmentado("A", "por_seccion", tamano=450, solape=80),
    "B": ConfigFragmentado("B", "ventana_fija", tamano=1000, solape=150),
}


@dataclass
class Fragmento:
    fragmento_id: str
    documento: str
    seccion: str
    orden: int
    texto: str


def _ventanas(texto: str, tamano: int, solape: int) -> list[str]:
    """Corta en límites de renglón (un renglón = un registro/ítem) y, si un renglón es muy largo,
    en límites de oración. El solape son los últimos `solape` caracteres del trozo anterior."""
    if len(texto) <= tamano:
        return [texto]
    unidades: list[str] = []
    for linea in texto.split("\n"):
        unidades += [linea] if len(linea) <= tamano else re.split(r"(?<=[.:;])\s+", linea)
    trozos, actual = [], []
    for u in unidades:
        if actual and len("\n".join(actual + [u])) > tamano:
            previo = "\n".join(actual)
            trozos.append(previo)
            cola = previo[-solape:]
            cola = cola[cola.find(" ") + 1:] if " " in cola else cola
            actual = ["…" + cola.split("\n")[-1], u]
        else:
            actual.append(u)
    trozos.append("\n".join(actual))
    return [t.strip() for t in trozos if t.strip()]


def fragmentar(doc: Documento, cfg: ConfigFragmentado) -> list[Fragmento]:
    frags: list[Fragmento] = []
    if cfg.estrategia == "por_seccion":
        for seccion, texto in doc.secciones:
            for t in _ventanas(texto, cfg.tamano, cfg.solape):
                frags.append(Fragmento("", doc.codigo, seccion, len(frags), t))
    elif cfg.estrategia == "ventana_fija":
        # se arma el texto continuo recordando en qué offset empieza cada sección
        texto, inicios = "", []
        for seccion, t in doc.secciones:
            inicios.append((len(texto), seccion))
            texto += f"{seccion}. {t}\n"
        paso = cfg.tamano - cfg.solape
        for ini in range(0, max(len(texto) - cfg.solape, 1), paso):
            trozo = texto[ini:ini + cfg.tamano].strip()
            seccion = [s for off, s in inicios if off <= ini][-1]
            frags.append(Fragmento("", doc.codigo, seccion, len(frags), trozo))
    else:
        raise ValueError(f"estrategia desconocida: {cfg.estrategia}")
    for f in frags:
        f.fragmento_id = f"{doc.codigo}#{cfg.nombre}{f.orden:02d}"
        # encabezado contextual: el código y la sección viajan con el texto (ayuda a BM25 y al vector)
        f.texto = f"[{doc.codigo} · {f.seccion}] {f.texto}"
    return frags
