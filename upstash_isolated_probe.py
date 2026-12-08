#!/usr/bin/env python3
"""One-shot, isolated Upstash REST connectivity/write probe.

The probe never reads or modifies the Trading Bot's production state keys.
It creates one random diagnostic key with a 120-second TTL, reads it back,
and deletes it immediately. If cleanup fails, the TTL is the fallback.
CI credentials are read from environment variables and are never printed.
"""
from __future__ import annotations

import getpass
import os
import secrets
import sys
from urllib.parse import urlparse

import requests


PROBE_PREFIX = "tradingbot:diagnostics:isolated-probe:"
PROBE_TTL_SECONDS = 120
REQUEST_TIMEOUT_SECONDS = 10


class UpstashProbeError(RuntimeError):
    """A safe, user-facing probe failure without credential contents."""


def _validate_connection(url: str, token: str) -> str:
    if not isinstance(url, str) or not isinstance(token, str) or not token.strip():
        raise UpstashProbeError("Falta una URL HTTPS o un token válido.")
    parsed = urlparse(url.strip())
    if parsed.scheme != "https" or not parsed.netloc or parsed.query or parsed.fragment:
        raise UpstashProbeError("La URL debe ser HTTPS, tener host y no incluir query ni fragmento.")
    return url.strip().rstrip("/")


def _command(url: str, token: str, command: list, post=requests.post):
    try:
        response = post(
            url,
            json=command,
            headers={"Authorization": f"Bearer {token}"},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        payload = response.json()
    except Exception as exc:
        raise UpstashProbeError(
            "Falló una petición REST a Upstash. No se muestran credenciales ni respuestas."
        ) from exc
    if not isinstance(payload, dict) or payload.get("error"):
        raise UpstashProbeError("Upstash devolvió una respuesta de error.")
    if "result" not in payload:
        raise UpstashProbeError("La respuesta REST de Upstash no contiene 'result'.")
    return payload["result"]


def run_probe(url: str, token: str, post=requests.post) -> dict:
    """PING, SET NX EX, GET, DEL on a unique diagnostic key only."""
    endpoint = _validate_connection(url, token)
    ping = _command(endpoint, token, ["PING"], post=post)
    if ping != "PONG":
        raise UpstashProbeError("La comprobación PING no devolvió PONG.")

    key = PROBE_PREFIX + secrets.token_hex(16)
    nonce = secrets.token_urlsafe(24)
    created = False
    try:
        result = _command(
            endpoint,
            token,
            ["SET", key, nonce, "NX", "EX", PROBE_TTL_SECONDS],
            post=post,
        )
        if result != "OK":
            raise UpstashProbeError("No se pudo crear la clave temporal de prueba.")
        created = True

        observed = _command(endpoint, token, ["GET", key], post=post)
        if observed != nonce:
            raise UpstashProbeError("La lectura de verificación no coincide con el valor escrito.")

        deleted = _command(endpoint, token, ["DEL", key], post=post)
        if deleted != 1:
            raise UpstashProbeError(
                "La clave de prueba no confirmó su eliminación; expirará automáticamente."
            )
        created = False
        return {
            "status": "PASS",
            "ping": "PONG",
            "write_readback": "verified",
            "cleanup": "deleted",
            "production_state_touched": False,
            "commands": 4,
        }
    except Exception:
        if created:
            try:
                _command(endpoint, token, ["DEL", key], post=post)
            except Exception as cleanup_exc:
                raise UpstashProbeError(
                    "La prueba falló y no se pudo confirmar la limpieza; "
                    "la clave temporal caduca en un máximo de 120 segundos."
                ) from cleanup_exc
        raise


def main() -> int:
    print("Prueba aislada Upstash — no toca tradingbot:signals:v1 ni libros PAPER.")
    env_url = os.getenv("UPSTASH_REDIS_REST_URL")
    env_token = os.getenv("UPSTASH_REDIS_REST_TOKEN")
    noninteractive = os.getenv("UPSTASH_PROBE_NONINTERACTIVE") == "1"
    if env_url or env_token or noninteractive:
        if not env_url or not env_token:
            print("RESULTADO: FAIL — faltan variables de conexión; no se ha enviado ninguna petición.")
            return 1
        url, token = env_url, env_token
    else:
        url = input("Upstash REST URL (HTTPS): ").strip()
        token = getpass.getpass("Upstash REST token (entrada oculta): ")
    try:
        result = run_probe(url, token)
    except UpstashProbeError as exc:
        print(f"RESULTADO: FAIL — {exc}")
        return 1
    print("RESULTADO: PASS")
    print("PING: PONG | SET/GET: verificado | DEL: confirmado")
    print("Claves de producción tocadas: ninguna")
    print(f"Comandos Redis ejecutados: {result['commands']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
