"""Verify upgrades with frozen real DSH outputs without issuing inference requests."""
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from io import BytesIO
from pathlib import Path

import httpx
from docx import Document
from playwright.sync_api import expect, sync_playwright
from lead_mobile_check import HERE, PROJECT, DEMO_CLERK, COMMENT, save


def digests(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def replay(api, base, target):
    results = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        reviewer = browser.new_context(**pw.devices["Pixel 7"])
        reviewer.add_init_script("localStorage.setItem('gov_key','reviewer-key')")
        page = reviewer.new_page()
        for task_id, action in (("task-0001", "approve"), ("task-0002", "reject")):
            url = "/v1/scenarios/tasks/" + task_id
            initial = api.get(url).raise_for_status().json()
            assert initial["state"] == "pending_review", initial["state"]
            head = initial["head"]
            raw = head["content"]
            assert head["dsh_session_id"].startswith("session-")
            assert api.get(url + "/final.docx").status_code == 409
            page.goto(f"{base}/task.html?id={task_id}")
            expect(page.locator("#content-pre")).to_have_text(raw.strip(), use_inner_text=True)
            with page.expect_response(lambda r: r.url.endswith("/decide")) as decision:
                page.locator(f'[data-action="{action}"]').click()
                if action == "reject":
                    page.locator("#reject-code").select_option(label="其他")
                    page.locator("#reject-text").fill(COMMENT)
                    page.locator("#reject-confirm").click()
            assert decision.value.ok
            readback = api.get(url).raise_for_status().json()
            assert readback["current_revision"] == initial["current_revision"]
            assert readback["state"] == ("approved" if action == "approve" else "rejected")
            assert api.get(url + "/final.docx").status_code == 409
            if action == "reject":
                assert any(item.get("reason_text") == COMMENT for item in readback["reviews"])
            else:
                api.post(url + "/finalize").raise_for_status()
                doc = api.get(url + "/final.docx").raise_for_status()
                path = target / "模拟通知-定稿.docx"
                path.write_bytes(doc.content)
                approved = raw.splitlines()
                approved[0] = approved[0].lstrip("#").lstrip()
                paragraphs = [p.text for p in Document(BytesIO(doc.content)).paragraphs]
                assert paragraphs == approved, (paragraphs[:2], approved[:2])
                again = api.get(url + "/final.docx").raise_for_status()
                assert [p.text for p in Document(BytesIO(again.content)).paragraphs] == approved
                final = api.get(url).raise_for_status().json()
                assert final["final_revision"] == initial["current_revision"]
                assert len(final["revisions"]) == len(initial["revisions"])
            results[task_id] = {"decision": action, "source_session": head["dsh_session_id"],
                                "revision": head["revision"], "source_sha256": hashlib.sha256(raw.encode()).hexdigest(),
                                "state": api.get(url).raise_for_status().json()["state"]}
        browser.close()
    return results


def main():
    archive = HERE.parent / "notice-20261204-first-r1-astra04" / "runtime"
    before = digests(archive)
    target = Path(tempfile.mkdtemp(prefix="historical-replay-", dir=HERE))
    run = target / "runtime"
    shutil.copytree(archive, run)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    with (target / "server.log").open("w", encoding="utf-8") as log:
        proc = subprocess.Popen([sys.executable, str(PROJECT / "scripts/web_server.py"), "--port", str(port),
                                 "--engine", "fixture"], cwd=PROJECT, stdout=log, stderr=subprocess.STDOUT,
                                env={**os.environ, "GOV_SCENARIO_RUN_ROOT": str(run), "PYTHONUTF8": "1"})
        try:
            with httpx.Client(base_url=base, headers=DEMO_CLERK, timeout=15) as api:
                for _ in range(100):
                    try:
                        if api.get("/v1/scenarios/meta").status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    if proc.poll() is not None:
                        raise RuntimeError(f"server exited {proc.returncode}")
                    time.sleep(0.25)
                results = replay(api, base, target)
        finally:
            proc.terminate()
            proc.wait(timeout=20)
            print("evidence:", target)
            assert digests(archive) == before, "Historical run changed"
    save(target / "summary.json", {"method": "Offline browser replay, two existing DSH-generated revisions",
            "new_inferences": 0, "physical_device": False, "archive_files_unchanged": len(before), "results": results})
    print(json.dumps(results, ensure_ascii=False))


if __name__ == "__main__":
    main()
