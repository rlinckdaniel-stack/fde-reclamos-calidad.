"""Roles de la ficha y filtro de permisos.

Cada fragmento guarda un booleano por rol (rol_<nombre>: True/False). El filtro se arma como
cláusula `where` de ChromaDB, de modo que la base solo devuelve lo que el rol puede leer:
el permiso se aplica EN la consulta, nunca después de recuperar.
"""
from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

ROLES: dict[str, str] = {
    "cliente_externo": "Cliente que consulta por el portal/bot (solo documentos públicos)",
    "comercial": "Vendedor de la cuenta: recibe el reclamo y negocia compensaciones",
    "analista_calidad": "Analista de Calidad: analiza reclamos y emite certificados",
    "subgerente_calidad": "Subgerente de Calidad: aprueba, ve costos y datos de clientes",
}


class Usuario(BaseModel):
    id: str = Field(..., min_length=2, max_length=60)
    rol: str

    @field_validator("rol")
    @classmethod
    def rol_valido(cls, v: str) -> str:
        if v not in ROLES:
            raise ValueError(f"rol desconocido '{v}'. Roles válidos: {list(ROLES)}")
        return v


def clave_rol(rol: str) -> str:
    return f"rol_{rol}"


def metadatos_de_roles(roles: list[str]) -> dict[str, bool | str]:
    desconocidos = set(roles) - set(ROLES)
    if desconocidos:
        raise ValueError(f"roles desconocidos en el documento: {sorted(desconocidos)}")
    meta: dict[str, bool | str] = {clave_rol(r): (r in roles) for r in ROLES}
    meta["roles"] = ",".join(roles)
    return meta


def filtro_rol(usuario: Usuario) -> dict:
    """Cláusula where de ChromaDB para el rol del usuario."""
    return {clave_rol(usuario.rol): True}
