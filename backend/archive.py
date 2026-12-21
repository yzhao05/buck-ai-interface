"""Private, non-expiring conversation/CSV replicas. Recovery keys are never stored.

SQLite transactions merge immutable message IDs, latest metadata and permanent
conversation tombstones. File generations prevent stale clients undoing Clear CSV.
"""
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Literal, NamedTuple
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Header, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import Field

from .csv_upload import read_csv_upload
from .comparison import BaselineParameters
from .baseline_manuals import ManualLimits, catalogue, checked_limits
from .data import MAX_BYTES
from .memory_usage import log_memory
from .schemas import Mapping, StrictModel, SavedExperiment
from .vision import ChatImage


class SavedMessage(StrictModel):
    id: str = Field(min_length=1, max_length=120)
    created: int = Field(ge=0, le=9007199254740991)
    role: Literal["user", "assistant"]
    content: str = Field(max_length=100000)
    mode: str = Field(default="", max_length=200)
    response: dict | None = None
    images: list[ChatImage] = Field(default_factory=list, max_length=3)


DeviceName = Annotated[str, Field(max_length=100)]


class CsvSource(NamedTuple):
    conversation_id: str
    epoch: int
    browser_backup: bool = False


class DeviceWave(StrictModel):
    id: UUID
    created: int = Field(ge=0, le=9007199254740991)
    epoch: int = Field(default=0, ge=0, le=9007199254740991)
    device: DeviceName = ""
    filename: str = Field(max_length=500)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    mapping: Mapping | None = None


class WorkspaceVisibility(StrictModel):
    updated: int = Field(ge=0, le=9007199254740991)
    closed: bool


class DeviceCatalog(StrictModel):
    visibility: dict[DeviceName, WorkspaceVisibility] = Field(default_factory=dict)
    names: list[DeviceName] = Field(default_factory=list)
    waves: list[DeviceWave] = Field(default_factory=list)
    jobs: dict[str, DeviceName] = Field(default_factory=dict)


class BaselineUpdate(StrictModel):
    revision: int = Field(ge=0)
    parameters: BaselineParameters
    manuals: ManualLimits | None = None


class BaselineLookup(StrictModel):
    device: DeviceName


class DeviceBaselineUpdate(BaselineUpdate):
    device: DeviceName


class SavedConversation(StrictModel):
    id: UUID
    updated: int = Field(ge=0, le=9007199254740991)
    meta_updated: int = Field(default=0, ge=0, le=9007199254740991)
    file_epoch: int = Field(default=0, ge=0, le=9007199254740991)
    draft: str = Field(default="", max_length=4000)
    # Includes seven optional CircuitFit seed inputs and the hosted plan state.
    fields: dict[str, str] = Field(default_factory=dict, max_length=40)
    device_catalog: DeviceCatalog = Field(default_factory=DeviceCatalog)
    attachment: dict | None = None
    messages: list[SavedMessage] = Field(default_factory=list, max_length=10000)
    experiments: list[SavedExperiment] = Field(default_factory=list, max_length=200)


class ArchiveStore:
    def __init__(self, directory):
        self.directory = Path(directory)
        self._initialization_lock = threading.Lock()
        self._initialized = False

    @contextmanager
    def connect(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.directory / "archive.sqlite3", timeout=20)
        db.row_factory = sqlite3.Row
        try:
            with self._initialization_lock:
                if not self._initialized:
                    db.execute("PRAGMA journal_mode=WAL")
                    db.execute("CREATE TABLE IF NOT EXISTS device_baselines (owner TEXT, device TEXT, revision INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(owner,device))")
                    db.execute("CREATE TABLE IF NOT EXISTS conversations (owner TEXT, id TEXT, deleted INTEGER NOT NULL DEFAULT 0, payload TEXT, PRIMARY KEY(owner,id))")
                    db.execute("CREATE TABLE IF NOT EXISTS files (owner TEXT, id TEXT, epoch INTEGER, sha TEXT, filename TEXT, raw BLOB, PRIMARY KEY(owner,id,sha))")
                    db.execute("CREATE TABLE IF NOT EXISTS archive_versions (owner TEXT, id TEXT, revision TEXT, updated INTEGER, PRIMARY KEY(owner,id))")
                    # Tokens change for metadata, file writes and deletions, including
                    # legacy clients. No CSV bytes are read to build the index.
                    for event in ('INSERT', 'UPDATE'):
                        db.execute(f"""CREATE TRIGGER IF NOT EXISTS archive_conversation_{event.lower()}
                            AFTER {event} ON conversations BEGIN
                            INSERT OR REPLACE INTO archive_versions VALUES
                            (NEW.owner, NEW.id, lower(hex(randomblob(16))), COALESCE(json_extract(NEW.payload,'$.updated'),0)); END""")
                    for event, row in (('INSERT','NEW'), ('UPDATE','NEW'), ('DELETE','OLD')):
                        db.execute(f"""CREATE TRIGGER IF NOT EXISTS archive_file_{event.lower()}
                            AFTER {event} ON files BEGIN UPDATE archive_versions
                            SET revision=lower(hex(randomblob(16))) WHERE owner={row}.owner AND id={row}.id; END""")
                    db.execute("""INSERT OR IGNORE INTO archive_versions
                        SELECT owner,id,lower(hex(randomblob(16))),COALESCE(json_extract(payload,'$.updated'),0) FROM conversations""")
                    db.commit()
                    self._initialized = True
            with db: yield db
        finally: db.close()

    def index(self, owner, versions=False):
        with self.connect() as db:
            if versions:
                return [dict(r) for r in db.execute("""SELECT c.id,c.deleted,v.revision,v.updated
                    FROM conversations c LEFT JOIN archive_versions v ON c.owner=v.owner AND c.id=v.id
                    WHERE c.owner=?""", (owner,))]
            return [{"id":r["id"], "deleted":bool(r["deleted"])} for r in db.execute("SELECT id,deleted FROM conversations WHERE owner=?",(owner,))]

    @staticmethod
    def _revision(db, owner, identifier):
        row = db.execute("SELECT revision FROM archive_versions WHERE owner=? AND id=?", (owner, identifier)).fetchone()
        return row['revision'] if row else None

    @staticmethod
    def _uploads(row):
        epoch = row["epoch"]
        uploads = {}
        if row["attached_sha"] and row["attached_name"] and row["source_type"] in (None, "null") and (row["attached_epoch"] or 0) == epoch:
            uploads[(row["device"] or "", row["attached_sha"])] = dict(device=row["device"] or "",
                sha256=row["attached_sha"], filename=row["attached_name"], created=0, epoch=epoch)
        for w in json.loads(row["waves"] or "[]"):
            key = (w.get("device", ""), w["sha256"])
            if w.get("epoch", 0) == epoch and w["created"] >= uploads.get(key, {}).get("created", 0):
                uploads[key] = dict(device=key[0], sha256=w["sha256"], filename=w["filename"],
                                    created=w["created"], epoch=epoch)
        return uploads

    _upload_query = """SELECT id, deleted,
        coalesce(json_extract(payload,'$.file_epoch'),0) AS epoch,
        coalesce(json_extract(payload,'$.updated'),0) AS updated,
        json_extract(payload,'$.device_catalog.waves') AS waves,
        json_extract(payload,'$.attachment.dataset.sha256') AS attached_sha,
        json_extract(payload,'$.attachment.dataset.filename') AS attached_name,
        json_extract(payload,'$.attachment.device') AS device,
        json_extract(payload,'$.attachment.csvEpoch') AS attached_epoch,
        json_type(payload,'$.attachment.deviceSource') AS source_type
        FROM conversations WHERE owner=?"""

    def csv_inventory(self, owner, device=None):
        with self.connect() as db:
            db.execute("BEGIN")
            records = {}
            scoped_names = {}
            for row in db.execute(self._upload_query, (owner,)):
                uploads = self._uploads(row)
                if device is not None:
                    # A shared blob can have a different filename in each workspace.
                    for _, sha in uploads:
                        scoped_names[row["id"], sha] = uploads.get((device, sha), {}).get("filename")
                records[row["id"]] = dict(id=row["id"], deleted=bool(row["deleted"]), file_epoch=row["epoch"],
                    updated=row["updated"], uploads=[u for u in uploads.values() if device is None or u["device"] == device], files=[])
            for row in db.execute("SELECT id,epoch,sha,filename FROM files WHERE owner=?", (owner,)):
                record = records.get(row["id"])
                if record and not record["deleted"] and record["file_epoch"] == row["epoch"]:
                    name = scoped_names.get((row["id"], row["sha"]), None if device else row["filename"])
                    if name is not None:
                        record["files"].append(dict(sha256=row["sha"], filename=name))
            return list(records.values())

    def get(self, owner, identifier, verify=True):
        with self.connect() as db:
            db.execute("BEGIN")
            row = db.execute("SELECT * FROM conversations WHERE owner=? AND id=?",(owner,identifier)).fetchone()
            if row is None: raise HTTPException(404, "Archive conversation not found")
            if row["deleted"]: return {"deleted":True,"id":identifier}
            record = json.loads(row["payload"])
            files = self._manifest(db, owner, identifier, record["file_epoch"], verify)
            return {"deleted":False,"record":record,"files":files,"revision":self._revision(db, owner, identifier)}

    @staticmethod
    def _manifest(db, owner, identifier, epoch, verify=True):
        files = []
        rows = db.execute("SELECT rowid,sha,filename,length(raw) AS size FROM files WHERE owner=? AND id=? AND epoch=?",
                          (owner, identifier, epoch))
        for row in rows:
            valid = True  # Uploads are verified; periodic/explicit audits recheck storage.
            if verify:
                digest = hashlib.sha256()
                with db.blobopen("files", "raw", row["rowid"], readonly=True) as blob:
                    while chunk := blob.read(64 * 1024):
                        digest.update(chunk)
                valid = digest.hexdigest() == row['sha']
            files.append({"sha256":row["sha"], "filename":row["filename"], "size":row["size"],
                          "valid":valid, "verified":verify})
        return files

    def merge(self, owner, incoming, verify=True, clear_from=None):
        identifier = incoming["id"]
        if len(json.dumps(incoming, ensure_ascii=False).encode()) > 8*1024*1024:
            raise HTTPException(413, "Conversation archive exceeds 8 MB")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM conversations WHERE owner=? AND id=?",(owner,identifier)).fetchone()
            if row and row["deleted"]: return {"deleted":True,"id":identifier}
            previous = json.loads(row["payload"]) if row else incoming
            if clear_from is not None and row:
                # A page showing a default-only chat may not have seen a
                # named upload from another tab. Decide inside the write lock.
                if previous.get("file_epoch", 0) != clear_from:
                    raise HTTPException(409, "Archive changed; synchronize again")
                catalog = previous.get("device_catalog", {})
                if (catalog.get("names") or any(w.get("device") for w in catalog.get("waves", []))
                        or (previous.get("attachment") or {}).get("device")):
                    incoming = dict(incoming, file_epoch=clear_from)
            # Stable tie-break avoids oscillation for identical client timestamps.
            def version(r):
                meta = {k:r.get(k) for k in ("draft","fields","attachment")}
                return (r.get("meta_updated",0), json.dumps(meta,sort_keys=True,ensure_ascii=False))
            merged = dict(max((previous,incoming), key=version))
            messages = {m["id"]:m for m in incoming["messages"]}
            messages.update({m["id"]:m for m in previous["messages"]})
            merged["messages"] = sorted(messages.values(),key=lambda m:(m["created"],m["id"]))
            experiments = {}
            for run in [*previous.get("experiments", []), *incoming.get("experiments", [])]:
                old = experiments.get(run["id"])
                def run_version(item):
                    return (item["updated"], json.dumps(item, sort_keys=True))
                if old is None or run_version(run) > run_version(old):
                    experiments[run["id"]] = run
            merged["experiments"] = sorted(experiments.values(), key=lambda r:(r["created"],r["id"]))
            merged["updated"] = max(previous["updated"],incoming["updated"])
            merged["file_epoch"] = max(previous.get("file_epoch",0),incoming.get("file_epoch",0))
            # Device ownership belongs to the original measurement/job. A later
            # upload from a stale tab may add IDs but cannot reassign existing IDs.
            catalogs = [incoming.get("device_catalog", {}), previous.get("device_catalog", {})]
            device_waves = {w["id"]: w for c in catalogs for w in c.get("waves", [])
                            if w.get("epoch", 0) == merged["file_epoch"]}
            merged["device_catalog"] = {
                "names": sorted({name for c in catalogs for name in c.get("names", [])}),
                "waves": [device_waves[k] for k in sorted(device_waves)],
                "jobs": {key: name for c in catalogs for key, name in c.get("jobs", {}).items()},
            }
            # Keep closures across stale uploads, without changing ownership of files or runs.
            visibility = {}
            for catalog in catalogs:
                for name, mark in catalog.get("visibility", {}).items():
                    old = visibility.get(name)
                    if old is None or (mark["updated"], mark["closed"]) > (old["updated"], old["closed"]):
                        visibility[name] = mark
            if visibility:
                merged["device_catalog"]["visibility"] = visibility
            attachment = merged.get("attachment")
            if attachment and attachment.get("csvEpoch",0) != merged["file_epoch"]: merged["attachment"] = None
            encoded = json.dumps(merged,ensure_ascii=False)
            if len(encoded.encode()) > 8*1024*1024 or len(messages)>10000 or len(experiments)>200:
                raise HTTPException(413,"Conversation archive is full; start a new conversation")
            if row is None or json.loads(row['payload']) != merged:
                db.execute("INSERT OR REPLACE INTO conversations VALUES(?,?,0,?)",(owner,identifier,encoded))
            db.execute("DELETE FROM files WHERE owner=? AND id=? AND epoch<>?",(owner,identifier,merged["file_epoch"]))
            files = self._manifest(db, owner, identifier, merged["file_epoch"], verify)
            revision = self._revision(db, owner, identifier)
        return {"deleted":False, "record":merged, "files":files, "revision":revision}

    def delete(self, owner, identifier):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO conversations VALUES(?,?,1,NULL)",(owner,identifier))
            db.execute("DELETE FROM files WHERE owner=? AND id=?",(owner,identifier))

    def save_file(self, owner, identifier, epoch, sha, filename, raw, *, initialize=False, device=None):
        with self.stage_file(owner, identifier, epoch, sha, filename, raw,
                             initialize=initialize, device=device) as (_, wave):
            return wave

    @contextmanager
    def checked_source(self, owner, copy_source, sha):
        """Keep the source generation valid until the parsed dataset is published."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if copy_source:
                # Parsing can take seconds. A clear/delete committed in that
                # interval must win for temporary and durable imports alike.
                source_id, source_epoch, backup = copy_source
                # A verified browser backup may be the only copy. Permit a
                # not-yet-synced source, but always honor a clear or tombstone.
                generation = self.file_generation(db, owner, source_id, allow_missing=backup)
                if generation and (generation["deleted"] or generation["epoch"] != source_epoch):
                    raise HTTPException(410, "Archived CSV was cleared or deleted")
                if not backup and not db.execute("SELECT 1 FROM files WHERE owner=? AND id=? AND epoch=? AND sha=?",
                                                 (owner, source_id, source_epoch, sha)).fetchone():
                    raise HTTPException(404, "Archived CSV not found")
            yield db

    @contextmanager
    def stage_file(self, owner, identifier, epoch, sha, filename, raw, *, initialize=False,
                   device=None, copy_source=None):
        """Roll back the whole file write if the caller cannot accept the dataset."""
        if not raw or len(raw)>MAX_BYTES or hashlib.sha256(raw).hexdigest()!=sha:
            raise HTTPException(422,"CSV checksum or size is invalid")
        with self.checked_source(owner, copy_source, sha) as db:
            row = db.execute("SELECT * FROM conversations WHERE owner=? AND id=?",(owner,identifier)).fetchone()
            # A new chat can import a CSV before its first metadata sync.
            if row is None and initialize:
                fields = {"device-workspace-value": device} if device else {}
                record = SavedConversation(id=identifier, updated=0, file_epoch=epoch, fields=fields).model_dump(mode="json")
            else:
                record = json.loads(row["payload"]) if row and not row["deleted"] else None
                if not record or record.get("file_epoch", 0) != epoch:
                    raise HTTPException(409,"Archive changed; synchronize again")
            used = db.execute("SELECT COALESCE(SUM(length(raw)),0) FROM files WHERE owner=? AND NOT(id=? AND sha=?)",(owner,identifier,sha)).fetchone()[0]
            if used+len(raw)>int(os.getenv("ARCHIVE_MAX_BYTES",str(512*1024*1024))):
                raise HTTPException(507,"Backend archive storage quota exceeded")
            # Store the device and the original bytes together, even if the tab
            # closes before mapping or the next conversation sync. Legacy file
            # repairs already have ownership metadata and must not reassign it.
            wave = None
            if device is not None:
                catalog = record.setdefault("device_catalog", {})
                waves = catalog.setdefault("waves", [])
                wave = next((w for w in waves if w.get("epoch", 0) == epoch and w.get("device", "") == device
                             and w["sha256"] == sha and w["filename"] == filename and not w.get("mapping")), None)
                if wave is None:
                    wave = DeviceWave(id=uuid4(), created=int(time.time()*1000), epoch=epoch,
                                      device=device, filename=filename, sha256=sha).model_dump(mode="json")
                    waves.append(wave)
                    if device and device not in catalog.setdefault("names", []):
                        catalog["names"].append(device)
                    record["updated"] = max(record["updated"], wave["created"])
            if row is None or device is not None:
                encoded = json.dumps(record, ensure_ascii=False)
                if len(encoded.encode()) > 8*1024*1024:
                    raise HTTPException(413, "Conversation archive is full; start a new conversation")
                db.execute("INSERT OR REPLACE INTO conversations VALUES(?,?,0,?)", (owner, identifier, encoded))
            db.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?,?,?)",(owner,identifier,epoch,sha,filename[:150],raw))
            yield db, wave

    @staticmethod
    def file_generation(db, owner, identifier, *, allow_missing=False):
        row = db.execute("""SELECT deleted, coalesce(json_extract(payload,'$.file_epoch'),0) AS epoch
                            FROM conversations WHERE owner=? AND id=?""", (owner, identifier)).fetchone()
        if row is None:
            if allow_missing:
                return None
            raise HTTPException(404, "Archive conversation not found")
        return {"deleted": bool(row["deleted"]), "epoch": row["epoch"]}

    def confirmed_uploads(self, candidates):
        """Find local CSV parses whose bytes have since been synced to their own vault."""
        if not candidates:
            return set()
        # Files are checksum-verified on insert and removed on clear/delete.
        # Probe the primary key without loading the waveform blobs into memory.
        try:
            with self.connect() as db:
                return {key for key, identity in candidates.items() if db.execute(
                    "SELECT 1 FROM files WHERE owner=? AND id=? AND sha=?", identity).fetchone()}
        except (sqlite3.Error, OSError):
            # An unavailable archive is not proof of a second copy.
            return set()

    def file(self, owner, identifier, sha, epoch=None, device=None):
        with self.connect() as db:
            if epoch is not None:
                db.execute("BEGIN")
                generation = self.file_generation(db, owner, identifier)
                if generation["deleted"] or generation["epoch"] > epoch:
                    raise HTTPException(410, "Archived CSV was cleared or deleted")
                if generation["epoch"] != epoch:
                    raise HTTPException(404, "Archived CSV generation not found")
                if device is not None:
                    uploads = self._uploads(db.execute(self._upload_query + " AND id=?", (owner,identifier)).fetchone())
                    # Only legacy files with no device association belong to the default workspace.
                    if (device, sha) not in uploads and (device or any(digest == sha for _, digest in uploads)):
                        raise HTTPException(404, "Archived CSV not found in this workspace")
            row = db.execute("SELECT raw FROM files WHERE owner=? AND id=? AND sha=?",(owner,identifier,sha)).fetchone()
            if row is None: raise HTTPException(404,"Archived CSV not found")
            if hashlib.sha256(row["raw"]).hexdigest()!=sha: raise HTTPException(409,"Archived CSV checksum failed")
            return row["raw"]


store = ArchiveStore(Path(__file__).resolve().parents[1] / "runtime" / "archive")
router = APIRouter(prefix="/api/archive")


def owner(x_archive_key: str = Header(...)):
    if not re.fullmatch(r"[a-f0-9]{64}",x_archive_key): raise HTTPException(400,"Invalid sync recovery code")
    return hashlib.sha256(x_archive_key.encode()).hexdigest()


@router.get("")
def index(account=Depends(owner), x_archive_protocol: str = Header(default='')):
    return {"conversations":store.index(account, versions=x_archive_protocol == '2')}


@router.get("/csv-inventory")
def csv_inventory(response: Response, device: DeviceName | None = None, account=Depends(owner)):
    response.headers["Cache-Control"] = "private, no-store"
    return {"conversations": store.csv_inventory(account, device)}


@router.get("/baseline-manuals")
def baseline_manuals(account=Depends(owner)):
    return catalogue()


def _baseline_payload(row):
    if not row:
        return {"revision": 0, "parameters": None}
    data = json.loads(row["payload"])
    if "parameters" not in data:  # Original seven-value records.
        data = {"parameters": data}
    return {"revision": row["revision"], **data}


@router.get("/device-baseline")
def get_device_baseline(response: Response, device: DeviceName = "", account=Depends(owner)):
    response.headers["Cache-Control"] = "private, no-store"
    with store.connect() as db:
        row = db.execute("SELECT revision,payload FROM device_baselines WHERE owner=? AND device=?", (account, device)).fetchone()
    return _baseline_payload(row)


@router.post("/device-baseline")
def save_device_baseline(body: BaselineUpdate, device: DeviceName = "", account=Depends(owner)):
    payload = {"parameters": body.parameters.model_dump()}
    try:
        rules = checked_limits(body.manuals)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT revision,payload FROM device_baselines WHERE owner=? AND device=?", (account, device)).fetchone()
        if body.revision != (row["revision"] if row else 0):
            raise HTTPException(409, "The device baseline changed. Reload it before saving.")
        revision = body.revision + 1
        if "manuals" not in body.model_fields_set:
            rules = _baseline_payload(row).get("manuals")
        if rules:
            payload["manuals"] = rules
        db.execute("INSERT OR REPLACE INTO device_baselines VALUES (?,?,?,?)", (account, device, revision, json.dumps(payload)))
    return {"revision": revision, **payload}


# Keep the same ownership checks, records and revision lock for clients that
# need to send the device in JSON instead of a URL query through a proxy.
@router.post("/baselines/read")
def read_baseline_json(body: BaselineLookup, response: Response, account=Depends(owner)):
    return get_device_baseline(response, body.device, account)


@router.post("/baselines/save")
def save_baseline_json(body: DeviceBaselineUpdate, account=Depends(owner)):
    return save_device_baseline(body, body.device, account)


@router.get("/conversations/{identifier}")
def get_conversation(identifier: UUID, verify: bool = True, account=Depends(owner)):
    return store.get(account,str(identifier),verify=verify)


@router.post("/conversations/{identifier}")
def merge_conversation(identifier: UUID, body: SavedConversation, verify: bool = True, account=Depends(owner),
                       clear_from: int | None = None):
    if identifier != body.id: raise HTTPException(422,"Conversation ID mismatch")
    log_memory('before_archive_merge')
    try:
        return store.merge(account,body.model_dump(mode="json"),verify=verify,clear_from=clear_from)
    finally:
        log_memory('after_archive_merge')


@router.delete("/conversations/{identifier}")
def delete_conversation(identifier: UUID, account=Depends(owner)):
    store.delete(account,str(identifier))
    return {"deleted":True}


@router.post("/conversations/{identifier}/files/{sha}")
async def save_file(identifier: UUID, sha: str, epoch: int, file: UploadFile = File(...), account=Depends(owner)):
    try:
        raw = await read_csv_upload(file)
        store.save_file(account,str(identifier),epoch,sha,Path(file.filename or "waveform.csv").name,raw)
        return {"sha256":sha}
    finally: await file.close()


@router.get("/conversations/{identifier}/files/{sha}")
def get_file(identifier: UUID, sha: str, epoch: int | None = None, account=Depends(owner)):
    return Response(store.file(account,str(identifier),sha,epoch),media_type="text/csv",headers={"Cache-Control":"no-store"})


@router.get("/conversations/{identifier}/file-generation")
def get_file_generation(identifier: UUID, response: Response, account=Depends(owner)):
    response.headers["Cache-Control"] = "private, no-store"
    with store.connect() as db:
        return store.file_generation(db, account, str(identifier))
