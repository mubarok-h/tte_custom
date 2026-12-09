from __future__ import annotations

import pytest
from sqlalchemy import select

from tte_core.admin_auth import csrf_token
from tte_core.config import get_settings

pytestmark = pytest.mark.usefixtures("admin_client")


@pytest.fixture(autouse=True, scope="module")
def _init_database():
    from tte_core.db import init_db

    init_db()
    yield


@pytest.fixture()
def admin_client():
    from fastapi.testclient import TestClient

    from tte_core.app import app

    with TestClient(app) as client:
        yield client


def _csrf() -> str:
    return csrf_token(get_settings())


def _events(event_type: str) -> list[dict]:
    from tte_core.db import get_session_factory
    from tte_core.models import AuditEvent

    db = get_session_factory()()
    try:
        rows = (
            db.execute(
                select(AuditEvent)
                .where(AuditEvent.event_type == event_type)
                .order_by(AuditEvent.id.asc())
            )
            .scalars()
            .all()
        )
        return [dict(row.payload or {}) for row in rows]
    finally:
        db.close()


def _login(client, password: str | None = None, username: str | None = None):
    settings = get_settings()
    return client.post(
        "/admin/login",
        data={
            "username": settings.admin_username if username is None else username,
            "password": settings.admin_token if password is None else password,
            "csrf": _csrf(),
        },
        follow_redirects=False,
        headers={"user-agent": "pytest-agent/1.0"},
    )


def test_login_sukses_mencatat_ip_dan_user_agent(admin_client):
    assert _login(admin_client).status_code == 303
    payload = _events("user.login")[-1]
    assert payload["username"] == get_settings().admin_username
    assert payload["user_agent"].startswith("pytest-agent")
    assert payload["ip"]


def test_login_gagal_tercatat(admin_client):
    assert _login(admin_client, password="salah-sekali").status_code == 401
    payload = _events("auth.login_failed")[-1]
    assert payload["username"] == get_settings().admin_username
    assert payload["reason"] == "bad_password"
    assert payload["ip"]


def test_login_username_tidak_dikenal_tercatat(admin_client):
    _login(admin_client, username="tidak-ada-akun-ini", password="apa-saja-123")
    payload = _events("auth.login_failed")[-1]
    assert payload["username"] == "tidak-ada-akun-ini"
    assert payload["reason"] == "unknown_user"


def test_logout_tercatat(admin_client):
    assert _login(admin_client).status_code == 303
    response = admin_client.post(
        "/admin/logout", data={"csrf": _csrf()}, follow_redirects=False
    )
    assert response.status_code == 303
    payload = _events("auth.logout")[-1]
    assert payload["username"] == get_settings().admin_username
    assert payload["by"] == get_settings().admin_username
    assert payload["ip"]


def test_akses_ditolak_tercatat(admin_client):
    """Operator tanpa izin fitur tertentu tetap meninggalkan jejak audit."""
    from tte_core.db import get_session_factory
    from tte_core.models import User
    from tte_core.security import hash_password

    db = get_session_factory()()
    username = "operator-audit"
    try:
        user = db.execute(
            select(User).where(User.username == username).limit(1)
        ).scalar_one_or_none()
        if user is None:
            user = User(
                name="Operator Audit",
                username=username,
                email=None,
                role="operator",
                password_hash=hash_password("rahasia-operator"),
            )
            db.add(user)
            db.commit()
        else:
            user.password_hash = hash_password("rahasia-operator")
            db.commit()
    finally:
        db.close()

    from fastapi.testclient import TestClient

    from tte_core.app import app

    with TestClient(app) as operator:
        response = operator.post(
            "/admin/login",
            data={
                "username": username,
                "password": "rahasia-operator",
                "csrf": _csrf(),
            },
            follow_redirects=False,
            headers={"user-agent": "pytest-operator/1.0"},
        )
        assert response.status_code == 303, response.text
        denied = operator.get("/admin/permissions", follow_redirects=False)
        assert denied.status_code == 403
        blocked = operator.get("/admin/settings", follow_redirects=False)
        assert blocked.status_code == 303

    payload = _events("auth.access_denied")[-2]
    assert payload["username"] == username
    assert payload["feature"] == "superuser"
    assert payload["path"] == "/admin/permissions"
    assert payload["ip"]

    payload = _events("auth.access_denied")[-1]
    assert payload["username"] == username
    assert payload["feature"] == "settings"
    assert payload["path"] == "/admin/settings"


def test_rantai_audit_tetap_valid_setelah_login_tercatat(admin_client):
    from tte_core.audit import verify_chain

    db = get_settings  # noqa: F841 - memastikan settings termuat sebelum verifikasi
    from tte_core.db import get_session_factory

    session = get_session_factory()()
    try:
        valid, count = verify_chain(session)
    finally:
        session.close()
    assert valid is True, count
