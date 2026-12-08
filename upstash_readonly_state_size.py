#!/usr/bin/env python3
"""Read the byte size of one Upstash key without exposing or persisting its value.

Exactly one HTTPS GET is issued. Redirects and retries are disabled. No Redis
write commands, POST requests, artifacts, or response-body logging are used.
"""
from __future__ import annotations

import os
import sys
from urllib.parse import quote, urlparse

import requests


STATE_KEY = "tradingbot:signals:v1"
REQUEST_GUARD_BYTES = 8_000_000
REQUEST_TIMEOUT_SECONDS = 10


class StateSizeReadError(RuntimeError):
    """Safe error that never includes the key value or credentials."""


def measure_state_bytes(url: str, token: str, get=requests.get) -> tuple[bool, int]:
    if not isinstance(url, str) or not isinstance(token, str) or not token.strip():
        raise StateSizeReadError("Faltan las credenciales de Upstash.")
    parsed = urlparse(url.strip())
    if parsed.scheme != "https" or not parsed.netloc or parsed.query or parsed.fragment:
        raise StateSizeReadError("La URL de Upstash debe ser HTTPS y no incluir query ni fragmento.")

    endpoint = f"{url.strip().rstrip('/')}/get/{quote(STATE_KEY, safe=':')}"
    try:
        # One request only: no redirects and no retry loop.
        response = get(
            endpoint,
            headers={"Authorization": f"Bearer {token}"},
            timeout=REQUEST_TIMEOUT_SECONDS,
            allow_redirects=False,
        )
        response.raise_for_status()
        payload = response.json()
    except Exception as exc:
        raise StateSizeReadError(
            "Falló la única lectura GET de Upstash; no se muestra la respuesta."
        ) from exc

    if not isinstance(payload, dict) or "error" in payload or "result" not in payload:
        raise StateSizeReadError("Respuesta de Upstash no válida.")
    value = payload["result"]
    if value is None:
        return False, 0
    if not isinstance(value, str):
        raise StateSizeReadError("El estado almacenado no tiene el formato esperado.")
    return True, len(value.encode("utf-8"))


def main() -> int:
    url = os.getenv("UPSTASH_REDIS_REST_URL", "")
    token = os.getenv("UPSTASH_REDIS_REST_TOKEN", "")
    try:
        present, size_bytes = measure_state_bytes(url, token)
    except StateSizeReadError as exc:
        print(f"RESULTADO: FAIL — {exc}")
        return 1

    utilization = (size_bytes / REQUEST_GUARD_BYTES) * 100
    print("RESULTADO: PASS")
    print(f"CLAVE: {STATE_KEY}")
    print(f"VALOR_PRESENTE: {'sí' if present else 'no (clave inexistente)'}")
    print(f"TAMAÑO_ESTADO_UTF8_BYTES: {size_bytes}")
    print(f"LIMITE_GUARDIA_REFERENCIA_BYTES: {REQUEST_GUARD_BYTES}")
    print(f"USO_DE_GUARDIA_REFERENCIA_PORCENTAJE: {utilization:.4f}%")
    print("PETICIONES_REDIS: 1 GET")
    print("ESCRITURAS: 0 | CONTENIDO MOSTRADO/GUARDADO: no")
    return 0


if __name__ == "__main__":
    sys.exit(main())
