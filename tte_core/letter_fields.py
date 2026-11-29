from __future__ import annotations

"""Kolom isian tambahan per format surat dan validasinya."""

import re
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from .letter_docs import ALIASES, KEYWORDS, RAW_KEYWORDS
from .models import LetterField

FIELD_TYPES: dict[str, str] = {
    "text": "Teks singkat",
    "textarea": "Teks panjang",
    "date": "Tanggal",
    "number": "Angka",
    "email": "Email",
    "select": "Pilihan (dropdown)",
}

MAX_FIELDS = 20

RESERVED_KEYS = (
    set(KEYWORDS)
    | set(RAW_KEYWORDS)
    | set(ALIASES)
    | set(ALIASES.values())
    | {"hal", "judul_surat", "blok_ttd"}
)

_KEY_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,40}$")


def slugify(text: str) -> str:
    value = (text or "").strip().lower()
    value = re.sub(r"[^a-z0-9]+", "_", value).strip("_")
    value = re.sub(r"_+", "_", value)
    if not value:
        return ""
    if not value[0].isalpha():
        value = f"f_{value}"
    return value[:44]


def validate_key(key: str, *, ignore_reserved: bool = False) -> str | None:
    """Kembalikan pesan error bila key tidak valid."""
    key = (key or "").strip().lower()
    if not key:
        return "Key kolom wajib diisi."
    if not _KEY_PATTERN.match(key):
        return (
            "Key harus diawali huruf dan hanya berisi huruf kecil, angka, "
            "atau garis bawah."
        )
    if not ignore_reserved and key in RESERVED_KEYS:
        return f"Key '{key}' sudah dipakai keyword bawaan."
    return None


def parse_options(raw: str) -> list[str]:
    seen: list[str] = []
    for line in (raw or "").splitlines():
        item = line.strip()
        if item and item not in seen:
            seen.append(item)
    return seen


def fields_for(db: Session, template_id: str | None) -> list[LetterField]:
    if not template_id:
        return []
    return list(
        db.execute(
            select(LetterField)
            .where(LetterField.template_id == template_id)
            .order_by(LetterField.sort_order.asc(), LetterField.created_at.asc())
        ).scalars()
    )


def sample_value(field: LetterField) -> str:
    if field.field_type == "date":
        return "19 November 2026"
    if field.field_type == "number":
        return "12"
    if field.field_type == "email":
        return "contoh@email.com"
    if field.field_type == "select":
        return (field.options or ["Pilihan"])[0]
    return f"Contoh {field.label}"


def validate_values(
    fields: list[LetterField], raw: dict[str, str]
) -> tuple[dict[str, str], list[str]]:
    """Validasi nilai kiriman; kembalikan (nilai bersih, daftar error)."""
    values: dict[str, str] = {}
    errors: list[str] = []
    for field in fields:
        value = (raw.get(field.key) or "").strip()
        if not value:
            if field.required:
                errors.append(f"{field.label} wajib diisi.")
            continue
        if field.field_type == "date":
            try:
                parsed = date.fromisoformat(value)
            except ValueError:
                errors.append(f"{field.label} harus berupa tanggal yang valid.")
                continue
            values[field.key] = parsed.isoformat()
        elif field.field_type == "number":
            try:
                float(value.replace(",", ""))
            except ValueError:
                errors.append(f"{field.label} harus berupa angka.")
                continue
            values[field.key] = value
        elif field.field_type == "email":
            if "@" not in value or value.startswith("@") or value.endswith("@"):
                errors.append(f"{field.label} harus berupa alamat email.")
                continue
            values[field.key] = value
        elif field.field_type == "select":
            options = field.options or []
            if value not in options:
                errors.append(f"{field.label} tidak sesuai pilihan yang tersedia.")
                continue
            values[field.key] = value
        else:
            values[field.key] = value
    return values, errors
