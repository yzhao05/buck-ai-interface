"""Archive writes and dataset cache changes must succeed or fail together."""
import hashlib
import sqlite3
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend import archive, main


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(archive, "store", archive.ArchiveStore(tmp_path))
    monkeypatch.setattr(main, "datasets", OrderedDict())
    monkeypatch.setattr(main, "jobs", OrderedDict())
    monkeypatch.setattr(main, "TOKEN", "")
    monkeypatch.delenv("ARCHIVE_MAX_BYTES", raising=False)
    return TestClient(main.app, headers={"X-Archive-Key": "a" * 64}, raise_server_exceptions=False)


def csv_bytes(value):
    return b"time,iL,vo\n" + b"".join(f"{i},{value},12\n".encode() for i in range(40))


def upload(client, owner, value, *, name="input.csv", keep=None):
    return client.post("/api/datasets", headers={"X-Session-ID": owner},
                       params={"keep_dataset_id": keep} if keep else {},
                       data={"archive_epoch": "0", "archive_device": "bench"},
                       files={"file": (name, csv_bytes(value))})


def copy_csv(client, source, target, record):
    return client.post("/api/datasets/from-archive", headers={"X-Session-ID": target},
                       json={"conversation_id": source, "epoch": 0, "sha256": record["sha256"],
                             "filename": record["filename"], "device": "bench", "copy_epoch": 0})


def stage_csv(client, owner, value=1):
    result = client.post("/api/datasets", headers={"X-Session-ID": owner}, data={"stage_only": "true"},
                         files={"file": ("input.csv", csv_bytes(value))})
    assert result.is_success, result.text
    assert "archived_wave" not in result.json()
    return result.json()


def test_staged_csv_commit_requires_both_session_and_archive_key(client):
    owner = str(uuid4())
    staged = stage_csv(client, owner)
    endpoint = f"/api/datasets/{staged['dataset_id']}/archive"
    target = {"device": "bench", "epoch": 0}
    other_key = {"X-Session-ID": owner, "X-Archive-Key": "b" * 64}
    assert client.post(endpoint, headers=other_key, json=target).status_code in (403, 404)
    assert client.post(endpoint, headers={"X-Session-ID": str(uuid4())}, json=target).status_code in (403, 404)
    assert client.get("/api/archive", headers=other_key).json()["conversations"] == []
    assert client.get("/api/archive").json()["conversations"] == []

    result = client.post(endpoint, headers={"X-Session-ID": owner}, json=target)
    assert result.is_success, result.text
    wave = result.json()
    assert wave["sha256"] == staged["sha256"]
    assert wave["device"] == target["device"] and wave["epoch"] == target["epoch"]
    path = f"/api/archive/conversations/{owner}"
    assert client.get(path).json()["record"]["device_catalog"]["waves"] == [wave]
    assert client.get(f"{path}/files/{wave['sha256']}?epoch=0").content == csv_bytes(1)
    # The same cache entry must now be bound to the generation that accepted it.
    assert client.post(path, json={"id": owner, "updated": 1, "file_epoch": 1}).is_success
    retry = client.post(endpoint, headers={"X-Session-ID": owner}, json={**target, "epoch": 1})
    assert retry.status_code in (404, 409, 410)
    assert client.get(path).json()["files"] == []


def test_stopped_commit_rolls_back_file_and_metadata(client, monkeypatch):
    owner = str(uuid4())
    identifier = stage_csv(client, owner)["dataset_id"]
    stopped = Event()
    original = archive.store.stage_file

    @contextmanager
    def stop_before_commit(*args, **kwargs):
        with original(*args, **kwargs) as pending:
            db, _ = pending
            assert db.execute("SELECT count(*) FROM files").fetchone()[0] == 1
            stopped.set()
            yield pending

    with monkeypatch.context() as patch:
        patch.setattr(archive.store, "stage_file", stop_before_commit)
        with pytest.raises(HTTPException) as error:
            main._retain_dataset(identifier, main.ArchiveTarget(), owner, archive.owner("a" * 64), stopped=stopped)
    assert stopped.is_set() and error.value.status_code == 409
    assert client.get("/api/archive").json()["conversations"] == []
    with archive.store.connect() as db:
        assert db.execute("SELECT count(*) FROM files").fetchone()[0] == 0
    assert client.post(f"/api/datasets/{identifier}/archive", headers={"X-Session-ID": owner}, json={}).is_success


@pytest.mark.parametrize("change", ["delete", "clear"])
@pytest.mark.parametrize("backup", [False, True])
def test_borrowed_commit_rechecks_original_generation(client, change, backup):
    source, target = str(uuid4()), str(uuid4())
    record = upload(client, source, 1).json()
    headers = {"X-Session-ID": target}
    if backup:
        borrowed = client.post("/api/datasets", headers=headers, files={"file": ("input.csv", csv_bytes(1))},
                               data={"stage_only": "true", "backup_conversation_id": source, "backup_epoch": 0})
    else:
        borrowed = client.post("/api/datasets/from-archive", headers=headers,
                               json={"conversation_id": source, "epoch": 0, "sha256": record["sha256"],
                                     "filename": record["filename"]})
    assert borrowed.is_success, borrowed.text
    source_url = f"/api/archive/conversations/{source}"
    if change == "delete":
        assert client.delete(source_url).is_success
    else:
        assert client.post(source_url, json={"id": source, "updated": 1, "file_epoch": 1}).is_success
        assert client.post(f"{source_url}/files/{record['sha256']}?epoch=1",
                           files={"file": ("input.csv", csv_bytes(1))}).is_success
    result = client.post(f"/api/datasets/{borrowed.json()['dataset_id']}/archive", headers=headers, json={})
    assert result.status_code in (404, 409, 410)
    assert client.get(f"/api/archive/conversations/{target}").status_code == 404


def test_verified_browser_backup_can_replace_missing_file(client):
    source, target = str(uuid4()), str(uuid4())
    path = f"/api/archive/conversations/{source}"
    assert client.post(path, json={"id": source, "updated": 1}).is_success
    result = client.post("/api/datasets", headers={"X-Session-ID": target},
                         files={"file": ("input.csv", csv_bytes(1))},
                         data={"archive_epoch": 0, "backup_conversation_id": source, "backup_epoch": 0})
    assert result.is_success, result.text
    sha = result.json()["sha256"]
    assert client.get(f"/api/archive/conversations/{target}/files/{sha}?epoch=0").content == csv_bytes(1)
    assert not client.get(path).json()["files"]


@pytest.mark.parametrize("legacy", [False, True])
def test_new_vault_at_capacity_can_recycle_durable_cache_only(client, legacy):
    temporary = client.post("/api/datasets", headers={"X-Session-ID": str(uuid4())},
                            files={"file": ("legacy.csv", csv_bytes(0))}).json()["dataset_id"]
    protected = stage_csv(client, str(uuid4()))["dataset_id"]
    pinned = upload(client, str(uuid4()), 2).json()["dataset_id"]
    main.jobs["active"] = dict(status="running", dataset_id=pinned, created=main.time.time())
    source = str(uuid4())
    first = upload(client, source, 3).json()
    for i in range(4, 12):
        assert upload(client, str(uuid4()), i).is_success
    assert len(main.datasets) == 12
    other = {"X-Archive-Key": "b" * 64, "X-Session-ID": str(uuid4())}
    result = client.post("/api/datasets", headers=other, data={} if legacy else {"archive_epoch": 0},
                         files={"file": ("first.csv", csv_bytes(13))})
    assert result.is_success, result.text
    assert len(main.datasets) == 12 and protected in main.datasets and pinned in main.datasets
    assert temporary in main.datasets
    assert first["dataset_id"] not in main.datasets
    path = f"/api/archive/conversations/{source}/files/{first['sha256']}?epoch=0"
    assert client.get(path, headers=other).status_code == 404
    assert client.get(path).content == csv_bytes(3)
    reopened = copy_csv(client, source, str(uuid4()), first)
    assert reopened.is_success and reopened.json()["sha256"] == first["sha256"]


def test_cache_at_capacity_reuses_only_confirmed_local_syncs(client):
    owners = [str(uuid4()) for _ in range(12)]
    records = [stage_csv(client, owner, i) for i, owner in enumerate(owners)]
    other = {"X-Archive-Key": "b" * 64, "X-Session-ID": str(uuid4())}

    def sync(i, headers=None):
        url = "/api/archive/conversations/" + owners[i]
        assert client.post(url, headers=headers, json={"id": owners[i], "updated": 123}).is_success
        sha = records[i]["sha256"]
        path = f"{url}/files/{sha}?epoch=0"
        assert client.post(path, headers=headers, files={"file": ("input.csv", csv_bytes(i))}).is_success
        return path

    def incoming():
        return client.post("/api/datasets", headers=other, data={"archive_epoch": 0},
                           files={"file": ("new.csv", csv_bytes(12))})

    sync(0, other)  # Same conversation ID and bytes in another vault do not count.
    sync(1)
    main.jobs["busy"] = dict(status="running", dataset_id=records[1]["dataset_id"], created=main.time.time())
    assert incoming().status_code == 503
    path = sync(2)
    result = incoming()
    assert result.is_success, result.text
    for i, record in enumerate(records):
        assert (record["dataset_id"] in main.datasets) == (i != 2)
    assert client.get(path).content == csv_bytes(2)


def test_abandoned_staged_imports_do_not_block_later_uploads(client):
    for n in range(12):
        stage_csv(client, str(uuid4()), n)
    assert client.get("/api/archive").json()["conversations"] == []
    owner = str(uuid4())
    saved = upload(client, owner, 12)
    assert saved.is_success, saved.text
    assert len(main.datasets) <= 12
    row, = client.get("/api/archive/csv-inventory").json()["conversations"]
    assert row["id"] == owner
    assert row["files"][0]["sha256"] == saved.json()["sha256"]


@pytest.mark.parametrize("failure", ["quota", "commit"])
def test_rejected_upload_keeps_previous_cache_and_archive(client, monkeypatch, failure):
    owner = str(uuid4())
    ids = [upload(client, owner, n).json()["dataset_id"] for n in (1, 2)]
    url = "/api/archive/conversations/" + owner
    original = client.get(url).json()
    commit_attempted = Event()
    connect = archive.store.connect

    # Reject SQLite's actual COMMIT, after the file and metadata have been written.
    def deny_commit(action, operation, *_):
        if action == sqlite3.SQLITE_TRANSACTION and operation == "COMMIT":
            commit_attempted.set()
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    @contextmanager
    def failing_connection():
        with connect() as db:
            db.set_authorizer(deny_commit)
            yield db

    with monkeypatch.context() as patch:
        if failure == "quota":
            patch.setenv("ARCHIVE_MAX_BYTES", str(2 * len(csv_bytes(1))))
        else:
            patch.setattr(archive.store, "connect", failing_connection)
        result = upload(client, owner, 3, keep=ids[1])
    if failure == "quota":
        assert result.status_code == 507
    else:
        assert commit_attempted.is_set() and 500 <= result.status_code < 600
    assert client.get(url).json() == original
    assert list(main.datasets) == ids
    for value, identifier in enumerate(ids, 1):
        assert client.get(f"/api/datasets/{identifier}/csv", headers={"X-Session-ID": owner}).content == csv_bytes(value)


@contextmanager
def paused_parse(monkeypatch, operation, *args, **kwargs):
    """Pause after reading the input bytes, allowing a second API request to finish."""
    entered, resume = Event(), Event()
    original = main.read_csv

    def blocked(*params):
        entered.set()
        assert resume.wait(timeout=15)
        return original(*params)

    monkeypatch.setattr(main, "read_csv", blocked)
    with ThreadPoolExecutor(max_workers=1) as executor:
        pending = executor.submit(operation, *args, **kwargs)
        try:
            assert entered.wait(timeout=15)
            yield pending
        finally:
            resume.set()


@pytest.mark.parametrize("change", ["delete", "clear"])
@pytest.mark.parametrize("mode", ["copy", "borrow", "reference"])
def test_import_rechecks_source_after_parsing(client, monkeypatch, change, mode):
    source, target = str(uuid4()), str(uuid4())
    record = upload(client, source, 1).json()
    url = "/api/archive/conversations/" + source

    def restore():
        if mode == "copy":
            return copy_csv(client, source, target, record)
        return client.post("/api/datasets/from-archive", headers={"X-Session-ID": target},
                           params={"reference": mode == "reference"},
                           json={"conversation_id": source, "epoch": 0, "sha256": record["sha256"],
                                 "filename": record["filename"]})

    with paused_parse(monkeypatch, restore) as pending:
        if change == "delete":
            assert client.delete(url).is_success
        else:
            assert client.post(url, json={"id": source, "updated": 1, "file_epoch": 1}).is_success
            # The same content in the next generation is not the original upload.
            assert client.post(f"{url}/files/{record['sha256']}?epoch=1",
                               files={"file": ("input.csv", csv_bytes(1))}).is_success
    assert pending.result().status_code in (409, 410)
    assert client.get("/api/archive/conversations/" + target).status_code == 404
    assert not any(item["owner"] == target for item in main.datasets.values())


def test_fit_started_during_upload_protects_cached_input(client, monkeypatch):
    owner = str(uuid4())
    first, second = [upload(client, owner, n).json() for n in (1, 2)]
    url = "/api/archive/conversations/" + owner
    original = client.get(url).json()
    # Queue the job through the normal API, without running a training process.
    monkeypatch.setattr(main, "pool", SimpleNamespace(submit=lambda task: None))
    with paused_parse(monkeypatch, upload, client, owner, 3, keep=second["dataset_id"]) as pending:
        job = client.post("/api/identify", headers={"X-Session-ID": owner},
                          json={"dataset_id": first["dataset_id"], "mapping": first["suggested_mapping"],
                                "options": {"method": "weighted_integral"}})
        assert job.status_code == 202, job.text
    assert pending.result().status_code == 409
    assert list(main.datasets) == [first["dataset_id"], second["dataset_id"]]
    assert client.get(url).json() == original


def test_long_csv_name_survives_archive_import(client):
    source, target = str(uuid4()), str(uuid4())
    uploaded = upload(client, source, 1, name="x" * 150 + ".csv")
    assert uploaded.is_success
    main.datasets.clear()
    row, = client.get("/api/archive/csv-inventory").json()["conversations"]
    wave, = row["uploads"]
    assert wave["filename"].lower().endswith(".csv")
    restored = copy_csv(client, source, target, wave)
    assert restored.is_success, restored.text
    assert restored.json()["sha256"] == uploaded.json()["sha256"]


def test_legacy_truncated_name_restores_without_reupload(client):
    source, target = str(uuid4()), str(uuid4())
    url = "/api/archive/conversations/" + source
    raw = csv_bytes(1)
    sha = hashlib.sha256(raw).hexdigest()
    # Old records truncated the entire filename at 150 characters, losing .csv.
    name = "x" * 150
    wave = dict(id=str(uuid4()), device="bench", created=123, filename=name, sha256=sha)
    metadata = {"id": source, "updated": 123, "device_catalog": {"names": ["bench"], "waves": [wave]}}
    assert client.post(url, json=metadata).is_success
    assert client.post(f"{url}/files/{sha}?epoch=0", files={"file": (name, raw)}).is_success
    restored = copy_csv(client, source, target, wave)
    assert restored.is_success, restored.text
    assert restored.json()["filename"].lower().endswith(".csv")
    assert client.get(f"/api/archive/conversations/{target}/files/{sha}?epoch=0").content == raw


@pytest.mark.parametrize("change", ["delete", "clear", "other_archive"])
@pytest.mark.parametrize("temporary_copy", [False, True], ids=["direct", "via-temporary-copy"])
def test_analysis_copy_cannot_publish_stale_or_foreign_bytes(client, monkeypatch, change, temporary_copy):
    owner = str(uuid4())
    headers = {"X-Session-ID": owner}
    source = upload(client, owner, 1).json()
    monkeypatch.setattr(main, "pool", SimpleNamespace(submit=lambda task: None))
    job = client.post("/api/identify", headers=headers,
                      json={"dataset_id": source["dataset_id"], "mapping": source["suggested_mapping"],
                            "options": {"method": "weighted_integral"}}).json()["job_id"]
    main.jobs[job].update(status="complete", result={"parameters": {"L_H": 1e-4}})
    if temporary_copy:
        # A result can move to another conversation without requesting a durable copy.
        temporary = client.post(f"/api/jobs/{job}/analysis-copy", headers=headers)
        assert temporary.is_success, temporary.text
        job = temporary.json()["job_id"]
        headers["X-Session-ID"] = temporary.json()["session_id"]
        assert client.get("/api/archive/conversations/" + headers["X-Session-ID"]).status_code == 404
    original_datasets, original_jobs = list(main.datasets), list(main.jobs)
    # A separate tab changes the archive while the original process cache survives.
    path = "/api/archive/conversations/" + owner
    if change == "delete":
        assert client.delete(path).is_success
    elif change == "clear":
        assert client.post(path, json={"id": owner, "updated": 1, "file_epoch": 1}).is_success
    else:
        headers["X-Archive-Key"] = "b" * 64
    inventory = "/api/archive/csv-inventory"
    before = client.get(inventory, headers=headers).json()
    result = client.post(f"/api/jobs/{job}/analysis-copy", headers=headers, json={"device": "bench"})
    assert result.status_code in (403, 404, 409, 410)
    assert client.get(inventory, headers=headers).json() == before
    assert list(main.datasets) == original_datasets
    assert list(main.jobs) == original_jobs


def test_reference_import_at_capacity_keeps_the_current_waveform(client):
    owner, reference_owner = str(uuid4()), str(uuid4())
    primary = upload(client, owner, 1).json()
    reference = upload(client, reference_owner, 2).json()
    for n in range(3, 13):
        assert upload(client, str(uuid4()), n).is_success
    assert len(main.datasets) == 12
    # The oldest entry is the primary waveform of the chat requesting a reference.
    headers = {"X-Session-ID": owner}
    result = client.post("/api/datasets/from-archive?reference=true", headers=headers,
                         json={"conversation_id": reference_owner, "epoch": 0,
                               "sha256": reference["sha256"], "filename": reference["filename"]})
    assert result.is_success, result.text
    assert main.datasets[result.json()["dataset_id"]]["reference"]
    assert len(main.datasets) == 12
    assert client.get(f"/api/datasets/{primary['dataset_id']}/csv", headers=headers).content == csv_bytes(1)
