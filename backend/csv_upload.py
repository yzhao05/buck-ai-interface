"""Decode the optional lossless wire format before parsing, hashing or archiving."""
import zlib

from fastapi import HTTPException, UploadFile
from starlette.concurrency import run_in_threadpool

from .data import CSV_TOO_LARGE, MAX_BYTES


def unpack_csv(raw: bytes) -> bytes:
    stream = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        decoded = stream.decompress(raw, MAX_BYTES + 1)
    except zlib.error as exc:
        raise HTTPException(422, "CSV 压缩数据损坏，请重新导入原文件。") from exc
    if len(decoded) > MAX_BYTES:
        raise HTTPException(413, CSV_TOO_LARGE)
    if not stream.eof or stream.unused_data:
        raise HTTPException(422, "CSV 压缩数据损坏，请重新导入原文件。")
    return decoded


async def read_csv_upload(file: UploadFile) -> bytes:
    raw = await file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise HTTPException(413, "上传请求超过服务端大小限制。")
    if file.content_type == "application/vnd.buck.csv+gzip":
        return await run_in_threadpool(unpack_csv, raw)
    return raw
