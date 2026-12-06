"""Reproduce the single-operator, two-identity mobile approval/return check."""
import argparse
import hashlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from playwright.sync_api import expect, sync_playwright


HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[2] / "harness-v1"
DEMO_CLERK = {"Authorization": "Bearer clerk-key"}
COMMENT = "请写明报到地点。"


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def run_check(base, case, target, engine, browser_name):
    with httpx.Client(base_url=base, headers=DEMO_CLERK, timeout=500) as api:
        fixture = PROJECT / "scenarios/e2e/fixtures/s2_demo.json"
        payload = json.loads(fixture.read_text(encoding="utf-8"))["input"]
        start = api.post("/v1/scenarios/tasks", json={"input": payload, "scenario": "S2", "submit": False, "assemble": True},
                         headers={"Idempotency-Key": f"review-{target.name}-{case}"})
        start.raise_for_status()
        made = start.json()
        task_id = made["task_id"]
        task_url = f"/v1/scenarios/tasks/{task_id}"
        task = api.get(task_url).json()
        assert task["state"] == "draft", task["state"]
        assert made["mock"] == (engine == "fixture"), made.keys()
        submitted = api.post(task_url + "/submit", json={"expected_revision": task["current_revision"]})
        if not submitted.is_success:
            raise AssertionError(f"{case} submit {submitted.status_code}: {submitted.text[:400]}")
        revision = task["current_revision"]
        with sync_playwright() as pw:
            browser = getattr(pw, browser_name).launch()
            device = "iPhone 13" if browser_name == "webkit" else "Pixel 7"
            mobile = browser.new_context(**pw.devices[device])
            mobile.add_init_script("localStorage.setItem('gov_key','reviewer-key')")
            page = mobile.new_page()
            page.set_default_timeout(10000)
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(f"{base}/task.html?id={task_id}")
            expect(page.locator("#content-pre")).to_contain_text(payload["elements"]["subject"])
            expect(page.locator("#tab-content")).to_contain_text(payload["references"][0]["title"])
            page.locator("#tab-content details").first.locator("summary").click()
            expect(page.locator("#tab-content")).to_contain_text(payload["references"][0]["text"])
            page.screenshot(path=target / f"mobile-{case}.png")
            review_id = submitted.json()["review_id"]
            with page.expect_response(lambda r: r.url.endswith(f"/reviews/{review_id}/decide")) as decision:
                page.locator(f'[data-action="{case}"]').click()
                if case == "reject":
                    page.locator("#reject-code").select_option(label="其他")
                    page.locator("#reject-text").fill(COMMENT)
                    page.locator("#reject-confirm").click()
            assert decision.value.ok, (decision.value.status, decision.value.url)
            desktop_browser = pw.chromium.launch()
            desktop = desktop_browser.new_context(viewport={"width": 1366, "height": 900})
            screen = desktop.new_page()
            screen.goto(f"{base}/task.html?id={task_id}")
            record = screen.locator("#reviews-table tbody tr").filter(has_text=review_id)
            expect(record).to_contain_text(f"r{revision}")
            expect(record).to_contain_text(case)
            if case == "reject":
                expect(record).to_contain_text(COMMENT)
            record.screenshot(path=target / f"desktop-{case}.png")
            assert not errors, errors
            desktop_browser.close()
            browser.close()
        fresh = api.get(task_url).json()
        rows = [r for r in fresh["reviews"] if r["id"] == review_id]
        assert len(rows) == 1 and rows[0]["revision"] == revision
        assert fresh["state"] == {"approve": "approved", "reject": "rejected"}[case]
        if case == "reject":
            assert rows[0]["reason_text"] == COMMENT
        return {"task": task_id, "revision": revision, "review": review_id, "decision": case,
                "state": fresh["state"], "reviewer": rows[0]["reviewer_id"], "reason": rows[0].get("reason_text"),
                "native_session": fresh["head"].get("dsh_session_id"), "mock": made["mock"],
                "body_sha256": hashlib.sha256(task["head"]["content"].encode()).hexdigest()}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", choices=["fixture", "dsh"], default="fixture")
    parser.add_argument("--browser", choices=["chromium", "webkit"], default="chromium")
    parser.add_argument("--base")
    args = parser.parse_args()
    target = Path(tempfile.mkdtemp(prefix=f"review-{args.engine}-", dir=HERE))
    proc = None
    with (target / "server.log").open("w", encoding="utf-8") as logs:
        try:
            base = args.base
            if base is None:
                with socket.socket() as sock:
                    sock.bind(("127.0.0.1", 0))
                    port = sock.getsockname()[1]
                base = f"http://127.0.0.1:{port}"
                env = {**os.environ, "PYTHONUTF8": "1", "GOV_SCENARIO_RUN_ROOT": str(target / "runtime")}
                proc = subprocess.Popen([sys.executable, str(PROJECT / "scripts/web_server.py"), "--port", str(port),
                                         "--host", "127.0.0.1", "--engine", args.engine], cwd=PROJECT, env=env,
                                        stdout=logs, stderr=subprocess.STDOUT)
            for attempt in range(90):
                try:
                    if httpx.get(base + "/health", timeout=1).status_code < 500:
                        break
                except httpx.TransportError:
                    pass
                if proc and proc.poll() is not None:
                    raise RuntimeError(f"server exited {proc.returncode}")
                time.sleep(0.4)
            summary = {"engine": args.engine, "mobile_browser": args.browser,
                       "device": "iPhone 13 emulation" if args.browser == "webkit" else "Pixel 7 emulation",
                       "desktop_browser": "chromium", "results": []}
            for decision in ("approve", "reject"):
                summary["results"].append(run_check(base, decision, target, args.engine, args.browser))
                save(target / "summary.json", summary)
            print(json.dumps(summary, ensure_ascii=False))
        finally:
            print("evidence:", target)
            if proc and proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=15)


if __name__ == "__main__":
    main()
