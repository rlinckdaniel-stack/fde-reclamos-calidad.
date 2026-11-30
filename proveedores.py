"""Abstracción del proveedor de LLM.

El motor solo conoce la interfaz `Proveedor.completar()`. Cambiar de Anthropic a
OpenAI es cambiar LLM_PROVIDER / LLM_MODEL en el .env, sin tocar el motor.
Los SDK se importan dentro de cada clase para no exigir ambos instalados.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol


@dataclass
class RespuestaLLM:
    texto: str
    tokens_entrada: int
    tokens_salida: int
    stop_reason: str | None = None


class ErrorProveedor(Exception):
    """Error de la API traducido a un formato común."""

    def __init__(self, tipo: str, mensaje: str, reintentable: bool):
        super().__init__(mensaje)
        self.tipo = tipo  # limite_uso | conexion | autenticacion | api
        self.mensaje = mensaje
        self.reintentable = reintentable


class Proveedor(Protocol):
    nombre: str
    modelo: str

    def completar(self, sistema: str, mensajes: list[dict]) -> RespuestaLLM: ...


class AnthropicProveedor:
    nombre = "anthropic"

    def __init__(self, modelo: str, max_tokens: int, temperatura: float, timeout_s: float):
        import anthropic

        self._sdk = anthropic
        clave = os.getenv("ANTHROPIC_API_KEY")
        if not clave:
            raise ErrorProveedor("autenticacion", "Falta ANTHROPIC_API_KEY en el entorno (.env)", False)
        # max_retries=0: los reintentos los controla el motor, para poder contarlos y medirlos.
        self._cliente = anthropic.Anthropic(api_key=clave, max_retries=0, timeout=timeout_s)
        self.modelo = modelo
        self.max_tokens = max_tokens
        self.temperatura = temperatura

    def completar(self, sistema: str, mensajes: list[dict]) -> RespuestaLLM:
        a = self._sdk
        try:
            r = self._cliente.messages.create(
                model=self.modelo,
                max_tokens=self.max_tokens,
                temperature=self.temperatura,
                system=sistema,
                messages=mensajes,
            )
        except a.RateLimitError as e:
            raise ErrorProveedor("limite_uso", f"Límite de uso de la API (429): {e}", True) from e
        except a.APIConnectionError as e:  # incluye APITimeoutError
            raise ErrorProveedor("conexion", f"Sin conexión o timeout con la API: {e}", True) from e
        except a.AuthenticationError as e:
            raise ErrorProveedor("autenticacion", f"API key inválida (401): {e}", False) from e
        except a.APIStatusError as e:
            reintentable = e.status_code >= 500 or e.status_code == 529
            raise ErrorProveedor("api", f"Error de la API ({e.status_code}): {e}", reintentable) from e
        texto = "".join(b.text for b in r.content if getattr(b, "type", "") == "text")
        return RespuestaLLM(texto, r.usage.input_tokens, r.usage.output_tokens, r.stop_reason)


class OpenAIProveedor:
    nombre = "openai"

    def __init__(self, modelo: str, max_tokens: int, temperatura: float, timeout_s: float):
        import openai

        self._sdk = openai
        clave = os.getenv("OPENAI_API_KEY")
        if not clave:
            raise ErrorProveedor("autenticacion", "Falta OPENAI_API_KEY en el entorno (.env)", False)
        self._cliente = openai.OpenAI(api_key=clave, max_retries=0, timeout=timeout_s)
        self.modelo = modelo
        self.max_tokens = max_tokens
        self.temperatura = temperatura

    def completar(self, sistema: str, mensajes: list[dict]) -> RespuestaLLM:
        o = self._sdk
        try:
            r = self._cliente.chat.completions.create(
                model=self.modelo,
                max_tokens=self.max_tokens,
                temperature=self.temperatura,
                response_format={"type": "json_object"},
                messages=[{"role": "system", "content": sistema}, *mensajes],
            )
        except o.RateLimitError as e:
            raise ErrorProveedor("limite_uso", f"Límite de uso de la API (429): {e}", True) from e
        except o.APIConnectionError as e:
            raise ErrorProveedor("conexion", f"Sin conexión o timeout con la API: {e}", True) from e
        except o.AuthenticationError as e:
            raise ErrorProveedor("autenticacion", f"API key inválida (401): {e}", False) from e
        except o.APIStatusError as e:
            raise ErrorProveedor("api", f"Error de la API ({e.status_code}): {e}", e.status_code >= 500) from e
        return RespuestaLLM(
            r.choices[0].message.content or "",
            r.usage.prompt_tokens,
            r.usage.completion_tokens,
            r.choices[0].finish_reason,
        )


class AnthropicHTTPProveedor:
    """Misma llamada que AnthropicProveedor pero por HTTP directo (solo biblioteca estándar).
    Se usa automáticamente si el SDK `anthropic` no está instalado."""

    nombre = "anthropic"
    URL = "https://api.anthropic.com/v1/messages"

    def __init__(self, modelo: str, max_tokens: int, temperatura: float, timeout_s: float):
        self.clave = os.getenv("ANTHROPIC_API_KEY")
        if not self.clave:
            raise ErrorProveedor("autenticacion", "Falta ANTHROPIC_API_KEY en el entorno (.env)", False)
        self.modelo, self.max_tokens, self.temperatura, self.timeout_s = modelo, max_tokens, temperatura, timeout_s

    def completar(self, sistema: str, mensajes: list[dict]) -> RespuestaLLM:
        import json
        import urllib.error
        import urllib.request

        cuerpo = json.dumps({"model": self.modelo, "max_tokens": self.max_tokens, "temperature": self.temperatura,
                             "system": sistema, "messages": mensajes}).encode()
        req = urllib.request.Request(self.URL, data=cuerpo, method="POST", headers={
            "x-api-key": self.clave, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                r = json.loads(resp.read())
        except urllib.error.HTTPError as e:
            detalle = e.read().decode(errors="replace")[:300]
            if e.code == 429:
                raise ErrorProveedor("limite_uso", f"Límite de uso de la API (429): {detalle}", True) from e
            if e.code == 401:
                raise ErrorProveedor("autenticacion", f"API key inválida (401): {detalle}", False) from e
            raise ErrorProveedor("api", f"Error de la API ({e.code}): {detalle}", e.code >= 500) from e
        except (urllib.error.URLError, TimeoutError) as e:
            raise ErrorProveedor("conexion", f"Sin conexión o timeout con la API: {e}", True) from e
        texto = "".join(b.get("text", "") for b in r.get("content", []) if b.get("type") == "text")
        u = r.get("usage", {})
        return RespuestaLLM(texto, u.get("input_tokens", 0), u.get("output_tokens", 0), r.get("stop_reason"))


def crear_proveedor(nombre: str, modelo: str, max_tokens: int, temperatura: float, timeout_s: float) -> Proveedor:
    if nombre == "anthropic":
        try:
            import anthropic  # noqa: F401
        except ImportError:
            return AnthropicHTTPProveedor(modelo, max_tokens, temperatura, timeout_s)
    clases = {"anthropic": AnthropicProveedor, "openai": OpenAIProveedor}
    if nombre not in clases:
        raise ValueError(f"LLM_PROVIDER desconocido: '{nombre}'. Opciones: {list(clases)}")
    return clases[nombre](modelo, max_tokens, temperatura, timeout_s)
