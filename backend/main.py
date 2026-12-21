import asyncio
import hmac
import hashlib
import json
import logging
import os
import re
import subprocess
import tempfile
import threading
import time
import uuid
import zlib
from functools import partial
from contextlib import asynccontextmanager, contextmanager, nullcontext
from collections import OrderedDict, defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")


def omit_access_query(record):
    # Uvicorn passes the request target as the third access-log argument.
    # Studio iframe URLs can carry a session credential in their query string.
    if isinstance(record.args, tuple) and len(record.args) == 5:
        client, method, target, version, status = record.args
        if isinstance(target, str):
            record.args = (client, method, target.partition('?')[0], version, status)
    return True


logging.getLogger('uvicorn.access').addFilter(omit_access_query)
from .diagnostic_controls import compatible

from . import chat
from . import plecs_local
from . import plecs_bridge, plecs_execution
from .plecs_help import companion_command, connection_outcome, manual_help
from . import simulation_analysis
from .schemas import FitOptions
from . import agent_tasks, harness_runtime, fault_agent, fault_v2, fault_v2_fit
from pydantic import BaseModel, Field
from .data import MAX_BYTES, analyze, read_csv, suggest_mapping
from .task_worker import Worker, Stopped
from .fault_diagnosis import FaultDiagnosisRequest
from .knowledge_base.faults import fault_catalogue
from .pann_adapter import available as pann_available
from .parameter_comparison import with_ground_truth
from .schemas import AnalysisRequest, ChatRequest, FitRequest, Mapping, StrictModel
from .report import ReportRequest
from .comparison_report import ComparisonReport

from . import manual_import
from .csv_upload import read_csv_upload
from . import archive, openai_relay
from . import local_csv
from .deployment import archive_on_volume, hosted
from .memory_usage import log_memory
archive.store = archive.ArchiveStore(os.getenv("ARCHIVE_DIR") or ROOT / "runtime" / "archive")
TOKEN = os.getenv("APP_ACCESS_TOKEN", "")
APP_TOKEN_HEADER = os.getenv("BUCK_APP_AUTH_HEADER", "Authorization")
if APP_TOKEN_HEADER not in {"Authorization", "X-Buck-Authorization"}:
    raise RuntimeError("Unsupported BUCK_APP_AUTH_HEADER")
if hosted() and len(TOKEN) < 20:
    raise RuntimeError("Production requires APP_ACCESS_TOKEN of at least 20 characters.")
app = FastAPI(title="Buck Lab API", version="0.1.0")
app.include_router(openai_relay.router)
origins = [s.strip().rstrip("/") for s in os.getenv("CORS_ORIGINS", "http://localhost:8000,http://127.0.0.1:8000,http://localhost:5500,http://127.0.0.1:5500").split(",") if s.strip()]
lock = threading.RLock()
datasets = OrderedDict()
MAX_DATASETS = 12
MAX_DATASET_BYTES = 96 * 1024 * 1024
jobs = OrderedDict()
rate = defaultdict(deque)
pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="buck-fit")
diagnostic_slot = threading.Lock()
dataset_parse_slot = threading.Lock()
# Switching workspaces can start an upload while the previous preview still
# owns the parser. Queue before reading the uploaded bytes into memory.
csv_parse_queue = asyncio.Lock()
TTL = 3600
foreground_tasks = defaultdict(set)
direct_simulations = defaultdict(set)
stopped_batches = {}


@app.middleware("http")
async def size_limit(request: Request, call_next):
    length = request.headers.get("content-length")
    file_count = 2 if request.url.path == "/api/comparisons/diagnose" else 1
    if length and (not length.isdigit() or int(length) > file_count * MAX_BYTES + 1024 * 1024):
        return JSONResponse(status_code=413, content={"detail": "请求体超过服务端大小限制。"})
    # Reject missing/incorrect credentials before parsing an upload body.
    bridge_worker = request.url.path in {'/api/bridge/claim', '/api/bridge/heartbeat'} or request.url.path.startswith('/api/bridge/complete/')
    if TOKEN and request.url.path.startswith("/api/") and request.url.path != "/api/health" and not bridge_worker and not request.url.path.startswith("/api/openai-relay/") and request.method != "OPTIONS":
        if not hmac.compare_digest(request.headers.get(APP_TOKEN_HEADER, "").encode(), ("Bearer " + TOKEN).encode()):
            return JSONResponse(status_code=401, content={"detail": "访问口令不正确，请在连接设置中输入后端 APP_ACCESS_TOKEN。"})
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    elif request.url.path == "/" or request.url.path.endswith((".js",".html",".css")):
        response.headers["Cache-Control"] = "no-cache"
    return response


def cleanup():
    now = time.time()
    for key in [key for key, until in stopped_batches.items() if until <= now]:
        del stopped_batches[key]
    active_datasets = {j["dataset_id"] for j in jobs.values() if j.get("status") in ("queued", "running")}
    for store in (datasets, jobs):
        for key, item in list(store.items()):
            if store is datasets and key in active_datasets:
                continue
            if now - item["created"] > TTL and item.get("status") not in ("queued", "running"):
                del store[key]
    for key, events in list(rate.items()):
        if not events or now - events[-1] > 120:
            del rate[key]


def session(x_session_id: str = Header(...)):
    try:
        uuid.UUID(x_session_id)
    except ValueError:
        raise HTTPException(400, "无效会话，请刷新页面。")
    with lock:
        cleanup()
    return x_session_id


def throttle(owner, action, maximum):
    with lock:
        now = time.time()
        events = rate[(owner, action)]
        while events and now - events[0] > 60:
            events.popleft()
        if len(events) >= maximum:
            retry = max(1, int(events[0] + 60 - now) + 1)
            raise HTTPException(429, "请求较频繁，请稍后再试。", headers={"Retry-After": str(retry)})
        events.append(now)


async def foreground(owner: str = Depends(session), x_task_batch: uuid.UUID | None = Header(None)):
    """Track foreground requests, including submissions still receiving their input."""
    task = asyncio.current_task()
    if (owner, x_task_batch) in stopped_batches:
        raise HTTPException(409, "当前任务已停止。")
    foreground_tasks[owner].add(task)
    try:
        yield owner
    except asyncio.CancelledError:
        raise HTTPException(409, "当前任务已停止。")
    finally:
        foreground_tasks[owner].discard(task)
        if not foreground_tasks[owner]:
            foreground_tasks.pop(owner, None)


async def compute(operation, *args, **kwargs):
    worker = Worker()
    try:
        return await asyncio.to_thread(worker.run, operation, *args, **kwargs)
    except asyncio.CancelledError:
        await asyncio.to_thread(worker.stop)
        raise


async def run_dataset_write(operation, *args, **options):
    stopped = threading.Event()
    try:
        return await asyncio.to_thread(operation, *args, stopped=stopped, **options)
    finally:
        stopped.set()


def get_dataset(identifier, owner):
    with lock:
        item = datasets.get(identifier)
        if not item or item["owner"] != owner:
            raise HTTPException(404, "数据已过期或不属于当前会话，请重新上传。")
        return item["data"]


class ArchiveTarget(StrictModel):
    device: archive.DeviceName = ""
    epoch: int = Field(default=0, ge=0, le=9007199254740991)


def archive_destination(key, target):
    if target is None:
        return None
    if not key:
        raise HTTPException(400, "Missing sync recovery code")
    return archive.owner(key), target


class ArchiveFileRef(StrictModel):
    conversation_id: uuid.UUID
    source_device: archive.DeviceName | None = None
    epoch: int = Field(ge=0, le=9007199254740991)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    filename: str = Field(min_length=1, max_length=500)


class ArchivedCsv(ArchiveFileRef):
    copy_epoch: int | None = Field(default=None, ge=0, le=9007199254740991)
    device: archive.DeviceName = ""


@contextmanager
def csv_processing_slot():
    # Limit peak memory across parsing, decompression and BLOB writes.
    if not dataset_parse_slot.acquire(blocking=False):
        raise HTTPException(503, "已有 CSV 正在解析，请稍后重试。")
    try:
        yield
    finally:
        dataset_parse_slot.release()


def add_dataset(raw, name, owner, *, reference=False, reference_purpose="diagnostic", keep_dataset_id=None,
                stopped=None, archived=None, destination=None, copy_source=None):
    with csv_processing_slot():
        account, target = destination or (None, None)
        if archived:
            account, source = archived
            raw = archive.store.file(account, str(source.conversation_id), source.sha256, source.epoch, source.source_device)
            copy_source = archive.CsvSource(str(source.conversation_id), source.epoch)
            if source.copy_epoch is not None:
                target = ArchiveTarget(epoch=source.copy_epoch, device=source.device)
        return _add_dataset(raw, name, owner, reference=reference, reference_purpose=reference_purpose,
                            keep_dataset_id=keep_dataset_id, stopped=stopped, archive_account=account,
                            target=target, copy_source=copy_source)


def _add_dataset(raw, name, owner, *, reference=False, reference_purpose="diagnostic", keep_dataset_id=None,
                 stopped=None, archive_account=None, target=None, copy_source=None):
    try:
        data = read_csv(raw, name)
    except UnicodeDecodeError as exc:
        raise HTTPException(422, "CSV 编码无法读取，请重新导出为 UTF-8 或 GB18030。") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    # Preserve exact CSV bytes for export without retaining a full second
    # waveform representation alongside the parsed frame throughout a chat.
    packed_csv = zlib.compress(raw, level=1)
    identifier = uuid.uuid4().hex
    size = int(data.frame.memory_usage(deep=True).sum()) + len(raw)
    result = {"dataset_id": identifier, "filename": data.name, "columns": list(data.frame.columns),
              "rows": len(data.frame), "sha256": data.sha256, "suggested_mapping": suggest_mapping(data)}
    # Local browsers sync after parsing. Under cache pressure check whether
    # their initially temporary uploads now have durable copies. Never hold
    # the dataset lock during a SQLite lookup, and recheck live pins below.
    with lock:
        pressure = len(datasets) >= MAX_DATASETS or sum(v["size"] for v in datasets.values()) + size > MAX_DATASET_BYTES
        candidates = {k: (v["archive_account"], v["owner"], v["data"].sha256)
                      for k, v in datasets.items() if v.get("archive_account") and not v.get("archive_source")
                      and not v.get("reference")} if pressure else {}
    synced = archive.store.confirmed_uploads(candidates)
    # Stage potentially slow disk writes outside the cache lock. Check live
    # pins under the lock, then commit before evicting any previous entry.
    if target:
        pending = archive.store.stage_file(
            archive_account, str(uuid.UUID(owner)), target.epoch, data.sha256, data.name, raw,
            initialize=True, device=target.device, copy_source=copy_source)
    elif copy_source:
        pending = archive.store.checked_source(archive_account, copy_source, data.sha256)
    else:
        pending = nullcontext()
    with pending as staged, lock:
        if stopped is not None and stopped.is_set():
            raise HTTPException(409, "当前任务已停止。")
        pinned = {j['dataset_id'] for j in jobs.values() if j.get('status') in {'queued','running'}}
        if keep_dataset_id:
            pinned.add(keep_dataset_id)
        owned = [k for k, v in datasets.items()
                 if v["owner"] == owner and bool(v.get("reference")) == reference
                 and (not reference or v.get("reference_purpose", "diagnostic") == reference_purpose)]
        previous = None
        if len(owned) >= (1 if reference else 2):
            previous = next((key for key in owned if key not in pinned), None)
            if previous is None:
                raise HTTPException(409, "当前会话的数据正在辨识，请等待任务结束后再上传。")
        evict = {previous} if previous else set()
        used = sum(v["size"] for k,v in datasets.items() if k not in evict) + size
        # Prefer recycling this vault's own entries. A new vault still needs
        # to be able to start when other users fill every slot. In that case
        # only drop temporary parses backed by those chats' own archives.
        def full():
            return used > MAX_DATASET_BYTES or len(datasets) - len(evict) >= MAX_DATASETS
        def same_vault(item):
            # Old clients send no archive key. Two such uploads are unrelated.
            return archive_account is not None and item.get("archive_account") == archive_account

        if full():
            for key, item in sorted(datasets.items(), key=lambda pair: not same_vault(pair[1])):
                if (key in evict or key in pinned or item.get("reference") or (reference and item["owner"] == owner)):
                    continue
                if not same_vault(item) and key not in synced:
                    source = item.get("archive_source")
                    if not source or source.browser_backup or source.conversation_id != item["owner"]:
                        continue
                evict.add(key)
                used -= item["size"]
                if not full():
                    break
        if full():
            raise HTTPException(503, "服务器数据容量已满，请删除不用的数据或稍后重试。")
        if target:
            db, wave = staged
            db.commit()
            result["archived_wave"] = wave
            copy_source = archive.CsvSource(str(uuid.UUID(owner)), target.epoch)
        for key in evict:
            del datasets[key]
        datasets[identifier] = {"owner": owner, "data": data, "csv_zlib": packed_csv, "created": time.time(),
                                "size": size, "reference": reference, "reference_purpose": reference_purpose,
                                "archive_account": archive_account, "archive_source": copy_source}
    return result


def compact(data):
    return {k: v for k, v in data.items() if k != "chart"}


@app.get("/api/health")
def health():
    connector = openai_relay.status()
    available = ["deepseek"] if os.getenv("DEEPSEEK_API_KEY", "").strip() else []
    if connector in ("online", "offline") or (connector == "direct" and os.getenv("OPENAI_API_KEY", "").strip()):
        available.append("gpt-6.1-terra")
    return {"status": "ok", "version": "0.1.0", "chat_mode": available[0] if available else "unavailable",
            "archive_dataset_import": True, "archive_csv_upload": True, "archive_dataset_commit": True,
            "archive_comparison": True, "workspace_archive": True,
            "chat_models": available, "openai_connector": connector, "csv_upload_gzip": True,
            "model": "gpt-6.1-terra" if available == ["gpt-6.1-terra"] else os.getenv("DEEPSEEK_MODEL", "deepseek-flash"), "requires_token": bool(TOKEN), "app_auth_header": APP_TOKEN_HEADER,
            "pann_available": pann_available(),
            "source_url": os.getenv("SOURCE_URL", ""), "archive_enabled": True,
            "archive_persistent": not hosted() or archive_on_volume(archive.store.directory)}


@app.post("/api/datasets")
async def upload(file: UploadFile = File(...), owner: str = Depends(foreground), reference: bool = False,
                 archive_epoch: int | None = Form(None, ge=0, le=9007199254740991),
                 stage_only: bool = Form(False),
                 backup_conversation_id: uuid.UUID | None = Form(None),
                 backup_epoch: int | None = Form(None, ge=0, le=9007199254740991),
                 archive_device: str = Form("", max_length=100), x_archive_key: str | None = Header(None),
                 keep_dataset_id: str | None = None, reference_purpose: Literal["diagnostic", "fault"] = "diagnostic"):
    throttle(owner, "upload", 8)
    try:
        if reference_purpose == "fault" and not reference:
            raise HTTPException(422, "故障参考波形需要 reference=true。")
        if not (file.filename or "").lower().endswith(".csv"):
            raise HTTPException(422, "请上传 .csv 文件。")
        target = None
        if archive_epoch is not None:
            if reference:
                raise HTTPException(422, "Reference uploads are temporary")
            target = ArchiveTarget(epoch=archive_epoch, device=archive_device)
        destination = archive_destination(x_archive_key, target)
        if stage_only:
            if reference or target or not x_archive_key:
                raise HTTPException(422, "Invalid staged CSV upload")
            destination = (archive.owner(x_archive_key), None)
        source = None
        if backup_conversation_id is not None or backup_epoch is not None:
            if not destination or backup_conversation_id is None or backup_epoch is None:
                raise HTTPException(422, "Invalid CSV backup source")
            source = archive.CsvSource(str(backup_conversation_id), backup_epoch, browser_backup=True)
        async with csv_parse_queue:
            raw = await read_csv_upload(file)
            return await run_dataset_write(add_dataset, raw, Path(file.filename).name, owner, reference=reference,
                                           reference_purpose=reference_purpose, keep_dataset_id=keep_dataset_id,
                                           destination=destination, copy_source=source)
    finally:
        await file.close()


@app.post("/api/datasets/from-archive")
async def restore_dataset(body: ArchivedCsv, owner: str = Depends(foreground), account=Depends(archive.owner),
                          keep_dataset_id: str | None = None, reference: bool = False):
    throttle(owner, "upload", 8)
    name = Path(body.filename).name
    # Earlier imports truncated the whole filename, including its suffix.
    if len(name) == 150 and not name.lower().endswith(".csv"):
        name = name[:146] + ".csv"
    if not name.lower().endswith(".csv"):
        raise HTTPException(422, "请上传 .csv 文件。")
    if reference and body.copy_epoch is not None:
        raise HTTPException(422, "Reference imports cannot create archive copies")
    if body.copy_epoch is not None:
        if body.source_device is not None and body.device != body.source_device:
            raise HTTPException(422, "Cannot copy a CSV across device workspaces")
        if body.conversation_id == uuid.UUID(owner):
            raise HTTPException(422, "Cannot copy an archive into itself")
        # Legacy clients only send the target workspace. The source must
        # still contain this CSV in that workspace before we create a copy.
        if body.source_device is None:
            body = body.model_copy(update={"source_device": body.device})
    async with csv_parse_queue:
        return await run_dataset_write(add_dataset, None, name, owner, archived=(account, body),
                                       keep_dataset_id=keep_dataset_id, reference=reference)


@app.post("/api/datasets/{identifier}/archive")
async def retain_dataset(identifier: str, target: ArchiveTarget, owner: str = Depends(foreground), account=Depends(archive.owner)):
    """Retain an already validated Agent selection or a remapped borrowed waveform."""
    throttle(owner, "retain-dataset", 12)
    async with csv_parse_queue:
        return await run_dataset_write(_retain_dataset, identifier, target, owner, account)


@csv_processing_slot()
def _retain_dataset(identifier, target, owner, account, *, stopped):
    with lock:
        stored = datasets.get(identifier)
        if (not stored or stored["owner"] != owner or stored["reference"]
                or stored.get("archive_account") != account):
            raise HTTPException(404, "Dataset not found")
        source = stored.get("archive_source")
    data = stored["data"]
    raw = zlib.decompress(stored["csv_zlib"])
    identifier_owner = str(uuid.UUID(owner))
    pending = archive.store.stage_file(account, identifier_owner, target.epoch, data.sha256, data.name,
                                       raw, initialize=True, device=target.device, copy_source=source)
    with pending as (db, wave), lock:
        if stopped.is_set():
            raise HTTPException(409, "当前任务已停止。")
        if datasets.get(identifier) is not stored or stored.get("archive_source") != source:
            raise HTTPException(409, "Dataset changed; synchronize again")
        db.commit()
        stored["archive_source"] = archive.CsvSource(identifier_owner, target.epoch)
    return wave


@app.post("/api/manuals/import", status_code=202)
async def import_manual(file: UploadFile = File(...), owner: str = Depends(foreground)):
    throttle(owner, "manual-import", 4)
    raw = await file.read(8 * 1024 * 1024 + 1)
    if len(raw) > 8 * 1024 * 1024:
        raise HTTPException(413, "请选择不超过 8 MiB 的 PDF。")
    if not raw.startswith(b"%PDF-"):
        raise HTTPException(422, "请选择有效的 PDF 文件。")
    filename = Path((file.filename or "manual.pdf").replace(chr(92), "/")).name[:200]
    return manual_import.start(raw, filename, owner)


@app.get("/api/manuals/import/{token}")
def manual_import_status(token: uuid.UUID, owner: str = Depends(session)):
    return manual_import.job_status(str(token), owner)


@app.post("/api/chat/pdf")
async def extract_chat_pdf(file: UploadFile = File(...), owner: str = Depends(foreground)):
    throttle(owner, "chat-pdf", 8)
    raw = await file.read(8 * 1024 * 1024 + 1)
    if len(raw) > 8 * 1024 * 1024:
        raise HTTPException(413, "请选择不超过 8 MiB 的 PDF。")
    if not raw.startswith(b"%PDF-"):
        raise HTTPException(422, "请选择有效的 PDF 文件。")
    with tempfile.TemporaryFile() as output:
        try:
            process = await asyncio.create_subprocess_exec("pdftotext", "-layout", "-enc", "UTF-8", "-l", "41", "-", "-",
                           stdin=subprocess.PIPE, stdout=output, stderr=subprocess.DEVNULL)
            try:
                await asyncio.wait_for(process.communicate(raw), timeout=20)
                if process.returncode:
                    raise HTTPException(422, "PDF 无法读取，请检查文件是否损坏或加密。")
            finally:
                if process.returncode is None:
                    process.kill()
                    await process.wait()
        except FileNotFoundError:
            raise HTTPException(503, "后端需要安装 Poppler 并将 pdftotext 加入 PATH。")
        except TimeoutError:
            raise HTTPException(422, "PDF 无法读取，请检查文件是否损坏或加密。")
        output.seek(0)
        extracted = output.read(96001)
    pages = extracted.decode("utf-8", errors="replace").removesuffix("\f").split("\f")
    if len(pages) > 40 or len(extracted) > 96000:
        raise HTTPException(422, "PDF 内容过长，请仅上传相关页面（最多 40 页、24000 字符）。")
    if not any(page.strip() for page in pages):
        raise HTTPException(422, "PDF 无可提取文字，请上传相关页面的截图。")
    text = "\n\n".join(f"[PDF p. {i}]\n{page.strip()}" for i, page in enumerate(pages, 1))
    if len(text) > 24000:
        raise HTTPException(422, "PDF 内容过长，请仅上传相关页面（最多 40 页、24000 字符）。")
    return {"name": (file.filename or "manual.pdf")[:200], "text": text}


@app.post("/api/reports/pdf")
async def export_pdf(body: ReportRequest, owner: str = Depends(foreground)):
    # The caller supplies its saved result snapshot: exporting a restored history
    # must not depend on the temporary job/dataset still being in memory.
    throttle(owner, "report", 6)
    return Response(await compute("report", body), media_type="application/pdf", headers={
        "Content-Disposition": 'attachment; filename="buck-report.pdf"',
        "Cache-Control": "no-store",
    })


@app.post("/api/demo")
async def demo(owner: str = Depends(foreground), target: ArchiveTarget | None = None,
               x_archive_key: str | None = Header(None)):
    throttle(owner, "upload", 8)
    async with csv_parse_queue:
        raw = await asyncio.to_thread((ROOT / "examples" / "plecs_buck_case16a.csv").read_bytes)
        return await run_dataset_write(add_dataset, raw, "PLECS · Case16A.csv", owner,
                                       destination=archive_destination(x_archive_key, target))


@app.post("/api/reports/comparison/pdf")
async def export_comparison_pdf(body: ComparisonReport, owner: str = Depends(foreground)):
    throttle(owner, "report", 6)
    return Response(await compute("comparison_pdf",body), media_type="application/pdf",
                    headers={"Content-Disposition": 'attachment; filename="buck-comparison.pdf"'})


async def comparison_wave(file: UploadFile | None, mapping_json: str, source: str | None, key: str | None):
    if (file is None) == (source is None):
        raise HTTPException(422, "请选择一个 CSV 文件或一条存档记录。")
    ref = ArchiveFileRef.model_validate_json(source) if source is not None else None
    filename = ref.filename if ref else file.filename
    if not (filename or "").lower().endswith(".csv"):
        raise HTTPException(422, "请上传 .csv 文件。")
    mapping = Mapping.model_validate_json(mapping_json)
    if ref:
        # Read-only, scoped to the archive owner and the selected file generation.
        account = archive.owner(key or "")
        raw = await run_in_threadpool(archive.store.file, account, str(ref.conversation_id), ref.sha256, ref.epoch, ref.source_device)
    else:
        raw = await read_csv_upload(file)
    return await run_in_threadpool(read_csv, raw, Path(filename).name), mapping


@asynccontextmanager
async def comparison_parse():
    # One page can request A and B concurrently. Queue these previews while
    # sharing the existing CSV parser's peak-memory guard with other uploads.
    async with csv_parse_queue:
        with csv_processing_slot():
            yield


@app.post("/api/comparisons/waveform")
async def comparison_preview(file: UploadFile | None = File(None), mapping: str = Form(max_length=12000),
                             source: str | None = Form(None, max_length=4096),
                             x_archive_key: str | None = Header(None), owner: str = Depends(foreground)):
    """Compute the archived file's summary without replacing the current experiment's CSV."""
    throttle(owner, "comparison-preview", 30)
    try:
        async with comparison_parse():
            data, selected = await comparison_wave(file, mapping, source, x_archive_key)
            return await run_in_threadpool(analyze, data, selected)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    finally:
        if file is not None:
            await file.close()


@app.post("/api/comparisons/model-reference")
async def model_reference(file: UploadFile | None = File(None), mapping: str = Form(max_length=12000),
                          source: str | None = Form(None, max_length=4096), x_archive_key: str | None = Header(None),
                          parameters: str = Form(max_length=2000), vin: float = Form(gt=0, le=2000),
                          resistance_ohm: float = Form(gt=0.01, le=100000),
                          frequency_hz: float = Form(ge=100, le=2000000), owner: str = Depends(foreground)):
    throttle(owner, "model-reference", 30)
    try:
        baseline = archive.BaselineParameters.model_validate_json(parameters)
        options = FitOptions(vin=vin, resistance_ohm=resistance_ohm, frequency_hz=frequency_hz)
        async with comparison_parse():
            data, selected = await comparison_wave(file, mapping, source, x_archive_key)
            return await compute("replay", data, selected, baseline, options)
    except (ValueError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)) from exc
    finally:
        if file is not None:
            await file.close()


async def fault_result(inputs, diagnosis, language, *, owner=None, verified_fits=None):
    # A/B uses only the selected snapshot. Direct comparison has no run selectors.
    results = []
    if owner is not None:
        with lock:
            results = [j["result"] for j in reversed(jobs.values())
                       if j.get("owner") == owner and j.get("status") == "complete" and j.get("result")]
    trace = diagnosis.pop("_agent_trace", {})
    diagnosis["agent"] = await fault_agent.decide(
        *inputs, diagnosis, trace, language=language, verified_fits=verified_fits, results=results)
    return diagnosis


@app.post("/api/comparisons/diagnose")
async def compare_uploaded_waves(file_a: UploadFile | None = File(None), file_b: UploadFile | None = File(None),
                                 source_a: str | None = Form(None, max_length=4096),
                                 source_b: str | None = Form(None, max_length=4096),
                                 x_archive_key: str | None = Header(None), mapping_a: str = Form(max_length=12000),
                                 mapping_b: str = Form(max_length=12000), owner: str = Depends(foreground),
                                 use_agent: bool = Form(False), agent_language: Literal["zh", "en"] = Form("zh"),
                                 agent_pair: str | None = Form(None, max_length=65536),
                                 pann_pair: str | None = Form(None, max_length=65536)):
    throttle(owner, "fault-diagnosis", 12)
    try:
        async with comparison_parse():
            baseline, ref_mapping = await comparison_wave(file_a, mapping_a, source_a, x_archive_key)
            subject, mapping = await comparison_wave(file_b, mapping_b, source_b, x_archive_key)
            inputs = (subject, mapping, baseline, ref_mapping)
            diagnosis = await compute("fault", *inputs, include_trace=use_agent, comparison_v2=True)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    finally:
        for file in (file_a, file_b):
            if file is not None:
                await file.close()
    # Release the CSV memory/parse slot before the (optional) network round trip.
    selected = agent_pair if use_agent and agent_pair is not None else pann_pair
    sample = reference_fit = None
    reason = "no_pair"
    if selected:
        # Browser archives identify the selected runs, never attest to fit quality.
        with lock:
            records = [j["result"] for j in reversed(jobs.values())
                       if j.get("owner") == owner and j.get("status") == "complete" and j.get("result")]
        sample, reference_fit, reason = fault_v2_fit.match_fits(
            *inputs, diagnosis, saved_pair=selected, results=records)
    fault_v2.assess(diagnosis, diagnosis.pop("_v2_indicators", {}), sample, reference_fit, reason)
    if use_agent:
        fits = (sample, reference_fit) if not reason else None
        return await fault_result(inputs, diagnosis, agent_language, verified_fits=fits)
    return diagnosis


@app.delete("/api/datasets/{identifier}")
def delete_dataset(identifier: str, owner: str = Depends(session)):
    get_dataset(identifier, owner)
    with lock:
        if any(j["owner"] == owner and j["dataset_id"] == identifier and j["status"] in ("running", "queued") for j in jobs.values()):
            raise HTTPException(409, "请等待当前辨识任务结束后再清除数据。")
        datasets.pop(identifier, None)
        for k in [k for k, j in jobs.items() if j["owner"] == owner and j["dataset_id"] == identifier]:
            del jobs[k]
    return {"deleted": True}


@app.get("/api/datasets/{identifier}")
def dataset_status(identifier: str, owner: str = Depends(session)):
    data = get_dataset(identifier, owner)
    return {"dataset_id": identifier, "sha256": data.sha256}


@app.get("/api/datasets/{identifier}/csv")
def download_csv(identifier: str, owner: str = Depends(session)):
    # Preserve original bytes (encoding, separators and hash) for browser archives.
    with lock:
        get_dataset(identifier, owner)
        packed_csv = datasets[identifier]["csv_zlib"]
    return Response(zlib.decompress(packed_csv), media_type="text/csv", headers={"Cache-Control": "no-store"})


@app.get("/api/knowledge/faults")
def fault_knowledge():
    return {"entries": fault_catalogue()}


@app.post("/api/fault-diagnosis")
async def fault_diagnosis_route(body: FaultDiagnosisRequest, owner: str = Depends(foreground)):
    throttle(owner, "fault-diagnosis", 12)
    current = get_dataset(body.dataset_id, owner)
    reference = get_dataset(body.reference_dataset_id, owner)
    try:
        inputs = (current, body.mapping, reference, body.reference_mapping)
        diagnosis = await compute("fault", *inputs, include_trace=body.use_agent)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if body.use_agent:
        return await fault_result(inputs, diagnosis, body.agent_language, owner=owner)
    return diagnosis


@app.post("/api/analyze")
async def analyze_route(body: AnalysisRequest, owner: str = Depends(foreground)):
    try:
        return await asyncio.to_thread(analyze, get_dataset(body.dataset_id, owner), body.mapping)
    except ValueError as exc:
        raise HTTPException(422, str(exc))


def start_fit(body: FitRequest, owner):
    with lock:
        # Look up and pin the dataset in the same critical section as admission.
        dataset = get_dataset(body.dataset_id, owner)
        if body.options.method == "pann" and not pann_available():
            if body.options.mode == "FULL_STAGE":
                raise HTTPException(422, "完整非理想 PANN 需要 PyTorch；当前可选择 CircuitFit。")
            raise HTTPException(422, "此后端未安装 PANN 依赖，请选择积分辨识。")
        pending = [j for j in jobs.values() if j["status"] in ("queued", "running")]
        for job_id, job in jobs.items():
            if job["owner"] == owner and job["status"] in ("queued", "running"):
                if job.get("config") == body.model_dump():
                    return {"job_id": job_id, "status": job["status"], "resumed": True}
                raise HTTPException(409, "当前会话已有辨识任务，请等待完成。")
        if len(pending) >= 3:
            raise HTTPException(503, "辨识队列已满，请稍后重试。")
        if len(jobs) >= 24:
            removable = next((k for k, v in jobs.items() if v["status"] not in ("queued", "running")), None)
            if removable:
                del jobs[removable]
        identifier = uuid.uuid4().hex
        worker = Worker()
        jobs[identifier] = {"owner": owner, "created": time.time(), "status": "queued", "stage": "queued", "worker": worker,
                            "dataset_snapshot": {"filename": dataset.name, "sha256": dataset.sha256},
                            "dataset_id": body.dataset_id, "config": body.model_dump(), "result": None, "error": None}
    def execute():
        def stop_training_clock(job):
            started = job.pop("training_started", None)
            if started is not None:
                job["training_elapsed_s"] = round(time.perf_counter() - started, 3)

        def finish(**updates):
            with lock:
                finished = time.time()
                job = jobs.get(identifier)
                if not job or job["status"] == "cancelled":
                    return
                stop_training_clock(job)
                if updates.get("result") is not None and "training_elapsed_s" in job:
                    updates["result"]["training_elapsed_s"] = job["training_elapsed_s"]
                job.update(created=finished, **updates)
                job.pop("worker", None)
                if body.dataset_id in datasets:
                    datasets[body.dataset_id]["created"] = finished
        def progress(stage):
            with lock:
                job = jobs.get(identifier)
                if not job or job["status"] != "running":
                    return
                if stage == "pann_training":
                    if "training_started" not in job:
                        job["training_started"] = time.perf_counter()
                else:
                    stop_training_clock(job)
                job["stage"] = stage
        with lock:
            if jobs.get(identifier, {}).get("status") != "queued":
                return
            jobs[identifier]["status"] = "running"
        try:
            result = worker.run("identify", dataset, body.mapping, body.options, progress=progress)
            finish(status="complete", stage="complete", result=result)
        except Stopped:
            return
        except Exception as exc:
            # No raw stack traces / server paths in API responses.
            error = str(exc) if isinstance(exc, ValueError) else "辨识计算失败，请查看后端日志并检查输入条件。"
            if not isinstance(exc, ValueError):
                import logging
                logging.exception("Identification failure")
            from .pwm_reconstruction import PWMQualityError
            finish(status="failed", error=error, **({'pwm_reconstruction':exc.diagnostics} if isinstance(exc,PWMQualityError) else {}))
    try:
        pool.submit(execute)
    except RuntimeError:
        # A rejected submission must not leave a permanent queued task behind.
        with lock:
            jobs[identifier].update(status="failed", stage="failed", error="辨识任务未能启动，请稍后重试。")
            jobs[identifier].pop("worker", None)
        raise HTTPException(503, "辨识任务未能启动，请稍后重试。")
    return {"job_id": identifier, "status": "queued"}


@app.post("/api/identify", status_code=202)
async def fit_route(body: FitRequest, owner: str = Depends(foreground)):
    throttle(owner, "fit", 6)
    return start_fit(body, owner)


@app.get("/api/jobs/active")
def active_job(owner: str = Depends(session)):
    """Recover a lost submission response without creating another job."""
    with lock:
        for identifier, job in jobs.items():
            if job["owner"] == owner and job["status"] in ("queued", "running"):
                return {"job": {"job_id": identifier, "status": job["status"],
                                "device_workspace": job.get("config", {}).get("device_workspace", "")}}
    return {"job": None}


@app.post("/api/tasks/stop")
async def stop_current_tasks(owner: str = Depends(session), x_task_batch: uuid.UUID | None = Header(None)):
    """Stop work owned by this conversation, even if a submission response was lost."""
    with lock:
        if x_task_batch:
            stopped_batches[owner, x_task_batch] = time.time() + TTL
        workers = []
        for job in jobs.values():
            if job["owner"] != owner or "worker" not in job:
                continue
            started = job.pop("training_started", None)
            if started is not None:
                job["training_elapsed_s"] = round(time.perf_counter() - started, 3)
            job.update(status="cancelled", stage="cancelled", created=time.time())
            workers.append((job, job["worker"]))
    requests = list(foreground_tasks.get(owner, ()))
    for task in requests:
        task.cancel()
    agents = agent_tasks.stop_active(owner)
    manuals = manual_import.stop_active(owner)
    direct = list(direct_simulations.get(owner, ()))
    for stopped in direct:
        stopped.set()
    external = plecs_bridge.cancel_work(owner) + len(direct)
    await asyncio.gather(*(asyncio.to_thread(worker.stop) for _, worker in workers))
    if agents or manuals or requests:
        await asyncio.gather(*agents, *manuals, *requests, return_exceptions=True)
    with lock:
        for job, _ in workers:
            job.pop("worker", None)
    return {"status": "stopped", "external_plecs_unconfirmed": external}


@app.get("/api/jobs/{identifier}")
def get_job(identifier: str, owner: str = Depends(session)):
    with lock:
        job = jobs.get(identifier)
        if not job or job["owner"] != owner:
            raise HTTPException(404, "任务不存在或已过期。")
        return {"job_id": identifier, "status": job["status"], "stage": job.get("stage"),
                "elapsed_s": max(0., time.time() - job["created"]) if job["status"] in ("queued", "running") else None,
                "training_elapsed_s": (round(time.perf_counter() - job["training_started"], 3)
                                       if "training_started" in job else job.get("training_elapsed_s")),
                "result": job["result"], "error": job["error"],
                "pwm_reconstruction": job.get("pwm_reconstruction")}


@app.get("/api/experiments")
def completed_experiments(owner: str = Depends(session)):
    """Backfill completed jobs that predate durable browser run snapshots."""
    with lock:
        runs = []
        device_jobs = {}
        for identifier, job in jobs.items():
            if job["owner"] != owner or job["status"] != "complete":
                continue
            if device := job.get("config", {}).get("device_workspace"):
                device_jobs[identifier] = device
            dataset = job.get("dataset_snapshot")
            if not dataset:
                cached = datasets.get(job["dataset_id"])
                data = cached["data"] if cached and cached["owner"] == owner else None
                dataset = {"filename": data.name if data else job["result"].get("filename", ""),
                           "sha256": data.sha256 if data else job["result"].get("file_sha256", "")}
            result = compact(job["result"])
            result = json.loads(json.dumps(result))
            pann = result.get("diagnostics", {}).get("pann", {})
            pann.pop("history", None)
            pann.pop("epoch_history", None)
            runs.append({"id": identifier, "created": int(job["created"]*1000),
                         "updated": 0, "dataset": dataset, "result": result, "ground_truth": None})
        return {"experiments": runs, "device_jobs": device_jobs}


def local_plecs_access(request):
    check_local_plecs_access(request.client.host if request.client else None, request.headers.get('origin'))


def check_local_plecs_access(host, origin):
    if hosted() or host not in {'127.0.0.1', '::1', 'testclient'}:
        raise HTTPException(403, '本地 PLECS 功能需要连接本机后端。')
    if origin and origin.rstrip('/') not in origins:
        raise HTTPException(403, '不允许的页面来源')


class PlecsSettings(BaseModel):
    executable: str = Field(default="", max_length=1000)
    model_directory: str = Field(default='', max_length=1000)
    analysis_binding: simulation_analysis.Binding | None = None


@app.post('/api/bridge/pair')
def pair_bridge(body: PlecsSettings | None = None, owner: str = Depends(session)):
    throttle(owner, 'bridge-pair', 3)
    return {**plecs_bridge.pair(owner,body.model_dump() if body else None), "command":companion_command(owner)}


@app.get('/api/bridge/status')
def bridge_status(owner: str = Depends(session)):
    return plecs_bridge.status(owner)


@app.post('/api/bridge/settings')
def bridge_settings(body: PlecsSettings, owner: str = Depends(session)):
    try:
        return plecs_bridge.settings(owner, body.model_dump())
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@app.post('/api/bridge/claim')
def bridge_claim(owner: str = Depends(session), x_bridge_token: str = Header(...)):
    try:
        return plecs_bridge.claim(owner, x_bridge_token)
    except ValueError:
        raise HTTPException(401, 'Invalid bridge credential')


@app.post('/api/bridge/heartbeat')
def bridge_heartbeat(owner: str = Depends(session), x_bridge_token: str = Header(...), job_id: uuid.UUID | None = None):
    try:
        return plecs_bridge.heartbeat(owner,x_bridge_token, job_id.hex if job_id else None)
    except ValueError:
        raise HTTPException(401, 'Invalid bridge credential')


class BridgeResult(BaseModel):
    result: dict


@app.post('/api/bridge/complete/{identifier}')
def bridge_complete(identifier: str, body: BridgeResult, owner: str = Depends(session), x_bridge_token: str = Header(...)):
    try:
        return plecs_bridge.complete(owner, x_bridge_token, identifier, body.result)
    except plecs_bridge.InvalidCredential:
        raise HTTPException(401, 'Invalid bridge credential')
    except ValueError as exc:
        raise HTTPException(409, str(exc))


@app.get('/api/plecs/settings')
def get_plecs_settings(request: Request, owner: str = Depends(session)):
    local_plecs_access(request)
    return plecs_local.settings(owner)


@app.get('/api/plecs/status')
def local_plecs_status(request: Request, owner: str = Depends(session)):
    local_plecs_access(request)
    return {'ready':plecs_local.listening()}


class LocalCsvSelection(BaseModel):
    relative_path: str = Field(min_length=1,max_length=4096)
    id: str = Field(pattern=r'^local-csv:[a-f0-9]{64}$')


@app.post('/api/local-csv/file')
def selected_csv(body: LocalCsvSelection, request: Request, owner: str = Depends(session)):
    local_plecs_access(request)
    throttle(owner,'local-csv',16)
    try:
        raw = local_csv.read(owner,body.relative_path,body.id)
    except (ValueError,OSError) as exc:
        raise HTTPException(422,'所选 CSV 已变化、不可读或超出限制，请重新搜索。') from exc
    return Response(raw,media_type='text/csv',headers={'Cache-Control':'no-store'})


@app.post('/api/plecs/settings')
def set_plecs_settings(body: PlecsSettings, request: Request, owner: str = Depends(session)):
    local_plecs_access(request)
    try:
        plecs_local.configure(owner, body.executable, body.model_directory)
        state = plecs_local.settings(owner)
        state['analysis_binding'] = body.analysis_binding.model_dump() if body.analysis_binding else None
        state['direct_access'] = True
        plecs_local.save(owner,state)
        return state
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@app.post("/api/chat")
async def chat_route(body: ChatRequest, request: Request, owner: str = Depends(foreground)):
    return await chat_runner(request, owner)(body)


def chat_runner(request, owner):
    # Durable work outlives the HTTP request. Capture only access-check inputs,
    # so Starlette's raw and decoded request body can be released after the POST.
    return partial(run_chat, owner=owner, host=request.client.host if request.client else None,
                   origin=request.headers.get('origin'))


async def run_chat(body, *, owner, host, origin):
    throttle(owner, "chat", 10)
    control_cache = None
    model_context = json.dumps([body.dataset_id, body.result_id if body.saved_result else None, body.circuit_filename], ensure_ascii=False)
    pending_help = {}
    def uses_bridge():
        if not hosted() and host in {'127.0.0.1','::1','testclient'}:
            if plecs_local.settings(owner).get('direct_access'):
                return False
        return plecs_bridge.status(owner)['paired']
    async def invoke(name, arguments=None):
        nonlocal control_cache
        try:
            if name == 'search_local_csv':
                check_local_plecs_access(host,origin)
                return await run_in_threadpool(local_csv.search,owner,**(arguments or {}))
            if name == 'verify_local_csv_selection':
                check_local_plecs_access(host,origin)
                return await run_in_threadpool(local_csv.verify_selection,owner,**arguments)
            if name == 'get_diagnostic_evidence':
                from .agent_policy import evidence
                job = jobs.get(body.result_id)
                if (job and job['owner']==owner and job['status']=='complete'
                    and job['config']['options']==body.options.model_dump()
                    and job['config']['mapping']==(body.mapping.model_dump() if body.mapping else None)
                    and (not body.saved_result or (
                        job['result'].get('file_sha256')==body.saved_result.dataset.sha256
                        and job['result'].get('parameters')==body.saved_result.result.get('parameters')))):
                    return evidence({**with_ground_truth(job['result'],body.ground_truth),'result_id':body.result_id})
                return evidence(await invoke('get_identification_result'))
            if name == 'evaluate_plecs_experiment':
                with lock:
                    if any(job['status'] in {'queued','running'} for job in jobs.values()):
                        return {'status':'unavailable','error':'等待正在运行的辨识任务完成后再评价仿真对照。'}
                identifier = (arguments or {}).get('experiment_id','')
                settings = plecs_bridge.settings(owner) if uses_bridge() else plecs_local.settings(owner)
                simulation_analysis.confirm_binding(owner,identifier,body.result_id,settings.get('analysis_binding'))
                return await simulation_analysis.evaluate_async(owner,identifier,body.result_id)
            if name == 'read_plecs_evaluation':
                return simulation_analysis.saved_evaluation(owner,(arguments or {}).get('experiment_id',''),body.result_id)
            if name == 'get_plecs_job_result':
                received = plecs_bridge.result(owner,(arguments or {}).get('job_id',''),model_context)
                if received['status']=='completed':
                    source = received['payload']
                    if source.get('result_id') != body.result_id:
                        raise ValueError('Simulation belongs to a different identification result')
                    from .schemas import FitOptions
                    return simulation_analysis.ingest(owner,received['result'],FitOptions.model_validate(source['fit_options']),
                        source.get('settings',{}).get('analysis_binding'),await invoke('get_identification_result'))
                return {k:v for k,v in received.items() if k not in {'payload','result'}}
            if name in plecs_bridge.TOOLS:
                payload = {'tool':name,'arguments':arguments or {},'context':model_context,
                           'result_id':body.result_id,'fit_options':body.options.model_dump()}
                remote = uses_bridge()
                settings = {}
                if not remote and not local_files:
                    if hosted() or host not in {'127.0.0.1','::1','testclient'}:
                        output = {'status':'unconfigured','error_code':'bridge_unpaired',
                                  'error':'云端尚未配对本机连接器。请在当前会话的连接设置中生成配对码。'}
                        return connection_outcome(name,output,pending_help)
                    check_local_plecs_access(host,origin)
                try:
                    if remote:
                        settings = plecs_bridge.settings(owner)
                        payload['settings'] = settings
                        output = await plecs_bridge.dispatch(owner,payload)
                    else:
                        settings = plecs_local.settings(owner)
                        if name == "run_plecs_experiment":
                            stopped = threading.Event()
                            direct_simulations[owner].add(stopped)
                            try:
                                output = await asyncio.to_thread(plecs_execution.execute,owner,payload,stopped)
                            finally:
                                stopped.set()
                                direct_simulations[owner].discard(stopped)
                                if not direct_simulations[owner]:
                                    direct_simulations.pop(owner, None)
                        else:
                            output = await run_in_threadpool(plecs_execution.execute,owner,payload)
                except (ValueError,OSError) as exc:
                    output = {'status':'failed','error':str(exc)}
                output = connection_outcome(name,output,pending_help,settings.get('executable',''))
                if name == 'run_plecs_experiment':
                    output = simulation_analysis.ingest(owner,output,body.options,settings.get('analysis_binding'),await invoke('get_identification_result'))
                return output
            if name == 'run_diagnostic_controls':
                if control_cache is not None:
                    return control_cache
                if not body.enable_diagnostic_controls:
                    return {'status':'unavailable','error':'本次未启用数值诊断对照。'}
                current = await invoke('get_identification_result')
                if not current or current.get('error'):
                    return {'status':'unavailable','error':'当前结果无效，未运行对照。'}
                if current.get('options', {}).get('mode') == 'FULL_STAGE':
                    return {'status':'unavailable','error':'完整功率级使用模型上电初态，两状态窗口初值交换不适用。'}
                source, source_id = current, body.result_id
                with lock:
                    if current.get('method') != 'pann':
                        match = next(((key,job) for key,job in reversed(list(jobs.items())) if job['owner']==owner
                            and job['status']=='complete' and compatible(current,job['result'])),None)
                        if not match:
                            return {'status':'unavailable','error':'没有同 CSV、区间和模型配置的已完成 PANN 结果。请先完成 PANN 辨识；本次未重新训练。'}
                        source_id, source_job = match
                        source = source_job['result']
                    stored = next((item for item in datasets.values() if item['owner']==owner and
                                   item['data'].sha256==source.get('file_sha256')),None)
                    if not stored:
                        return {'status':'unavailable','error':'原始 CSV 不在当前后端缓存中；请恢复或重新上传原文件后再分析。'}
                    data = stored['data']
                    if any(j['status'] in ('queued','running') for j in jobs.values()):
                        return {'status':'unavailable','error':'后端有辨识任务正在运行，请完成后再运行诊断对照。'}
                reference_data, reference_error = None, None
                if body.diagnostic_reference:
                    try:
                        reference_data = get_dataset(body.diagnostic_reference.dataset_id,owner)
                    except HTTPException:
                        reference_error = '已选参考 CSV 不可用或已过期，请重新上传并确认。'
                if not diagnostic_slot.acquire(blocking=False):
                    return {'status':'unavailable','error':'另一个诊断对照正在运行，请稍后重试。'}
                try:
                    throttle(owner,'diagnostic-controls',6)
                    log_memory('before_diagnostic_controls')
                    control_cache = await compute("diagnostics",data,source,result_id=body.result_id,
                        source_id=source_id,reference=reference_data)
                    if reference_error:
                        control_cache['reference']={'status':'rejected','reason':reference_error}
                finally:
                    diagnostic_slot.release()
                    log_memory('after_diagnostic_controls')
                return control_cache
            if name == "get_waveform_summary":
                if not body.dataset_id or not body.mapping:
                    return None
                return await run_in_threadpool(analyze, get_dataset(body.dataset_id, owner), body.mapping, include_chart=False)
            if name == "get_identification_result":
                if not body.result_id:
                    return None
                if body.saved_result:
                    # User's persisted experiment snapshot, not a newly computed job.
                    return compact({**with_ground_truth(body.saved_result.result, body.ground_truth),
                                    "result_id": body.result_id, "result_source": "saved_conversation_snapshot"})
                job = jobs.get(body.result_id)
                if not job or job["owner"] != owner or job["dataset_id"] != body.dataset_id or job["status"] != "complete":
                    return None
                if job["config"]["mapping"] != (body.mapping.model_dump() if body.mapping else None) or job["config"]["options"] != body.options.model_dump():
                    return None
                return compact({**with_ground_truth(job["result"], body.ground_truth), "result_id": body.result_id})
            if name == "start_identification":
                if not body.identification_enabled:
                    return {"error": "请先点击左侧“进入参数辨识”，确认基本信息后再执行辨识。"}
                if not body.dataset_id or not body.mapping:
                    return {"error": "请先上传并确认 CSV 列映射。"}
                throttle(owner, "fit", 6)
                return start_fit(FitRequest(dataset_id=body.dataset_id, mapping=body.mapping, options=body.options,
                                            device_workspace=body.device_workspace), owner)
        except (KeyError, TypeError, IndexError) as exc:
            if name == 'run_diagnostic_controls':
                return {'status':'unavailable','error':'历史诊断字段不完整，未完成对照。请重新辨识后再分析。'}
            raise
        except (HTTPException, ValueError, OSError) as exc:
            if name == "start_identification" and isinstance(exc, HTTPException) and exc.status_code == 409:
                existing = active_job(owner)["job"]
                if existing:
                    return {**existing, "resumed": True, "configuration_changed": True}
            return {"error": exc.detail if isinstance(exc, HTTPException) else str(exc)}
        return None
    try:
        check_local_plecs_access(host,origin)
        local_files = True
    except HTTPException:
        local_files = False
    response = await chat.answer(body, invoke, local_files=local_files)
    if pending_help:
        kind,executable = pending_help.get('connection') or pending_help['model']
        help_text = manual_help(kind,body.language,executable=executable,owner=owner)
        if response.get('ui_action') or response.get('mode') == 'provider_error':
            response['plecs_manual_help'] = help_text
        else:
            response['answer'] = (response.get('answer','') + '\n\n' + help_text).strip()
    return response


@app.post('/api/agent/tasks')
async def start_agent_task(body: ChatRequest, request: Request, owner: str = Depends(foreground)):
    try:
        return agent_tasks.launch(owner,body,chat_runner(request,owner))
    except ValueError as exc:
        raise HTTPException(409,str(exc))


@app.get('/api/agent/tasks/latest')
def latest_agent_task(owner: str = Depends(session)):
    return {'task':agent_tasks.latest(owner)}


@app.get('/api/agent/tasks/{identifier}')
def get_agent_task(identifier: str, after: int = 0, owner: str = Depends(session)):
    try:
        return agent_tasks.read(owner,identifier,after)
    except ValueError as exc:
        raise HTTPException(404,str(exc))


@app.get('/api/agent/tasks/{identifier}/events')
async def agent_events(identifier: str, after: int = 0, owner: str = Depends(session)):
    try:
        first_snapshot = agent_tasks.read(owner,identifier,after,include_binding=False)
    except ValueError as exc:
        raise HTTPException(404,str(exc))
    async def stream(snapshot):
        cursor = after
        while True:
            for item in snapshot['events']:
                cursor = item['seq']
                yield json.dumps(item,ensure_ascii=False)+'\n'
            if snapshot['state'] not in {'running','terminating'} and len(snapshot['events'])<200:
                yield json.dumps({'kind':'end','data':{'state':snapshot['state'],'result':snapshot['result']}},ensure_ascii=False)+'\n'
                break
            yield '{"kind":"heartbeat","data":{}}\n'
            del snapshot
            await asyncio.sleep(.5)
            snapshot = agent_tasks.read(owner,identifier,cursor,include_binding=False)
    return StreamingResponse(stream(first_snapshot),media_type='application/x-ndjson',headers={'Cache-Control':'no-store','X-Accel-Buffering':'no'})


class AgentInstruction(BaseModel):
    message: str = Field(min_length=1,max_length=4000)


@app.post('/api/agent/tasks/{identifier}/steer')
async def steer_agent(identifier: str, body: AgentInstruction, owner: str = Depends(session)):
    if get_agent_task(identifier,0,owner)['state'] != 'running':
        raise HTTPException(409,'Only running tasks accept instructions')
    try:
        await run_in_threadpool(harness_runtime.steer,identifier,body.message)
        agent_tasks.event(identifier,'instruction',{'text':body.message})
        return {'status':'queued'}
    except ValueError as exc:
        raise HTTPException(409,str(exc))


@app.post('/api/agent/tasks/{identifier}/cancel')
async def cancel_agent(identifier: str, owner: str = Depends(session)):
    current = get_agent_task(identifier,0,owner)
    if current['state'] == 'completed':
        return {'status':'completed','result':current['result']}
    reply = agent_tasks.cancel(owner,identifier)
    if reply['status'] == 'terminating':
        task = agent_tasks.running.get(identifier)
        if task is not None:
            await asyncio.shield(asyncio.gather(task, return_exceptions=True))
        return {'status':get_agent_task(identifier,0,owner)['state']}
    return reply


@app.post('/api/agent/tasks/{identifier}/resume')
async def resume_agent(identifier: str, request: Request, owner: str = Depends(foreground)):
    current = get_agent_task(identifier,0,owner)
    if current['state'] not in {'interrupted','failed'}:
        raise HTTPException(409,'Only interrupted or failed tasks may be resumed')
    try:
        return agent_tasks.launch(owner,None,chat_runner(request,owner),identifier,resume=True)
    except ValueError as exc:
        raise HTTPException(409,str(exc))


@app.post("/api/jobs/{identifier}/analysis-copy")
def copy_analysis(identifier: str, owner: str = Depends(session), target_archive: ArchiveTarget | None = None,
                  x_archive_key: str | None = Header(None)):
    """Copy a completed experiment into a fresh owner; never execute a new fit."""
    throttle(owner, "analysis-copy", 6)
    destination = archive_destination(x_archive_key, target_archive)
    with lock:
        source = jobs.get(identifier)
        if not source or source["owner"] != owner:
            raise HTTPException(404, "实验结果已过期，无法复制到新对话。请重新辨识后再试。")
        if source["status"] != "complete":
            raise HTTPException(409, "请等待辨识完成后再创建分析会话。")
        stored = datasets.get(source["dataset_id"])
        if not stored or stored["owner"] != owner:
            raise HTTPException(404, "实验结果已过期，无法复制到新对话。请重新辨识后再试。")
        if destination and stored.get("archive_account") not in (None, destination[0]):
            raise HTTPException(403, "Archive does not own this dataset")
        copied = json.loads(json.dumps({key: value for key, value in source.items() if key != "worker"}))
    target = str(uuid.uuid4())
    # A temporary analysis copy still belongs to its original archive. Later
    # copies must observe the same recovery code and any intervening clear.
    dataset = add_dataset(zlib.decompress(stored["csv_zlib"]), stored["data"].name, target,
                          destination=destination or (stored.get("archive_account"), None),
                          keep_dataset_id=copied["dataset_id"], copy_source=stored.get("archive_source"))
    with lock:
        if len(jobs) >= 24:
            removable = next((key for key, job in jobs.items() if key != identifier and job["status"] not in ("queued", "running")), None)
            if removable:
                del jobs[removable]
        job_id = uuid.uuid4().hex
        copied.update(owner=target, created=time.time(), dataset_id=dataset["dataset_id"])
        copied["config"]["dataset_id"] = dataset["dataset_id"]
        jobs[job_id] = copied
    return {"session_id": target, "dataset": dataset, "job_id": job_id}


# Version the local interface's scripts and styles just as the Pages build does.
@app.get("/", include_in_schema=False)
@app.get("/index.html", include_in_schema=False)
def frontend_index():
    folder = ROOT / 'frontend'
    def version(match):
        filename = match['file']
        digest = hashlib.sha256((folder/filename).read_bytes()).hexdigest()[:12]
        return f'{match["attr"]}="./{filename}?v={digest}"'
    html = re.sub(r'(?P<attr>src|href)="\./(?P<file>[\w./-]+\.(?:js|css))(?:\?[^"]*)?"',
                  version,(folder/'index.html').read_text(encoding='utf-8'))
    return Response(html,media_type='text/html')


# Local convenience; GitHub Pages deploys only this directory, never backend or .env.
app.include_router(archive.router)
app.mount("/", StaticFiles(directory=ROOT / "frontend", html=True), name="frontend")
# Added last so CORS also wraps auth and payload-limit error responses.
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET", "POST", "DELETE"],
                   expose_headers=["Retry-After"],
                   allow_headers=[APP_TOKEN_HEADER, "Content-Type", "X-Session-ID", "X-Task-Batch", "X-Archive-Key", "X-Archive-Protocol"], allow_credentials=False)
