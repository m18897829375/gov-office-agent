"""Retain success-only idempotency outside the live S2 recovery workflow."""
import pytest
from scenarios.generator import GenerationError
from test_dsh_generator import build_client, fixture, CLERK

@pytest.mark.parametrize("scenario", ["S1", "S2", "S3"])
def test_transient_fixture_create_retries_same_key(tmp_path, monkeypatch, scenario):
    _, client = build_client(tmp_path)
    generator = client.app.state.gov.scenarios.service().generator
    original = generator.generate
    calls = []
    def transient(**kwargs):
        calls.append(kwargs["stage"])
        if len(calls) == 1:
            raise GenerationError("temporary test interruption")
        return original(**kwargs)
    monkeypatch.setattr(generator, "generate", transient)
    body = {"scenario": scenario, "input": fixture(scenario.lower()+"_demo.json")["input"]}
    headers = {**CLERK, "Idempotency-Key": "transient"}
    first = client.post("/v1/scenarios/tasks", json=body, headers=headers)
    retry = client.post("/v1/scenarios/tasks", json=body, headers=headers)
    replay = client.post("/v1/scenarios/tasks", json=body, headers=headers)
    assert first.status_code == 502
    assert retry.status_code == 201 and replay.status_code == 200
    assert retry.json()["task_id"] == replay.json()["task_id"]
    assert calls == ["initial", "initial"]
