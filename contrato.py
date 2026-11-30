"""Contrato de datos del motor, derivado de la ficha PE1.

Caso: asistente para reclamos de calidad y pedidos de certificados (LISA).
Qué resuelve el motor en PE2: la RECEPCIÓN (pasos 1-3 del mapa de proceso).
Clasifica el mensaje del cliente, separa certificados de reclamos (hallazgo 4),
extrae lote/producto/defecto sin inventar (riesgo 1) y detecta la evidencia que
falta para pedirla en el primer contacto (cuello de botella, paso 3 / hallazgo 3).

Entrada -> lo que llega del cliente.
Salida  -> lo que el modelo debe devolver; se valida antes de usarse.
"""
from __future__ import annotations

import re
from datetime import date
from enum import Enum
from typing import Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)

# Formato de lote (datos ficticios, PE1): LT-<año>-<4 a 6 dígitos>. Ej.: LT-2026-01543
PATRON_LOTE = r"^LT-20\d{2}-\d{4,6}$"


# ---------- Valores permitidos (Enum) ----------
class Canal(str, Enum):
    email = "email"
    whatsapp = "whatsapp"
    telefono = "telefono"


class TipoConsulta(str, Enum):
    reclamo_producto = "reclamo_producto"
    pedido_certificado = "pedido_certificado"
    consulta_tecnica = "consulta_tecnica"
    otra = "otra"  # fuera de tema


class CategoriaDefecto(str, Enum):
    espesor = "espesor"
    planitud = "planitud"
    terminacion = "terminacion"
    dimensiones = "dimensiones"
    otro = "otro"
    no_aplica = "no_aplica"  # cuando no es reclamo_producto


class Evidencia(str, Enum):
    fotos_con_escala = "fotos_con_escala"
    numero_lote = "numero_lote"
    mediciones = "mediciones"
    cantidad_afectada = "cantidad_afectada"


class Prioridad(str, Enum):
    alta = "alta"
    media = "media"
    baja = "baja"


# ---------- Contrato ----------
class Entrada(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    cliente: str = Field(..., min_length=2, max_length=120)
    canal: Canal
    fecha_recepcion: date  # obligatoria: hoy hay reclamos por WhatsApp sin fecha (hallazgo 5)
    mensaje: str = Field(..., min_length=15, max_length=4000)

    @field_validator("fecha_recepcion")
    @classmethod
    def no_futura(cls, v: date) -> date:
        if v > date.today():
            raise ValueError("la fecha de recepción no puede ser futura")
        return v


class Salida(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    tipo: TipoConsulta
    categoria_defecto: CategoriaDefecto
    lote: Optional[str] = Field(None, pattern=PATRON_LOTE)
    producto: Optional[str] = Field(None, max_length=80)
    evidencia_faltante: list[Evidencia] = Field(default_factory=list, max_length=4)
    prioridad: Prioridad
    resumen: str = Field(..., min_length=20, max_length=300)
    respuesta_sugerida: str = Field(..., min_length=40, max_length=1200)
    confianza: float = Field(..., ge=0.0, le=1.0)

    @field_validator("lote", "producto", mode="before")
    @classmethod
    def vacio_a_none(cls, v):
        if isinstance(v, str) and v.strip().lower() in {"", "null", "none", "n/a", "-"}:
            return None
        return v

    @field_validator("lote")
    @classmethod
    def lote_no_inventado(cls, v: Optional[str], info: ValidationInfo) -> Optional[str]:
        """Riesgo 1 de la PE1: el asistente no puede inventar valores.
        Si el motor pasa el mensaje original como contexto, el lote devuelto
        tiene que figurar textualmente en él."""
        mensaje = (info.context or {}).get("mensaje")
        if v is not None and mensaje is not None:
            if v.upper() not in re.sub(r"\s+", "", mensaje.upper()):
                raise ValueError(f"lote '{v}' no aparece en el mensaje del cliente (valor inventado)")
        return v

    @model_validator(mode="after")
    def coherencia(self) -> "Salida":
        es_reclamo = self.tipo == TipoConsulta.reclamo_producto
        if es_reclamo and self.categoria_defecto == CategoriaDefecto.no_aplica:
            raise ValueError("categoria_defecto: un reclamo_producto necesita una categoría de defecto")
        if not es_reclamo and self.categoria_defecto != CategoriaDefecto.no_aplica:
            raise ValueError("categoria_defecto: debe ser 'no_aplica' si tipo no es reclamo_producto")
        if self.lote is None and self.tipo in (TipoConsulta.reclamo_producto, TipoConsulta.pedido_certificado):
            if Evidencia.numero_lote not in self.evidencia_faltante:
                raise ValueError("evidencia_faltante: sin lote, debe incluir 'numero_lote'")
        return self


class ErrorEstructurado(BaseModel):
    """Lo que devuelve el motor cuando no puede entregar una Salida válida."""

    ok: bool = False
    tipo_error: str  # validacion | json_invalido | limite_uso | conexion | autenticacion | api | entrada_invalida
    mensaje: str
    campos_fallidos: list[str] = []
    intentos: int
    reintentable: bool
    accion: str = "derivar_a_analista"  # nunca se responde al cliente con una salida no validada


class Metricas(BaseModel):
    proveedor: str
    modelo: str
    tokens_entrada: int = 0
    tokens_salida: int = 0
    costo_usd: float = 0.0
    latencia_ms: float = 0.0
    intentos: int = 0


class Resultado(BaseModel):
    ok: bool
    salida: Optional[Salida] = None
    error: Optional[ErrorEstructurado] = None
    metricas: Metricas
