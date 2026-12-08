from __future__ import annotations

import threading

from sqlalchemy import select

from tte_core.admin_auth import csrf_token
from tte_core.audit import append_event, is_chain_locked, verify_chain
from tte_core.config import get_settings


import pytest


@pytest.fixture(autouse=True, scope="module")
def _init_database():
    from tte_core.db import init_db

    init_db()
    yield


def _db():
    from tte_core.db import get_session_factory

    return get_session_factory()()


def _count_events(db) -> int:
    from tte_core.models import AuditEvent

    return len(db.execute(select(AuditEvent.id)).scalars().all())


def test_append_event_bersamaan_tetap_linear():
    """Aksi yang tercatat bersamaan tidak boleh membentuk rantai bercabang."""
    errors: list[BaseException] = []
    start = threading.Barrier(8)

    def worker(index: int) -> None:
        db = _db()
        try:
            start.wait(timeout=10)
            append_event(db, "concurrency.probe", {"index": index})
            db.commit()
        except BaseException as exc:  # pragma: no cover - hanya saat gagal
            errors.append(exc)
            db.rollback()
        finally:
            db.close()

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert not errors, errors
    db = _db()
    try:
        ok, verified = verify_chain(db)
        assert ok is True
        assert verified == _count_events(db)
    finally:
        db.close()
    assert is_chain_locked() is False


def test_kunci_audit_dilepas_setelah_commit_dan_rollback():
    db = _db()
    try:
        append_event(db, "lock.probe", {"ok": True})
        db.commit()
        assert is_chain_locked() is False

        append_event(db, "lock.probe", {"ok": False})
        db.rollback()
        assert is_chain_locked() is False
    finally:
        db.close()
    assert is_chain_locked() is False


def test_perbaiki_rantai_dari_halaman_audit():
    from fastapi.testclient import TestClient

    from tte_core.app import app
    from tte_core.models import AuditEvent

    db = _db()
    try:
        event = (
            db.execute(select(AuditEvent).order_by(AuditEvent.id.desc()))
            .scalars()
            .first()
        )
        assert event is not None
        event.event_hash = "rusak-sengaja"
        db.commit()
        assert verify_chain(db)[0] is False
    finally:
        db.close()

    settings = get_settings()
    with TestClient(app) as client:
        login = client.post(
            "/admin/login",
            data={
                "username": settings.admin_username,
                "password": settings.admin_token,
                "csrf": csrf_token(settings),
            },
            follow_redirects=False,
        )
        assert login.status_code == 303, login.text
        response = client.post(
            "/admin/audit/rechain",
            data={"csrf": csrf_token(settings)},
            follow_redirects=False,
        )
        assert response.status_code == 303, response.text
        assert "valid" in response.headers["location"]

    db = _db()
    try:
        assert verify_chain(db)[0] is True
        types = db.execute(select(AuditEvent.event_type)).scalars().all()
        assert "audit.rechained" in types
    finally:
        db.close()
