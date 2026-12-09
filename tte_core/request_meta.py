from __future__ import annotations

"""Metadata request yang dipakai untuk jejak audit."""

from fastapi import Request

_MAX_UA = 160


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def user_agent(request: Request) -> str:
    return (request.headers.get("user-agent") or "")[:_MAX_UA]
