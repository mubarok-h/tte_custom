from __future__ import annotations

import re
import uuid

from tte_core.admin_auth import csrf_token
from tte_core.config import get_settings


def _csrf() -> str:
    return csrf_token(get_settings())


def _login(client) -> None:
    response = client.post(
        "/admin/login",
        data={
            "username": get_settings().admin_username,
            "password": get_settings().admin_token,
            "csrf": _csrf(),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text


def _master_ids() -> tuple[str, str, str]:
    from sqlalchemy import select

    from tte_core.db import get_session_factory
    from tte_core.models import Faculty, Institution, StudyProgram

    db = get_session_factory()()
    inst = db.execute(select(Institution).limit(1)).scalar_one()
    fac = db.execute(
        select(Faculty).where(Faculty.institution_id == inst.id).limit(1)
    ).scalar_one()
    prog = db.execute(
        select(StudyProgram).where(StudyProgram.faculty_id == fac.id).limit(1)
    ).scalar_one()
    ids = (inst.id, fac.id, prog.id)
    db.close()
    return ids


def _create_template(client, letter_type: str, body: str) -> str:
    created = client.post(
        "/admin/letter-templates/save",
        data={
            "csrf": _csrf(),
            "letter_type": letter_type,
            "name": letter_type,
            "audience": "mahasiswa",
            "body_html": body,
            "signer_id": "",
            "is_active": "1",
        },
        follow_redirects=False,
    )
    assert created.status_code == 303

    from sqlalchemy import select

    from tte_core.db import get_session_factory
    from tte_core.models import LetterTemplate

    db = get_session_factory()()
    template = db.execute(
        select(LetterTemplate).where(LetterTemplate.letter_type == letter_type)
    ).scalar_one()
    template_id = template.id
    db.close()
    return template_id


def _add_field(
    client,
    template_id: str,
    *,
    key: str = "nomor_sk",
    label: str = "Nomor SK",
    field_type: str = "text",
    required: bool = True,
    options: str = "",
):
    return client.post(
        f"/admin/letter-templates/{template_id}/fields",
        data={
            "csrf": _csrf(),
            "label": label,
            "key": key,
            "field_type": field_type,
            "required": "1" if required else "",
            "options": options,
            "sort_order": "1",
        },
        follow_redirects=False,
    )


def test_custom_field_crud_and_keyword(client):
    _login(client)
    letter_type = f"Surat Custom {uuid.uuid4().hex[:6]}"
    template_id = _create_template(
        client, letter_type, "<p>Nomor SK: [Nomor_SK]</p>"
    )

    page = client.get(f"/admin/letter-templates/{template_id}/fields")
    assert page.status_code == 200
    assert "Kolom Isian" in page.text

    saved = _add_field(client, template_id)
    assert saved.status_code == 303

    page = client.get(f"/admin/letter-templates/{template_id}/fields")
    assert "Nomor SK" in page.text
    assert "[nomor_sk]" in page.text

    editor = client.get(f"/admin/letter-templates/{template_id}")
    assert 'data-keyword="nomor_sk"' in editor.text

    # Key yang bentrok dengan keyword bawaan ditolak.
    rejected = _add_field(
        client, template_id, key="nama", label="Nama Palsu"
    )
    assert rejected.status_code == 303

    from sqlalchemy import select

    from tte_core.db import get_session_factory
    from tte_core.models import LetterField

    db = get_session_factory()()
    keys = {
        row.key
        for row in db.execute(
            select(LetterField).where(LetterField.template_id == template_id)
        ).scalars()
    }
    db.close()
    assert keys == {"nomor_sk"}


def test_custom_fields_public_form_and_store(client):
    _login(client)
    letter_type = f"Surat Custom Form {uuid.uuid4().hex[:6]}"
    template_id = _create_template(
        client, letter_type, "<p>Nomor: [Nomor_SK] ([Nomor_SK])</p>"
    )
    _add_field(client, template_id, key="nomor_sk", label="Nomor SK")

    form = client.get("/permohonan")
    assert form.status_code == 200
    assert f'data-letter-type="{letter_type}"' in form.text
    assert 'name="nomor_sk"' in form.text

    inst, fac, prog = _master_ids()
    base = {
        "csrf": _csrf(),
        "applicant_type": "mahasiswa",
        "applicant_name": "Pemohon Custom",
        "nim": f"NIM-{uuid.uuid4().hex[:8]}",
        "email": "custom@example.test",
        "institution_id": inst,
        "faculty_id": fac,
        "program_id": prog,
        "letter_type": letter_type,
        "purpose": "Uji",
        "notes": "Uji custom",
    }

    missing = client.post("/permohonan", data=base, follow_redirects=False)
    assert missing.status_code == 400
    assert "Nomor SK wajib diisi" in missing.text

    submitted = client.post(
        "/permohonan",
        data={**base, "nomor_sk": "SK/123/2026"},
        follow_redirects=False,
    )
    assert submitted.status_code == 303, submitted.text
    request_no = re.search(
        r"REQ-[A-Z0-9-]+", submitted.headers["location"]
    ).group(0)

    from sqlalchemy import select

    from tte_core.db import get_session_factory
    from tte_core.models import LetterRequest

    db = get_session_factory()()
    letter = db.execute(
        select(LetterRequest).where(LetterRequest.request_no == request_no)
    ).scalar_one()
    assert letter.custom_values == {"nomor_sk": "SK/123/2026"}
    letter_id = letter.id
    db.close()

    detail = client.get(f"/admin/letters/{letter_id}")
    assert detail.status_code == 200
    assert "Data tambahan" in detail.text
    assert "SK/123/2026" in detail.text

    # Admin memperbaiki nilai sebelum disetujui.
    updated = client.post(
        f"/admin/letters/{letter_id}/custom-values",
        data={"csrf": _csrf(), "nomor_sk": "SK/999/2026"},
        follow_redirects=False,
    )
    assert updated.status_code == 303

    db = get_session_factory()()
    letter = db.get(LetterRequest, letter_id)
    assert letter.custom_values == {"nomor_sk": "SK/999/2026"}
    db.close()


def test_custom_field_renders_in_pdf_context(client):
    from datetime import datetime, timezone

    from tte_core.letter_docs import build_context, render_text
    from tte_core.models import LetterRequest, LetterTemplate

    settings = get_settings()
    template = LetterTemplate(
        letter_type="Surat Uji Custom",
        name="uji",
        body_html="<p>SK [Nomor_SK] / [nomor_sk]</p>",
    )
    letter = LetterRequest(
        request_no="REQ-1",
        applicant_name="Uji",
        nim="1",
        email="a@b.c",
        letter_type=template.letter_type,
        status="submitted",
        submitted_at=datetime.now(timezone.utc),
        custom_values={"nomor_sk": "SK-77"},
    )
    context = build_context(letter, None, settings)
    rendered, unknown = render_text(template.body_html, context)
    assert unknown == []
    assert "SK-77" in rendered
    assert "sk-77" in rendered
