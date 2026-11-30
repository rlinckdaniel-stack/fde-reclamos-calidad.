"""Configuración del motor: modelo, precios y metas del KPI técnico.

Todo lo que cambia entre entornos se lee de variables de entorno (.env).
Los precios son los publicados por cada proveedor (USD por millón de tokens);
verificarlos antes de cada entrega porque cambian:
  - Anthropic: https://www.anthropic.com/pricing#api
  - OpenAI:    https://openai.com/api/pricing/
"""
from __future__ import annotations

import os
from dataclasses import dataclass

try:  # python-dotenv es opcional para los tests
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass


# USD por 1.000.000 de tokens (entrada, salida)
PRECIOS_USD_POR_MTOK: dict[str, tuple[float, float]] = {
    "claude-haiku-4-5": (1.00, 5.00),
    "claude-sonnet-4-5": (3.00, 15.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4.1-mini": (0.40, 1.60),
}


@dataclass(frozen=True)
class Config:
    proveedor: str = os.getenv("LLM_PROVIDER", "anthropic").lower()
    modelo: str = os.getenv("LLM_MODEL", "claude-haiku-4-5")
    max_tokens: int = int(os.getenv("LLM_MAX_TOKENS", "700"))
    temperatura: float = float(os.getenv("LLM_TEMPERATURE", "0"))
    timeout_s: float = float(os.getenv("LLM_TIMEOUT_S", "30"))


# Metas tomadas de la ficha PE1 (FDE_PE1_Linck_Daniel):
#  - KPI técnico: exactitud >= 95 % y 0 valores inventados.
#  - HU1, criterio 3: la respuesta llega en menos de 10 segundos.
#  - Costo: la PE1 no fija meta -> se reporta sin comparar (META_COSTO_USD vacío).
META_EXACTITUD = float(os.getenv("META_EXACTITUD", "0.95"))
META_INVENTADOS = 0
META_LATENCIA_MS = float(os.getenv("META_LATENCIA_MS", "10000"))
_costo = os.getenv("META_COSTO_USD", "").strip()
META_COSTO_USD: float | None = float(_costo) if _costo else None


def calcular_costo_usd(modelo: str, tokens_entrada: int, tokens_salida: int) -> float:
    """Costo de una llamada con los precios publicados del modelo."""
    if modelo not in PRECIOS_USD_POR_MTOK:
        raise KeyError(
            f"No hay precio cargado para '{modelo}'. Agregalo en PRECIOS_USD_POR_MTOK."
        )
    p_in, p_out = PRECIOS_USD_POR_MTOK[modelo]
    return tokens_entrada * p_in / 1_000_000 + tokens_salida * p_out / 1_000_000
