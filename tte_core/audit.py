from __future__ import annotations

import hashlib
import json
import threading
from contextvars import ContextVar, Token
from uuid import uuid4

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from .models import AuditEvent

# Rantai hash hanya linear bila pembacaan "event terakhir" dan penambahan
# event baru terjadi dalam satu transaksi eksklusif. Tanpa kunci ini dua
# request bersamaan memakai prev_hash yang sama dan rantai jadi bercabang.
_WRITE_LOCK = threading.RLock()
_LOCK_FLAG = "audit_write_lock"

# Username pelaku aktif; diisi middleware agar setiap event otomatis mencatat
# "siapa" tanpa perlu mengoper parameter ke seluruh pemanggil append_event.
_ACTOR: ContextVar[str | None] = ContextVar("tte_audit_actor", default=None)


def set_actor(username: str | None) -> Token:
    return _ACTOR.set(username)


def reset_actor(token: Token) -> None:
    _ACTOR.reset(token)


def current_actor() -> str | None:
    return _ACTOR.get()


def _release_write_lock(session: Session, transaction) -> None:
    """Lepas kunci setelah transaksi terluar selesai (commit/rollback/close)."""
    if transaction.parent is not None:
        return
    if session.info.pop(_LOCK_FLAG, False):
        _WRITE_LOCK.release()


def hold_write_lock(db: Session) -> None:
    """Ambil kunci rantai audit sampai transaksi ``db`` selesai.

    Kunci selalu didapat sebelum penulisan pertama pada transaksi, baik lewat
    ``append_event``, ``rebuild_chain``, maupun listener ``before_flush``,
    sehingga urutan kunci Python -> kunci tulis SQLite konsisten dan bebas
    deadlock.
    """
    if db.info.get(_LOCK_FLAG):
        return
    _WRITE_LOCK.acquire()
    db.info[_LOCK_FLAG] = True


def is_chain_locked() -> bool:
    """True bila masih ada thread lain yang memegang kunci rantai audit."""
    if _WRITE_LOCK.acquire(blocking=False):
        _WRITE_LOCK.release()
        return False
    return True


def _hold_on_flush(session, flush_context, instances) -> None:  # noqa: ARG001
    hold_write_lock(session)


event.listen(Session, "before_flush", _hold_on_flush)
event.listen(Session, "after_transaction_end", _release_write_lock)


def canonical_json(payload: dict) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def append_event(db: Session, event_type: str, payload: dict) -> AuditEvent:
    hold_write_lock(db)
    actor = _ACTOR.get()
    if actor and "by" not in payload:
        payload = {**payload, "by": actor}
    last = db.execute(
        select(AuditEvent).order_by(AuditEvent.id.desc()).limit(1)
    ).scalar_one_or_none()
    prev_hash = last.event_hash if last else ""
    body = canonical_json(payload)
    event_hash = hashlib.sha256((prev_hash + body).encode("utf-8")).hexdigest()
    event = AuditEvent(
        prev_hash=prev_hash or None,
        event_hash=event_hash,
        event_type=event_type,
        payload=payload,
    )
    db.add(event)
    return event


def rebuild_chain(db: Session) -> int:
    """Hitung ulang hash-chain setelah sejumlah event dihapus.

    Seluruh hash dikosongkan lebih dulu agar unique index ``event_hash``
    tidak bentrok saat hash baru dihitung berurutan.
    """
    hold_write_lock(db)
    events = (
        db.execute(select(AuditEvent).order_by(AuditEvent.id.asc()))
        .scalars()
        .all()
    )
    for event in events:
        event.prev_hash = None
        event.event_hash = f"rehash-{event.id}-{uuid4().hex}"
    db.flush()

    prev = ""
    for event in events:
        body = canonical_json(event.payload)
        event.prev_hash = prev or None
        event.event_hash = hashlib.sha256(
            (prev + body).encode("utf-8")
        ).hexdigest()
        prev = event.event_hash
    db.flush()
    return len(events)


def find_break(db: Session) -> AuditEvent | None:
    """Kembalikan event pertama yang memutus rantai (None bila rantai utuh)."""
    prev = ""
    for event in db.execute(
        select(AuditEvent).order_by(AuditEvent.id.asc())
    ).scalars():
        expected = hashlib.sha256(
            (prev + canonical_json(event.payload)).encode("utf-8")
        ).hexdigest()
        if expected != event.event_hash or (event.prev_hash or "") != prev:
            return event
        prev = event.event_hash
    return None


def verify_chain(db: Session) -> tuple[bool, int]:
    """Return (ok, jumlah event) dengan memeriksa seluruh rantai hash."""
    events = db.execute(select(AuditEvent).order_by(AuditEvent.id.asc())).scalars()
    prev = ""
    count = 0
    for event in events:
        body = canonical_json(event.payload)
        expected = hashlib.sha256((prev + body).encode("utf-8")).hexdigest()
        if expected != event.event_hash:
            return False, count
        if (event.prev_hash or "") != prev:
            return False, count
        prev = event.event_hash
        count += 1
    return True, count
