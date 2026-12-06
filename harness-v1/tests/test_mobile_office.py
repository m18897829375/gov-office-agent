from test_api_scenarios import client, srt, bearer


def test_file_library_lifecycle(client):
    h = bearer("clerk-key")
    saved = client.post(
        "/v1/library",
        params={"name": "会议材料.txt"},
        content="原稿".encode(),
        headers=h,
    )
    assert saved.status_code == 200, saved.text
    item = saved.json()["id"]
    url = "/v1/library/" + item
    assert (
        client.get(url + "/versions/1", headers=bearer("reviewer-key")).status_code
        == 404
    )
    assert (
        client.put(
            url,
            params={"name": "新稿.txt", "expected": 1, "keep": True},
            content=b"2",
            headers=h,
        ).status_code
        == 200
    )
    assert client.get(url + "/versions/1", headers=h).content == "原稿".encode()
    assert (
        client.put(
            url, params={"name": "三稿.txt", "expected": 2}, content=b"3", headers=h
        ).status_code
        == 200
    )
    assert client.get(url + "/versions/2", headers=h).status_code == 404
    assert client.post(url + "/trash?expected=3", headers=h).status_code == 200
    assert (
        client.get("/v1/library?trash=true", headers=h).json()["items"][0]["id"] == item
    )
    assert client.post(url + "/restore?expected=3", headers=h).status_code == 200
    assert client.get(url + "/versions/3", headers=h).content == b"3"
    client.post(url + "/trash?expected=3", headers=h)
    assert client.post(url + "/purge?expected=3", headers=h).status_code == 200
    assert client.get("/v1/library?trash=true", headers=h).json()["items"] == []


def test_disk_reclaimed_and_seven_day_expiry(client):
    from pathlib import Path
    import sqlite3, time

    lib = client.app.state.gov.scenarios.service().library
    h = bearer("clerk-key")
    file = client.post(
        "/v1/library?name=archive.pdf", content=b"x" * (3 * 1024 * 1024), headers=h
    ).json()["id"]
    disk = lambda: sum(p.stat().st_size for p in Path(lib.blobs).iterdir())
    assert disk() >= 3 * 1024 * 1024
    url = f"/v1/library/{file}"
    client.post(url + "/trash?expected=1", headers=h)
    assert disk() >= 3 * 1024 * 1024
    with sqlite3.connect(lib.path) as db:
        db.execute(
            "UPDATE library_files SET deleted=? WHERE id=?",
            (time.time() - 8 * 86400, file),
        )
    lib.cleanup()
    assert disk() == 0


def test_word_selection_and_explicit_adoption(client):
    from io import BytesIO
    from zipfile import ZipFile
    from test_api_scenarios import s2_input, detail

    doc = BytesIO()
    with ZipFile(doc, "w") as z:
        z.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>依据原文</w:t></w:r></w:p><w:tbl><w:tr><w:tc><w:p><w:r><w:t>表格条款</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>',
        )
    h = bearer("clerk-key")
    fid = client.post(
        "/v1/library", params={"name": "依据.docx"}, content=doc.getvalue(), headers=h
    ).json()["id"]
    data = s2_input()
    data.pop("references", None)
    created = client.post(
        "/v1/scenarios/tasks",
        headers={**h, "Idempotency-Key": "word"},
        json={
            "scenario": "S2",
            "input": data,
            "library_files": [{"id": fid, "version": 1}],
        },
    )
    assert created.status_code == 201, created.text
    tid = created.json()["task_id"]
    before = detail(client, tid)
    ref = before["head"]["input_snapshot"]["references"][0]
    assert ref["text"] == "依据原文\n表格条款"
    client.put(
        "/v1/library/" + fid,
        params={"name": "修订依据.txt", "expected": 1},
        content="新条款".encode(),
        headers=h,
    )
    assert detail(client, tid)["input"]["references"][0] == ref
    applied = client.post(
        f"/v1/scenarios/tasks/{tid}/library/{fid}/adopt?version=2&expected_revision=1",
        headers=h,
    )
    assert applied.status_code == 200, applied.text
    after = detail(client, tid)
    assert after["input"]["references"][0]["text"] == "新条款"
    assert after["head"]["content"] == before["head"]["content"]
    old = client.get(
        f"/v1/scenarios/tasks/{tid}/revisions/1", headers=bearer("reviewer-key")
    ).json()
    assert old["input_snapshot"]["references"][0] == ref


def test_final_word_matches_approved_revision(client):
    from io import BytesIO
    from zipfile import ZipFile
    from xml.etree import ElementTree as ET
    from test_api_scenarios import create, s2_input, detail, submit

    h = bearer("clerk-key")
    task_id = create(client, "S2", s2_input()).json()["task_id"]
    url = f"/v1/scenarios/tasks/{task_id}"
    for state in ("draft", "pending_review", "approved", "final"):
        response = client.get(url + "/final.docx", headers=h)
        if state != "final":
            assert response.status_code == 409
        if state == "draft":
            review_id = submit(client, task_id)["review_id"]
        elif state == "pending_review":
            assert (
                client.post(
                    f"/v1/scenarios/reviews/{review_id}/decide",
                    json={"decision": "approve"},
                    headers=bearer("reviewer-key"),
                ).status_code
                == 200
            )
        elif state == "approved":
            assert client.post(url + "/finalize", headers=h).status_code == 200
    assert response.status_code == 200, response.text
    assert "UTF-8''%" in response.headers["content-disposition"]
    with ZipFile(BytesIO(response.content)) as z:
        xml = ET.fromstring(z.read("word/document.xml"))
    lines = [
        n.text or ""
        for n in xml.iter(
            "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t"
        )
    ]
    approved = detail(client, task_id)["head"]["content"]
    assert "\n".join(lines) == approved
    assert client.get(url + "/final.docx", headers=h).status_code == 200
    assert detail(client, task_id)["current_revision"] == 1


def test_current_content_must_pass_to_submit_even_for_legacy_manual(client):
    import sqlite3
    from test_api_scenarios import create, s2_input, detail

    h = bearer("clerk-key")
    tid = create(client, "S2", s2_input()).json()["task_id"]
    url = f"/v1/scenarios/tasks/{tid}"
    original = detail(client, tid)["head"]["content"]
    content = "需补充的草稿"
    response = client.post(
        url + "/revise",
        headers=h,
        json={"mode": "manual", "content": content, "expected_revision": 1},
    )
    assert response.status_code == 200 and not response.json()["validation"]["ok"]
    db_path = client.app.state.gov.scenarios.service().library.path
    with sqlite3.connect(db_path) as db:
        db.execute(
            """UPDATE revisions SET validation_json='{"ok":true}' WHERE task_id=? AND revision=2""",
            (tid,),
        )
        db.execute(
            """UPDATE review_tasks SET validation_json='{"ok":true}' WHERE id=?""",
            (tid,),
        )
    for gateway in (False, True):
        assert (
            client.post(
                url + "/submit",
                headers=h,
                json={"gateway": gateway, "expected_revision": 2},
            ).status_code
            == 409
        )
    assert detail(client, tid)["reviews"] == []
    assert (
        client.post(
            url + "/revise",
            headers=h,
            json={"mode": "manual", "content": original, "expected_revision": 1},
        ).status_code
        == 409
    )
    edited = original + "\n"
    good = client.post(
        url + "/revise",
        headers=h,
        json={"mode": "manual", "content": edited, "expected_revision": 2},
    )
    assert (
        good.status_code == 200
        and good.json()["content"] == edited
        and good.json()["validation"]["ok"]
    )
    assert (
        client.post(
            url + "/submit", headers=h, json={"expected_revision": 3}
        ).status_code
        == 200
    )
    assert (
        client.post(
            url + "/revise",
            headers=h,
            json={"mode": "manual", "content": "x", "expected_revision": 3},
        ).status_code
        == 409
    )


def test_backup_restore_download_sha(client, tmp_path):
    from ops.backup import run_backup
    from ops.restore import restore
    from test_api_scenarios import create, s2_input
    import hashlib
    from scenarios.file_library import FileLibrary
    from types import SimpleNamespace

    create(client, "S2", s2_input())
    lib = client.app.state.gov.scenarios.service().library
    raw = "中文附件备份".encode()
    fid = client.post(
        "/v1/library?name=backup.txt", content=raw, headers=bearer("clerk-key")
    ).json()["id"]
    dest = tmp_path / "backups"
    run_backup(dest=dest, runtime_root=lib.path.parent, prune=False)
    target = tmp_path / "restored"
    restore(backup_dir=next(dest.iterdir()), target=target)
    restored = FileLibrary(target / "runtime" / "review.db")
    _, data = restored.read(SimpleNamespace(tenant_id="t1", user_id="clerk-01"), fid, 1)
    assert hashlib.sha256(data).digest() == hashlib.sha256(raw).digest()
