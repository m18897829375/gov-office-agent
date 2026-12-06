"""Exercise multi-page Word export through the regular business HTTP routes in an isolated fixture."""
import json
import os
import hashlib
import tempfile
from io import BytesIO
from pathlib import Path
import sys

from docx import Document
from fastapi.testclient import TestClient
from lead_mobile_check import PROJECT, HERE, DEMO_CLERK, save

sys.path[:0] = [str(PROJECT), str(PROJECT / "src")]
from scripts.web_server import build_app


def main():
    target = Path(tempfile.mkdtemp(prefix="long-word-", dir=HERE))
    os.environ["GOV_SCENARIO_RUN_ROOT"] = str(target / "runtime")
    app, runtime, _ = build_app(engine_kind="fixture")
    data = json.loads((PROJECT / "scenarios/e2e/fixtures/s2_demo.json").read_text(encoding="utf8"))["input"]
    original = data["references"][0]["text"]
    try:
        with TestClient(app) as client:
            result = client.post("/v1/scenarios/tasks", headers={**DEMO_CLERK, "Idempotency-Key": "long-format"},
                                 json={"scenario": "S2", "input": data, "assemble": True}).raise_for_status().json()
            url = "/v1/scenarios/tasks/" + result["task_id"]
            view = client.get(url, headers=DEMO_CLERK).raise_for_status().json()
            initial = view["head"]["content"]
            contact = initial.index("联系人")
            content = initial[:contact] + "\n\n".join(f"排版模拟段落{n}　{original}" for n in range(1, 13)) + "\n\n" + initial[contact:]
            revised = client.post(url + "/revise", headers=DEMO_CLERK,
                                  json={"mode": "manual", "expected_revision": 1, "content": content}).raise_for_status().json()
            assert revised["validation"]["ok"], revised["validation"]
            assert client.get(url + "/final.docx", headers=DEMO_CLERK).status_code == 409
            review = client.post(url + "/submit", headers=DEMO_CLERK, json={"expected_revision": 2}).raise_for_status().json()
            assert client.get(url + "/final.docx", headers=DEMO_CLERK).status_code == 409
            client.post("/v1/scenarios/reviews/" + review["review_id"] + "/decide",
                        headers={"Authorization": "Bearer reviewer-key"}, json={"decision": "approve"}).raise_for_status()
            assert client.get(url + "/final.docx", headers=DEMO_CLERK).status_code == 409
            client.post(url + "/finalize", headers=DEMO_CLERK).raise_for_status()
            body = client.get(url + "/final.docx", headers=DEMO_CLERK).raise_for_status().content
            (target / "模拟长稿.docx").write_bytes(body)
            paragraphs = [p.text for p in Document(BytesIO(body)).paragraphs]
            expected = content.splitlines()
            expected[0] = expected[0].lstrip("#").lstrip()
            assert paragraphs == expected
            save(target / "summary.json", {"engine": "fixture", "revision": 2, "paragraphs": len(paragraphs),
                 "characters": len(content), "content_verified": True, "file_sha256": hashlib.sha256(body).hexdigest()})
    finally:
        runtime.close()
        print("evidence:", target)


if __name__ == "__main__":
    main()
