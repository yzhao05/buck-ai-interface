import hashlib
import uuid

import pytest
from fastapi.testclient import TestClient

from backend import archive, main


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(archive,"store",archive.ArchiveStore(tmp_path))
    monkeypatch.setattr(main,"TOKEN","archive-test-access-token")
    c=TestClient(main.app)
    c.headers.update({"Authorization":"Bearer archive-test-access-token","X-Archive-Key":"a"*64})
    return c


def record():
    return {"id":str(uuid.uuid4()),"updated":100,"meta_updated":100,"file_epoch":0,"draft":"draft","fields":{"vin":"28"},
            "messages":[{"id":"one","created":100,"role":"user","content":"hello"}],"attachment":None}


def test_workspace_closure_survives_stale_catalog_until_explicit_reopen(client):
    data = record()
    url = "/api/archive/conversations/" + data["id"]

    def save(visibility):
        catalog = {"names": ["bench"], "visibility": visibility}
        return client.post(url, json=dict(data, device_catalog=catalog)).json()["record"]["device_catalog"]

    closed = {"bench": {"updated": 10, "closed": True}}
    assert save(closed)["visibility"] == closed
    assert save({})["visibility"] == closed
    assert save({"bench": {"updated": 10, "closed": False}})["visibility"] == closed
    opened = {"bench": {"updated": 11, "closed": False}, "": {"updated": 12, "closed": True}}
    assert save(opened)["visibility"] == opened
    assert save(closed)["visibility"] == opened


def test_device_baseline_is_complete_private_and_versioned(client):
    url = "/api/archive/device-baseline"
    device = {"device": "Bench A"}
    values = dict(L_uH=82.123456789, rL_ohm=.31, Cw_pF=39, C_uF=470,
                  rC_ohm=.18, ESL_nH=18, Ron_ohm=0)
    update = {"revision": 0, "parameters": values}
    for invalid in [dict(values, L_uH=0), dict(values, C_uF=0), dict(values, Cw_pF=-1),
                    {k:v for k,v in values.items() if k != "ESL_nH"}]:
        assert client.post(url, params=device, json=dict(update, parameters=invalid)).status_code == 422
    assert client.post(url, params=device, json=update).json() == dict(update, revision=1)
    assert client.post(url, params=device, json=update).status_code == 409
    assert client.get(url, params=device).json()["parameters"] == values
    assert client.get(url).json()["parameters"] is None
    assert client.get(url, params=device, headers={"X-Archive-Key":"b"*64}).json()["parameters"] is None
    revised = dict(values, C_uF=473.25)
    assert client.post(url, params=device, json={"revision":1,"parameters":revised}).json() == {"revision":2,"parameters":revised}


def test_baseline_json_transport_shares_records_and_revision_guard(client):
    read, save = "/api/archive/baselines/read", "/api/archive/baselines/save"
    original = "/api/archive/device-baseline"
    device = {"device": "maintainance & 测试"}
    values = dict(L_uH=82, rL_ohm=.31, Cw_pF=39, C_uF=470, rC_ohm=.18, ESL_nH=18, Ron_ohm=0)
    update = dict(device, revision=0, parameters=values)
    assert client.post(read, json={}).status_code == 422
    assert client.post(read, json=device, headers={"X-Archive-Key": "bad"}).status_code == 400
    assert client.post(save, json=update).json() == dict(revision=1, parameters=values)
    assert client.post(save, json=update).status_code == 409
    assert client.get(original, params=device).json()["parameters"] == values
    assert client.get(original).json()["parameters"] is None
    assert client.post(read, json=device, headers={"X-Archive-Key": "b"*64}).json()["parameters"] is None
    revised = dict(values, C_uF=473.25)
    response = client.post(original, params=device, json=dict(revision=1, parameters=revised))
    assert client.post(read, json=device).json() == response.json() == dict(revision=2, parameters=revised)


def test_csv_inventory_tracks_uploads_without_results_and_respects_clear(client):
    url = "/api/archive/csv-inventory"
    record_data = record()
    conversation = "/api/archive/conversations/" + record_data["id"]
    raw = b"time,iL,vo\n0,1,2\n"
    sha = hashlib.sha256(raw).hexdigest()
    wave = dict(id=str(uuid.uuid4()), device="pann", epoch=0, sha256=sha,
                filename="MOSOpen.csv", created=101, mapping=None)
    record_data["device_catalog"] = {"waves": [wave]}
    assert client.post(conversation, json=record_data).status_code == 200
    assert client.post(conversation+"/files/"+sha+"?epoch=0", files={"file":("MOSOpen.csv", raw)}).status_code == 200
    row, = client.get(url).json()["conversations"]
    assert row["files"] == [{"filename":"MOSOpen.csv", "sha256":sha}]
    assert row["uploads"] == [{k:v for k,v in wave.items() if k not in {"id","mapping"}}]
    assert "messages" not in row
    assert client.get(url, headers={"X-Archive-Key":"b"*64}).json()["conversations"] == []
    assert client.post(conversation, json=dict(record_data,file_epoch=1)).status_code == 200
    row, = client.get(url).json()["conversations"]
    assert row["file_epoch"] == 1 and row["files"] == row["uploads"] == []
    client.delete(conversation)
    assert client.get(url).json()["conversations"][0]["deleted"]


def test_workspace_inventory_and_archive_reads(client, monkeypatch):
    import json
    # Reopening an archive allocates real slots in the shared, bounded CSV cache.
    monkeypatch.setattr(main, "datasets", main.OrderedDict())
    source = record()
    path = "/api/archive/conversations/"+source["id"]
    assert client.post(path, json=source).is_success
    owner = archive.owner("a"*64)
    def upload(device, name, value):
        raw = b"time,iL,vo\n" + b"".join(f"{i},{value},12\n".encode() for i in range(50))
        sha = hashlib.sha256(raw).hexdigest()
        archive.store.save_file(owner,source["id"],0,sha,name,raw,device=device)
        return sha
    sha = upload("A","A.csv",1)
    upload("B","alias.csv",1)
    only_b = upload("B","A.csv",2)
    upload("","default.csv",3)
    for device, expected in [("A",["A.csv"]),("B",["A.csv","alias.csv"]),("",["default.csv"]),("C",[])]:
        row, = client.get("/api/archive/csv-inventory",params={"device":device}).json()["conversations"]
        for key in ["files","uploads"]:
            assert sorted(item["filename"] for item in row[key]) == expected
    client.headers["X-Session-ID"] = str(uuid.uuid4())
    mapping = archive.Mapping(time="time",current="iL",voltage="vo").model_dump_json()
    for device, expected in [("A",200),("C",404),("",404)]:
        ref = dict(conversation_id=source["id"],epoch=0,sha256=sha,filename="A.csv",source_device=device)
        assert client.post("/api/comparisons/waveform",data=dict(mapping=mapping,source=json.dumps(ref))).status_code == expected
        assert client.post("/api/datasets/from-archive",json=ref).status_code == expected
    assert client.post("/api/datasets/from-archive",json=dict(ref,source_device="A",copy_epoch=0,device="B")).status_code == 422
    # Older clients omit source_device, but they still specify the target on copy.
    legacy = dict(conversation_id=source["id"], epoch=0, sha256=only_b, filename="A.csv", copy_epoch=0)
    assert client.post("/api/datasets/from-archive", json=dict(legacy,device="A")).status_code == 404
    assert client.post("/api/datasets/from-archive", json=dict(legacy,device="B")).is_success


def test_incremental_versions_cover_metadata_files_and_tombstones(client):
    r=record();url='/api/archive/conversations/'+r['id']
    headers={'X-Archive-Protocol':'2'}
    first=client.post(url+'?verify=false',json=r).json()
    token=first['revision']
    index=client.get('/api/archive',headers=headers).json()['conversations'][0]
    assert index['revision']==token and index['updated']==100
    assert client.post(url+'?verify=false',json=r).json()['revision']==token
    # Same timestamp, changed contents still changes the token.
    changed={**r,'messages':r['messages']+[{'id':'two','created':100,'role':'assistant','content':'new'}]}
    second=client.post(url+'?verify=false',json=changed).json()['revision']
    assert second!=token
    raw=b't,i,v\n0,1,2\n';sha=hashlib.sha256(raw).hexdigest()
    assert client.post(url+'/files/'+sha+'?epoch=0',files={'file':('test.csv',raw)}).status_code==200
    third=client.get('/api/archive',headers=headers).json()['conversations'][0]['revision']
    assert third!=second
    fast=client.get(url+'?verify=false').json()
    assert fast['files'][0]['verified'] is False
    assert client.get(url+'?verify=true').json()['files'][0]['verified'] is True
    client.delete(url)
    deleted=client.get('/api/archive',headers=headers).json()['conversations'][0]
    assert deleted['deleted'] and deleted['revision']!=third
    assert client.post(url,json=r).json()['deleted'] is True


def test_fast_manifest_does_not_read_csv_bytes():
    class MetadataOnly:
        def execute(self, sql, args):
            return [{'rowid':1,'sha':'a'*64,'filename':'large.csv','size':10000000}]
        def blobopen(self, *args, **kwargs):
            pytest.fail('Incremental metadata reads must not read CSV bytes')
    rows=archive.ArchiveStore._manifest(MetadataOnly(),'owner','id',0,verify=False)
    assert rows[0]['size']==10000000 and rows[0]['verified'] is False


def test_incremental_protocol_allowed_for_separate_frontend(client):
    response=client.options('/api/archive',headers={'Origin':main.origins[0],
        'Access-Control-Request-Method':'GET',
        'Access-Control-Request-Headers':'X-Archive-Key,X-Archive-Protocol,X-Session-ID'})
    assert response.status_code==200
    assert 'x-archive-protocol' in response.headers['access-control-allow-headers'].lower()


def test_version_migration_keeps_legacy_archive(tmp_path):
    import json
    import sqlite3
    r=record()
    with sqlite3.connect(tmp_path/'archive.sqlite3') as db:
        db.execute('CREATE TABLE conversations (owner TEXT,id TEXT,deleted INTEGER,payload TEXT,PRIMARY KEY(owner,id))')
        db.execute('INSERT INTO conversations VALUES(?,?,0,?)',('owner',r['id'],json.dumps(r)))
    store=archive.ArchiveStore(tmp_path)
    token=store.index('owner',versions=True)[0]['revision']
    assert token and store.get('owner',r['id'])['record']==r
    assert archive.ArchiveStore(tmp_path).index('owner',versions=True)[0]['revision']==token


def test_private_sync_merge_persistence_and_tombstones(client):
    r=record();url="/api/archive/conversations/"+r["id"]
    assert client.post(url,json=r).status_code==200
    assert client.get(url).headers["cache-control"]=="no-store"
    assert client.get("/api/archive",headers={"X-Archive-Key":"b"*64}).json()["conversations"]==[]
    assert client.get(url,headers={"X-Archive-Key":"b"*64}).status_code==404
    assert client.get(url,headers={"Authorization":"Bearer wrong"}).status_code==401
    assert client.get(url,headers={"X-Archive-Key":"bad"}).status_code==400
    newer={**r,"meta_updated":200,"draft":"new draft","messages":[{"id":"two","created":200,"role":"assistant","content":"answer"}]}
    assert client.post(url,json=newer).status_code==200
    merged=client.post(url,json=r).json()["record"]
    assert merged["draft"]=="new draft" and len(merged["messages"])==2
    # A fresh store object (process restart) reads the same on-disk data.
    owner=hashlib.sha256(("a"*64).encode()).hexdigest()
    assert archive.ArchiveStore(archive.store.directory).get(owner,r["id"])["record"]==merged
    assert client.delete(url).status_code==200
    assert client.post(url,json=newer).json()["deleted"] is True
    assert client.get("/api/archive").json()["conversations"]==[{"id":r["id"],"deleted":True}]


def test_devices_keep_immutable_measurement_membership_and_respect_csv_generation(client):
    from uuid import uuid4
    r = record()
    url = "/api/archive/conversations/" + r["id"]
    dataset = {"filename": "wave.csv", "sha256": "f"*64, "created": 1, "epoch": 0,
               "mapping": {"time":"t","current":"il","voltage":"vo"}}
    jobs = [str(uuid4()),str(uuid4())]
    for device, job in zip(["Bench A","Bench B"], jobs):
        wave = {**dataset, "id":str(uuid4()),"device":device}
        written = client.post(url,json={**r,"device_catalog":{"names":[device],"waves":[wave],"jobs":{job:device}}})
        assert written.status_code == 200, written.text
    # A legacy client updating a conversation cannot discard newer device associations.
    recovered = client.post(url,json={**r,"meta_updated":300}).json()["record"]["device_catalog"]
    assert recovered["names"]==["Bench A","Bench B"]
    assert {w["device"] for w in recovered["waves"]}=={"Bench A","Bench B"}
    assert recovered["jobs"]==dict(zip(jobs,["Bench A","Bench B"]))
    stale_wave = {**wave, "device":"Bench A"}
    stale = {"names":["Bench A"],"waves":[stale_wave],"jobs":{jobs[1]:"Bench A"}}
    after_stale = client.post(url,json={**r,"device_catalog":stale}).json()["record"]["device_catalog"]
    assert after_stale == recovered
    reset = client.post(url,json={**r,"meta_updated":400,"file_epoch":3}).json()["record"]["device_catalog"]
    assert reset["waves"]==[] and reset["jobs"]==recovered["jobs"]


def test_file_integrity_clear_generation_and_missing_replica(client):
    r=record();url="/api/archive/conversations/"+r["id"]
    client.post(url,json=r)
    raw=b"time,current,voltage\r\n0,1,12\r\n";sha=hashlib.sha256(raw).hexdigest()
    file_url=url+"/files/"+sha
    generation_url=url+"/file-generation"
    assert client.get(generation_url).json()=={"epoch":0,"deleted":False}
    assert client.get(generation_url,headers={"X-Archive-Key":"b"*64}).status_code==404
    assert client.post(file_url+"?epoch=0",files={"file":("test.csv",raw)}).status_code==200
    assert client.get(file_url).content==raw
    assert client.get(file_url+"?epoch=0").content==raw
    import gzip
    compressed = ("test.csv", gzip.compress(raw), "application/vnd.buck.csv+gzip")
    assert client.post(file_url+"?epoch=0", files={"file":compressed}).status_code == 200
    assert client.get(file_url).content == raw
    assert client.get(file_url,headers={"X-Archive-Key":"b"*64}).status_code==404
    assert client.post(file_url+"?epoch=0",files={"file":("test.csv",b"bad")}).status_code==422
    owner=hashlib.sha256(("a"*64).encode()).hexdigest()
    # Simulate corruption; manifest exposes invalid bytes so a valid browser copy can repair it.
    with archive.store.connect() as db: db.execute("UPDATE files SET raw=? WHERE owner=?",(b"bad",owner))
    assert client.get(url).json()["files"][0]["valid"] is False
    assert client.get(file_url).status_code==409
    assert client.post(file_url+"?epoch=0",files={"file":("test.csv",raw)}).status_code==200
    assert client.get(file_url).content==raw
    # Clear CSV wins over a stale browser upload. Re-upload requires the new epoch.
    client.post(url,json={**r,"file_epoch":300,"meta_updated":300})
    assert client.get(file_url).status_code==404
    assert client.post(file_url+"?epoch=0",files={"file":("test.csv",raw)}).status_code==409
    assert client.post(url,json=r).json()["record"]["file_epoch"]==300
    assert client.post(file_url+"?epoch=300",files={"file":("test.csv",raw)}).status_code==200
    assert client.get(file_url+"?epoch=0").status_code==410
    assert client.get(file_url+"?epoch=300").content==raw
    client.delete(url)
    assert client.get(generation_url).json()["deleted"]
    assert client.get(file_url+"?epoch=300").status_code==410
    assert client.get(file_url).status_code==404


def test_upload_persists_all_device_files_without_browser_sync(client, monkeypatch):
    import gzip
    monkeypatch.setattr(main, "datasets", main.OrderedDict())
    assert client.get("/api/health").json()["archive_csv_upload"]
    session = str(uuid.uuid4())
    headers = {"X-Session-ID": session}
    form = {"archive_epoch": "0", "archive_device": "台架 A"}
    files = {}
    for n in range(4):
        raw = b"time,iL,vo\r\n" + b"".join(f"{i},{n},12\r\n".encode() for i in range(50))
        name, sha = f"wave-{n}.csv", hashlib.sha256(raw).hexdigest()
        files[sha] = raw
        reply = client.post("/api/datasets", headers=headers, data=form,
                            files={"file": (name, gzip.compress(raw), "application/vnd.buck.csv+gzip")})
        assert reply.status_code == 200, reply.text
        assert reply.json()["archived_wave"]["sha256"] == sha
    assert len(main.datasets) == 2
    # No metadata POST, no separate file transfer, no remaining process cache.
    main.datasets.clear()
    monkeypatch.setattr(archive, "store", archive.ArchiveStore(archive.store.directory))
    inventory = "/api/archive/csv-inventory"
    assert not client.get(inventory, headers={"X-Archive-Key":"b"*64}).json()["conversations"]
    row, = client.get(inventory).json()["conversations"]
    assert row["id"] == session
    assert {w["sha256"] for w in row["uploads"] if w["device"] == "台架 A"} == set(files)
    assert {w["sha256"] for w in row["files"]} == set(files)
    target = {"X-Session-ID": str(uuid.uuid4())}
    for wave in row["uploads"]:
        body = dict(conversation_id=session, epoch=0, filename=wave["filename"], sha256=wave["sha256"])
        response = client.post("/api/datasets/from-archive", json=body, headers=target)
        dataset = response.json()
        assert client.get(f"/api/datasets/{dataset['dataset_id']}/csv", headers=target).content == files[wave["sha256"]]
    ref = client.post("/api/datasets/from-archive?reference=true", json=body, headers=target).json()
    assert main.datasets[ref["dataset_id"]]["reference"]
    assert len(client.get(inventory).json()["conversations"]) == 1


def test_reopen_across_many_chats_reuses_only_same_vault_cache(client, monkeypatch):
    monkeypatch.setattr(main, "datasets", main.OrderedDict())
    monkeypatch.setattr(main, "jobs", main.OrderedDict())
    raw = b"time,iL,vo\n" + b"0,1,12\n" * 40
    def upload(key):
        session = str(uuid.uuid4())
        result = client.post("/api/datasets", data={"archive_epoch":"0"}, files={"file":("wave.csv", raw)},
                             headers={"X-Session-ID":session, "X-Archive-Key":key*64})
        return session, result.json()["dataset_id"]
    _, other = upload("b")
    _, pinned = upload("a")
    main.jobs["busy"] = {"status":"running", "dataset_id":pinned, "created":main.datasets[pinned]["created"]}
    source, cached = upload("a")
    body = dict(conversation_id=source, epoch=0, filename="wave.csv", sha256=hashlib.sha256(raw).hexdigest())
    for _ in range(14):
        response = client.post("/api/datasets/from-archive", json=body, headers={"X-Session-ID":str(uuid.uuid4())})
        assert response.status_code == 200
    assert len(main.datasets) == 12
    assert other in main.datasets and pinned in main.datasets and cached not in main.datasets
    assert client.get(f"/api/archive/conversations/{source}/files/{body['sha256']}").content == raw


def test_direct_upload_respects_quota_clear_delete_and_invalid_key(client, monkeypatch):
    monkeypatch.setattr(main, "datasets", main.OrderedDict())
    session = str(uuid.uuid4())
    path = "/api/archive/conversations/" + session
    raw = b"time,iL,vo\n" + b"0,1,12\n" * 40
    def send(epoch=0, **headers):
        return client.post("/api/datasets", headers={"X-Session-ID":session, **headers},
                           data={"archive_epoch":str(epoch)}, files={"file":("wave.csv", raw)})
    assert send(**{"X-Archive-Key":"bad"}).status_code == 400
    monkeypatch.setenv("ARCHIVE_MAX_BYTES", str(len(raw)-1))
    assert send().status_code == 507
    assert not main.datasets and client.get(path).status_code == 404
    monkeypatch.setenv("ARCHIVE_MAX_BYTES", str(len(raw)))
    assert send().is_success and send().is_success
    saved = client.get(path).json()
    assert len(saved["files"]) == len(saved["record"]["device_catalog"]["waves"]) == 1
    assert client.post(path, json=dict(saved["record"],file_epoch=10)).is_success
    assert send().status_code == 409
    assert not client.get(path).json()["files"]
    assert send(10).is_success
    client.delete(path)
    assert send(10).status_code == 409
    assert client.get(path).json()["deleted"]


def test_comparison_reads_owned_archive_without_restoring_dataset(client):
    assert client.get("/api/health").json()["archive_comparison"]
    source, viewer = record(), record()
    url = "/api/archive/conversations/" + source["id"]
    assert client.post(url, json=source).is_success
    raw = b"time,iL,vo\n" + b"".join(f"{i},1,12\n".encode() for i in range(50))
    sha = hashlib.sha256(raw).hexdigest()
    assert client.post(url+"/files/"+sha+"?epoch=0", files={"file":("test.csv", raw)}).is_success
    ref = dict(conversation_id=source["id"], epoch=0, sha256=sha, filename="test.csv")
    client.headers["X-Session-ID"] = viewer["id"]
    endpoint = "/api/comparisons/waveform"
    mapping = archive.Mapping(time="time", current="iL", voltage="vo").model_dump_json()
    import json
    data = {"mapping":mapping, "source":json.dumps(ref)}
    result = client.post(endpoint, data=data)
    assert result.is_success and result.json()["rows"] == 50
    assert not any(entry["owner"] == viewer["id"] for entry in main.datasets.values())
    assert client.get("/api/archive/conversations/"+viewer["id"]).status_code == 404
    assert client.post(endpoint, data=data, headers={"X-Archive-Key":"b"*64}).status_code == 404
    assert client.post(endpoint, data=data, headers={"X-Archive-Key":""}).status_code == 400
    assert client.post(endpoint, data=data, files={"file":("test.csv",raw)}).status_code == 422
    assert client.post(endpoint, data={"mapping":mapping}).status_code == 422
    for change, status in [({"epoch":1},404), ({"sha256":"f"*64},404), ({"copy_epoch":0},422)]:
        assert client.post(endpoint, data=dict(data,source=json.dumps(dict(ref,**change)))).status_code == status
    assert client.delete(url).is_success
    assert client.post(endpoint, data=data).status_code == 410


def test_import_archived_dataset_and_copy_to_fresh_chat(client, monkeypatch):
    assert client.get("/api/health").json()["archive_dataset_import"]
    monkeypatch.setattr(main, "datasets", main.OrderedDict())
    source, dest = record(), record()
    urls = ["/api/archive/conversations/" + r["id"] for r in (source, dest)]
    assert client.post(urls[0], json=source).is_success
    raw = b"time,iL,vo\n" + b"".join(f"{i},1,12\n".encode() for i in range(50))
    sha = hashlib.sha256(raw).hexdigest()
    path = "/files/" + sha + "?epoch=0"
    assert client.post(urls[0]+path, files={"file": ("test.csv", raw)}).is_success
    endpoint = "/api/datasets/from-archive"
    headers = {"X-Session-ID": dest["id"]}
    body = dict(conversation_id=source["id"], epoch=0, sha256=sha, filename="test.csv")
    # Restoring a device waveform references its source without duplicating it.
    dataset = client.post(endpoint, headers=headers, json=body).json()
    assert dataset["sha256"] == sha and dataset["rows"] == 50
    download = "/api/datasets/" + dataset["dataset_id"] + "/csv"
    assert client.get(download, headers=headers).content == raw
    assert client.get(download, headers={"X-Session-ID": source["id"]}).status_code == 404
    assert client.get(urls[1]+path).status_code == 404
    # A library selection retains an independent copy even before the first sync.
    assert client.post(endpoint, headers=headers, json=dict(body, copy_epoch=0)).is_success
    assert client.post(urls[1], json=dest).json()["record"]["draft"] == dest["draft"]
    assert client.delete(urls[0]).is_success
    assert client.get(urls[1]+path).content == raw
    assert client.post(endpoint, headers=headers, json=body).status_code == 410


def test_archived_dataset_guards(client, monkeypatch):
    monkeypatch.setattr(main, "datasets", main.OrderedDict())
    source, dest = record(), record()
    url = "/api/archive/conversations/" + source["id"]
    target = "/api/archive/conversations/" + dest["id"]
    client.post(url, json=source)
    raw = b"time,iL,vo\n" + b"0,1,12\n" * 40
    sha = hashlib.sha256(raw).hexdigest()
    client.post(url+"/files/"+sha+"?epoch=0", files={"file": ("test.csv", raw)})
    headers = {"X-Session-ID": dest["id"]}
    body = dict(conversation_id=source["id"], epoch=0, sha256=sha, filename="test.csv", copy_epoch=0)
    endpoint = "/api/datasets/from-archive"
    assert client.post(endpoint, headers={**headers,"X-Archive-Key":"b"*64}, json=body).status_code == 404
    assert client.post(endpoint, headers=headers, json=dict(body, epoch=1)).status_code == 404
    assert client.post(endpoint, headers=headers, json=dict(body, sha256="bad")).status_code == 422
    client.post(target, json=dict(dest, file_epoch=1))
    assert client.post(endpoint, headers=headers, json=body).status_code == 409
    client.delete(target)
    assert client.post(endpoint, headers=headers, json=dict(body, copy_epoch=1)).status_code == 409
    assert client.get(target).json()["deleted"]
    with archive.store.connect() as db:
        db.execute("UPDATE files SET raw=? WHERE sha=?", (b"corrupt",sha))
    assert client.post(endpoint, headers=headers, json=dict(body, copy_epoch=None)).status_code == 409
    client.post(url, json=dict(source, file_epoch=1))
    assert client.post(endpoint, headers=headers, json=body).status_code == 410
    assert not main.datasets


def test_studio_without_persistent_disk_is_reported(client, monkeypatch):
    monkeypatch.delenv("RENDER",raising=False)
    monkeypatch.setenv("APP_ENV","production")
    monkeypatch.delenv("ARCHIVE_DIR",raising=False)
    health=client.get("/api/health").json()
    assert health["archive_enabled"] is True
    assert health["archive_persistent"] is False


def test_archive_uses_closest_mount_including_bind_mounts(tmp_path):
    from backend.deployment import archive_on_volume
    volume = tmp_path / 'space with gaps'
    mounts = tmp_path / 'mountinfo'
    point = volume.as_posix().replace(' ', r'\040')
    root = '1 0 8:1 / / rw - ext4 disk rw\n'
    bind = f'2 1 8:1 /studio {point} rw - ext4 disk rw\n'
    mounts.write_text(root + bind + f'3 2 0:2 / {point}/cache rw - tmpfs tmpfs rw\n',encoding='utf-8')
    assert archive_on_volume(volume / 'archive', mounts)
    assert not archive_on_volume(volume / 'cache' / 'archive', mounts)
    assert not archive_on_volume(tmp_path / 'other', mounts)


def test_device_manual_limits_are_validated_and_isolated(client):
    url = "/api/archive/device-baseline"
    entries = client.get("/api/archive/baseline-manuals").json()
    assert "08" in {x["id"] for x in entries["L"]}
    assert "02" in {x["id"] for x in entries["C"]}
    values = dict(L_uH=82, rL_ohm=.31, Cw_pF=39, C_uF=470, rC_ohm=.18, ESL_nH=18, Ron_ohm=.052)
    c = dict(manual_id="02", decrease_pct=25, increase_pct=25, basis="fra_standard", esr_increase_pct=100)
    l = dict(manual_id="08", decrease_pct=15, increase_pct=20, basis="engineering")
    update = dict(parameters=values, revision=0, manuals=dict(L=l, C=c))
    for rules in [dict(L=c), dict(C=l), dict(C=dict(c, increase_pct=20)), dict(L=dict(l, part_id="other")),
                  dict(L=dict(l, decrease_pct=0)), dict(C=dict(c, esr_increase_pct=-1)), dict(R=l)]:
        assert client.post(url, json=dict(update, manuals=rules)).status_code == 422
    assert client.post(url, json=update).json() == dict(update, revision=1)
    assert client.get(url, params={"device":"other"}).json()["parameters"] is None
    assert client.get(url).json()["manuals"] == update["manuals"]
    # A caller updating only the seven parameters must not erase the manual selection.
    assert client.post("/api/archive/baselines/save", json=dict(device="", parameters=values, revision=1)).json()["manuals"] == update["manuals"]
    assert client.post(url, json=dict(parameters=values, revision=2, manuals={})).json() == dict(parameters=values, revision=3)
