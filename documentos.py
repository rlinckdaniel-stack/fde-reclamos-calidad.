"""Lectura y limpieza de los documentos de la ficha (Markdown con front matter)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

# Ruido típico de documentos exportados: encabezados/pies de página repetidos.
_RUIDO = [
    re.compile(r"^LAMINADOS INDUSTRIALES S\.A\..*$", re.M),
    re.compile(r"^P[aá]gina \d+ de \d+.*$", re.M),
]


@dataclass
class Documento:
    codigo: str
    titulo: str
    archivo: str
    revision: str
    roles: list[str]
    secciones: list[tuple[str, str]] = field(default_factory=list)  # (título de sección, texto)

    @property
    def texto(self) -> str:
        return "\n\n".join(f"## {s}\n{t}" for s, t in self.secciones)


def _front_matter(crudo: str) -> tuple[dict, str]:
    m = re.match(r"^---\n(.*?)\n---\n", crudo, re.S)
    if not m:
        raise ValueError("falta el bloque de metadatos (--- ... ---)")
    meta = {}
    for linea in m.group(1).splitlines():
        if ":" in linea:
            k, v = linea.split(":", 1)
            meta[k.strip()] = v.strip()
    return meta, crudo[m.end():]


def limpiar(texto: str) -> str:
    for patron in _RUIDO:
        texto = patron.sub("", texto)
    texto = re.sub(r"[ \t]+", " ", texto)
    texto = re.sub(r"\n{3,}", "\n\n", texto)
    return texto.strip()


def leer_documento(ruta: Path) -> Documento:
    meta, cuerpo = _front_matter(ruta.read_text(encoding="utf-8"))
    for clave in ("codigo", "titulo", "roles"):
        if not meta.get(clave):
            raise ValueError(f"{ruta.name}: falta '{clave}' en los metadatos")
    cuerpo = limpiar(cuerpo)
    secciones: list[tuple[str, str]] = []
    partes = re.split(r"^##\s+(.+)$", cuerpo, flags=re.M)
    if partes[0].strip():
        secciones.append(("Introducción", partes[0].strip()))
    for i in range(1, len(partes), 2):
        secciones.append((partes[i].strip(), partes[i + 1].strip()))
    return Documento(
        codigo=meta["codigo"], titulo=meta["titulo"], archivo=ruta.name,
        revision=meta.get("revision", ""), roles=[r.strip() for r in meta["roles"].split(",") if r.strip()],
        secciones=[s for s in secciones if s[1]],
    )


def leer_carpeta(carpeta: str | Path) -> list[Documento]:
    rutas = sorted(Path(carpeta).glob("*.md"))
    if not rutas:
        raise FileNotFoundError(f"no hay documentos .md en {carpeta}")
    return [leer_documento(r) for r in rutas]
