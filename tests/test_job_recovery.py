import asyncio
import uuid
from collections import OrderedDict
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend import main


@pytest.fixture
def setup(monkeypatch):
    monkeypatch.setattr(main, "TOKEN", "")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setattr(main, "jobs", OrderedDict())
    monkeypatch.setattr(main, "datasets", OrderedDict())
    submissions = []
    monkeypatch.setattr(main, "pool", SimpleNamespace(submit=submissions.append))
    client = TestClient(main.app, headers={"X-Session-ID": str(uuid.uuid4())})
    demo = client.post("/api/demo").json()
    body = {"dataset_id": demo["dataset_id"], "mapping": demo["suggested_mapping"],
            "options": {"method": "weighted_integral", "vin": 28}}
    return client, body, submissions


def test_duplicate_submission_resumes_and_active_lookup_is_isolated(setup):
    client, body, submissions = setup
    body["device_workspace"] = "Bench B"
    first = client.post("/api/identify", json=body)
    second = client.post("/api/identify", json=body)
    assert first.status_code == second.status_code == 202
    ident = first.json()["job_id"]
    assert second.json() == {"job_id": ident, "status": "queued", "resumed": True}
    assert len(submissions) == 1
    active = client.get("/api/jobs/active")
    assert active.json()["job"]["job_id"] == ident
    assert active.json()["job"]["device_workspace"] == "Bench B"
    assert active.headers["cache-control"] == "no-store"
    other = {"X-Session-ID": str(uuid.uuid4())}
    assert client.get("/api/jobs/active", headers=other).json() == {"job": None}
    assert client.get("/api/jobs/"+ident, headers=other).status_code == 404
    main.jobs[ident]["status"] = "running"
    assert client.post("/api/identify", json=body).json()["status"] == "running"
    main.jobs[ident]["status"] = "complete"
    assert client.get("/api/jobs/active").json() == {"job": None}
    assert client.get("/api/jobs/"+ident).headers["cache-control"] == "no-store"
    main.jobs[ident]["result"] = {"diagnostics": {}}
    assert client.get("/api/experiments").json()["device_jobs"] == {ident: "Bench B"}


def test_changed_config_keeps_old_job_and_chat_can_recover_it(setup, monkeypatch):
    from provider_stub import install
    captured = install(monkeypatch, execute=True)
    client, body, submissions = setup
    ident = client.post("/api/identify", json=body).json()["job_id"]
    changed = {**body, "options": {"method": "weighted_integral", "vin": 30}}
    assert client.post("/api/identify", json=changed).status_code == 409
    response = client.post("/api/chat", json={**changed, "message": "开始参数辨识", "identification_enabled": True})
    assert response.status_code == 200
    assert response.json()["job_id"] == ident
    assert '"configuration_changed": true' in captured[-1]["messages"][-1]["content"]
    assert len(submissions) == 1
    assert main.jobs[ident]["config"]["options"]["vin"] == 28


def test_executor_rejection_does_not_leave_queued_job(setup, monkeypatch):
    client, body, _ = setup
    def reject(callback):
        raise RuntimeError("executor shut down")
    monkeypatch.setattr(main, "pool", SimpleNamespace(submit=reject))
    response = client.post("/api/identify", json=body)
    assert response.status_code == 503
    assert client.get("/api/jobs/active").json() == {"job": None}
    assert all(job["status"] == "failed" for job in main.jobs.values())


def test_training_clock_counts_only_pann_stage_and_survives_polling(setup, monkeypatch):
    client, body, submissions = setup
    body["options"]["method"] = "pann"
    monkeypatch.setattr(main, "pann_available", lambda: True)
    job_id = client.post("/api/identify", json=body).json()["job_id"]
    def status():
        return main.get_job(job_id, owner=main.jobs[job_id]["owner"])
    assert status()["training_elapsed_s"] is None
    now = 100.
    monkeypatch.setattr(main, "time", SimpleNamespace(time=main.time.time, perf_counter=lambda: now))

    def identify(self, operation, dataset, mapping, options, progress):
        nonlocal now
        progress("initialization")
        now += 10
        progress("pann_training")
        now += 12.5
        assert status()["training_elapsed_s"] == 12.5
        progress("pann_training")
        now += 1
        progress("validation")
        now += 3
        assert status()["training_elapsed_s"] == 13.5
        return {"elapsed_s": 26.5}

    monkeypatch.setattr(main.Worker, "run", identify)
    submissions[0]()
    assert status()["result"] == {"elapsed_s": 26.5, "training_elapsed_s": 13.5}


def test_stop_queued_and_late_submission_is_owner_scoped(setup):
    client, body, submissions = setup
    batch = {"X-Task-Batch": str(uuid.uuid4())}
    other = {"X-Session-ID": str(uuid.uuid4()), **batch}
    ident = client.post("/api/identify", json=body, headers=batch).json()["job_id"]
    assert client.post("/api/tasks/stop", headers=other).status_code == 200
    assert client.get("/api/jobs/" + ident).json()["status"] == "queued"
    assert client.post("/api/tasks/stop", headers=batch).json()["status"] == "stopped"
    submissions[0]()
    assert client.get("/api/jobs/" + ident).json()["status"] == "cancelled"
    assert client.get("/api/experiments").json()["experiments"] == []
    assert client.post("/api/identify", json=body, headers=batch).status_code == 409
    assert client.post("/api/identify", json=body, headers={"X-Task-Batch": str(uuid.uuid4())}).status_code == 202


def test_stop_releases_agent_and_manual_without_cancelling_other_owner(tmp_path, monkeypatch):
    monkeypatch.setattr(main.agent_tasks, "ROOT", tmp_path / "agents")
    monkeypatch.setattr(main.plecs_bridge, "ROOT", tmp_path / "bridge")
    async def wait_forever(*args):
        await asyncio.Event().wait()
    monkeypatch.setattr(main.manual_import, "process", wait_forever)
    async def scenario():
        a, b = str(uuid.uuid4()), str(uuid.uuid4())
        agent = main.agent_tasks.launch(a, main.ChatRequest(message="test"), wait_forever)["id"]
        mine = main.manual_import.start(b"one", "one.pdf", a)["job_id"]
        shared = main.manual_import.start(b"two", "two.pdf", a)["job_id"]
        assert main.manual_import.start(b"two", "two.pdf", b)["job_id"] == shared
        await asyncio.sleep(0)
        await main.stop_current_tasks(a, uuid.uuid4())
        assert main.agent_tasks.read(a, agent)["state"] == "cancelled"
        assert main.manual_import.job_status(mine, a)["status"] == "cancelled"
        assert main.manual_import.job_status(shared, a)["status"] == "cancelled"
        assert main.manual_import.job_status(shared, b)["status"] == "processing"
        await main.stop_current_tasks(b, uuid.uuid4())
    asyncio.run(scenario())


def test_stop_interrupts_foreground_request_and_rejects_late_agent_submission(tmp_path, monkeypatch):
    import httpx
    monkeypatch.setattr(main, "TOKEN", "")
    monkeypatch.setattr(main.agent_tasks, "ROOT", tmp_path / "agents")
    monkeypatch.setattr(main.plecs_bridge, "ROOT", tmp_path / "bridge")
    async def scenario():
        started = asyncio.Event()
        async def chat(body):
            started.set()
            await asyncio.Future()
        monkeypatch.setattr(main, "chat_runner", lambda *args: chat)
        headers = {"X-Session-ID": str(uuid.uuid4()), "X-Task-Batch": str(uuid.uuid4())}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test", headers=headers) as c:
            pending = asyncio.create_task(c.post("/api/chat", json={"message":"test"}))
            await asyncio.wait_for(started.wait(), 3)
            response = await asyncio.wait_for(c.post("/api/tasks/stop"), 5)
            assert response.json()["status"] == "stopped"
            assert (await pending).status_code == 409
            assert (await c.post("/api/agent/tasks", json={"message":"test"})).status_code == 409
    asyncio.run(scenario())
