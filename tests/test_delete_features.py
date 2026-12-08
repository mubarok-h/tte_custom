from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from tte_core.admin_auth import csrf_token
from tte_core.config import get_settings


@pytest.fixture()
def admin_client():
    from fastapi.testclient import TestClient

    from tte_core.app import app

    with TestClient(app) as client:
        yield client


def _csrf() -> str:
    return csrf_token(get_settings())


def _login(client) -> None:
    settings = get_settings()
    response = client.post(
        "/admin/login",
        data={
            "username": settings.admin_username,
            "password": settings.admin_token,
            "csrf": _csrf(),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text


def _db():
    from tte_core.db import get_session_factory

    return get_session_factory()()


def _upload(client, sample_pdf, name: str) -> str:
    response = client.post(
        "/admin/documents",
        data={"csrf": _csrf()},
        files={"file": (name, sample_pdf, "application/pdf")},
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    return response.headers["location"].split("/admin/documents/")[1].split("?")[0]


def _make_letter_support(db) -> tuple[str, str, str, str]:
    """Buat dokumen + permohonan surat + log email + permintaan TTE."""
    from tte_core.models import (
        Document,
        EmailLog,
        LetterRequest,
        SignerProfile,
        SignRequest,
    )

    suffix = uuid.uuid4().hex[:10]
    doc = Document(
        short_id=f"UJI{suffix[:8]}",
        source_hash="0" * 64,
        original_path="/tmp/tidak-ada.pdf",
        filename=f"uji-{suffix}.pdf",
        size_bytes=1024,
        retention_until=datetime.now(timezone.utc) + timedelta(days=365),
    )
    db.add(doc)
    db.flush()

    letter = LetterRequest(
        request_no=f"REQ-UJI-{suffix}",
        applicant_name="Pemohon Hapus",
        nim=f"NIM-{suffix}",
        email="hapus@example.test",
        letter_type="Surat Keterangan",
        document_id=doc.id,
    )
    db.add(letter)
    db.flush()

    log = EmailLog(
        letter_id=letter.id,
        recipient="hapus@example.test",
        subject="Uji hapus",
    )
    db.add(log)

    signer = SignerProfile(
        name="Penanda Tangan Uji",
        jabatan="Rektor",
        nip=f"NIP-{suffix}",
    )
    db.add(signer)
    db.flush()

    sign_req = SignRequest(
        document_id=doc.id,
        signer_id=signer.id,
        reason="Uji hapus",
    )
    db.add(sign_req)
    db.commit()
    return doc.id, letter.id, log.id, sign_req.id


def test_halaman_admin_punya_kontrol_hapus(admin_client):
    _login(admin_client)
    from tte_core.audit import append_event

    db = _db()
    _make_letter_support(db)
    append_event(db, "uji.control", {"ok": True})
    db.commit()
    db.close()

    for path in [
        "/admin/audit",
        "/admin/documents",
        "/admin/requests",
        "/admin/letters",
        "/admin/email",
    ]:
        response = admin_client.get(path)
        assert response.status_code == 200, (path, response.text)
        assert "Hapus terpilih" in response.text, path


def test_hapus_banyak_dokumen(admin_client, sample_pdf):
    _login(admin_client)
    first = _upload(admin_client, sample_pdf, "hapus-a.pdf")
    second = _upload(admin_client, sample_pdf, "hapus-b.pdf")

    response = admin_client.post(
        "/admin/documents/delete",
        data={"csrf": _csrf(), "ids": [first, second]},
        follow_redirects=False,
    )
    assert response.status_code == 303

    from tte_core.models import Document

    db = _db()
    assert db.get(Document, first) is None
    assert db.get(Document, second) is None
    db.close()


def test_hapus_banyak_permintaan_surat_beserta_log_email(admin_client):
    _login(admin_client)
    db = _db()
    doc_id, letter_id, log_id, _sign_req_id = _make_letter_support(db)
    db.close()

    response = admin_client.post(
        "/admin/letters/delete",
        data={"csrf": _csrf(), "ids": [letter_id]},
        follow_redirects=False,
    )
    assert response.status_code == 303

    from tte_core.models import EmailLog, LetterRequest

    db = _db()
    assert db.get(LetterRequest, letter_id) is None
    log = db.get(EmailLog, log_id)
    assert log is not None
    assert log.letter_id is None
    db.close()

    detail = admin_client.get("/admin/letters")
    assert detail.status_code == 200


def test_hapus_satu_permintaan_ttd(admin_client):
    _login(admin_client)
    db = _db()
    _doc_id, _letter_id, _log_id, sign_req_id = _make_letter_support(db)
    db.close()

    response = admin_client.post(
        f"/admin/requests/{sign_req_id}/delete",
        data={"csrf": _csrf()},
        follow_redirects=False,
    )
    assert response.status_code == 303

    from tte_core.models import SignRequest

    db = _db()
    assert db.get(SignRequest, sign_req_id) is None
    db.close()


def test_hapus_permintaan_ttd_banyak(admin_client):
    _login(admin_client)
    db = _db()
    _, _, _, first = _make_letter_support(db)
    _, _, _, second = _make_letter_support(db)
    db.close()

    response = admin_client.post(
        "/admin/requests/delete",
        data={"csrf": _csrf(), "ids": [first, second]},
        follow_redirects=False,
    )
    assert response.status_code == 303

    from tte_core.models import SignRequest

    db = _db()
    assert db.get(SignRequest, first) is None
    assert db.get(SignRequest, second) is None
    db.close()


def test_hapus_log_email_satuan_dan_banyak(admin_client):
    _login(admin_client)
    from tte_core.models import EmailLog

    db = _db()
    single = EmailLog(recipient="satu@example.test", subject="Satu")
    bulk_a = EmailLog(recipient="dua@example.test", subject="Dua")
    bulk_b = EmailLog(recipient="tiga@example.test", subject="Tiga")
    db.add_all([single, bulk_a, bulk_b])
    db.commit()
    single_id, bulk_ids = single.id, [bulk_a.id, bulk_b.id]
    db.close()

    response = admin_client.post(
        f"/admin/email/logs/{single_id}/delete",
        data={"csrf": _csrf()},
        follow_redirects=False,
    )
    assert response.status_code == 303
    response = admin_client.post(
        "/admin/email/logs/delete",
        data={"csrf": _csrf(), "ids": bulk_ids},
        follow_redirects=False,
    )
    assert response.status_code == 303

    db = _db()
    for log_id in [single_id, *bulk_ids]:
        assert db.get(EmailLog, log_id) is None
    db.close()


def test_hapus_audit_menghitung_ulang_rantai(admin_client):
    _login(admin_client)
    from tte_core.audit import append_event, verify_chain

    db = _db()
    first = append_event(db, "uji.satu", {"x": 1})
    db.flush()
    middle = append_event(db, "uji.dua", {"x": 2})
    db.flush()
    last = append_event(db, "uji.tiga", {"x": 3})
    db.commit()
    middle_id = middle.id
    first_id = first.id
    last_id = last.id
    db.close()

    response = admin_client.post(
        f"/admin/audit/{middle_id}/delete",
        data={"csrf": _csrf()},
        follow_redirects=False,
    )
    assert response.status_code == 303

    from sqlalchemy import select

    from tte_core.models import AuditEvent

    db = _db()
    assert db.get(AuditEvent, middle_id) is None
    assert db.get(AuditEvent, first_id) is not None
    assert db.get(AuditEvent, last_id) is not None
    ok, count = verify_chain(db)
    assert ok is True, "rantai audit harus valid kembali setelah penghitungan ulang"
    purged = db.execute(
        select(AuditEvent).where(AuditEvent.event_type == "audit.purged")
    ).scalars().all()
    assert purged and purged[-1].payload["removed"][0]["id"] == middle_id
    db.close()

    page = admin_client.get("/admin/audit")
    assert page.status_code == 200
    assert "Rantai audit <strong>valid</strong>" in page.text


def test_hapus_audit_banyak(admin_client):
    _login(admin_client)
    from tte_core.audit import append_event, verify_chain

    db = _db()
    rows = []
    for index in range(3):
        rows.append(append_event(db, f"uji.bulk.{index}", {"i": index}))
        db.flush()
    db.commit()
    ids = [row.id for row in rows]
    db.close()

    response = admin_client.post(
        "/admin/audit/delete",
        data={"csrf": _csrf(), "ids": [str(value) for value in ids]},
        follow_redirects=False,
    )
    assert response.status_code == 303

    from sqlalchemy import select

    from tte_core.models import AuditEvent

    db = _db()
    marks = {f"uji.bulk.{index}" for index in range(3)}
    left = (
        db.execute(
            select(AuditEvent).where(AuditEvent.event_type.in_(marks))
        )
        .scalars()
        .all()
    )
    assert left == []
    ok, _count = verify_chain(db)
    assert ok is True
    db.close()
