"""Loopback-only fixture for browser-comparison-v2.cjs. No live model or user archive."""
import asyncio
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import time
import uuid
import zipfile

import dotenv
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def reply(**data):
    print("V2 " + json.dumps(data, allow_nan=False), flush=True)


def native_pair(tmp):
    """Two noiseless traces with different constant ESRs and no sudden event."""
    import numpy as np
    from backend.full_stage_circuit import simulate

    ticks = np.arange(0, 180001, 100)
    edges = ticks[(ticks % 10000 == 0) | (ticks % 10000 == 4500)]
    ticks = np.sort(np.r_[ticks, edges[1:] - 2])
    t, gate = ticks * 1e-9, (ticks % 10000 < 4500).astype(float)
    files = []
    for name, esr in (("A.csv", .17), ("B.csv", .24)):
        params = [53e-6, .27, 51e-12, 385e-6, esr, 19e-9, .07]
        y = simulate(t, gate, 28, 6, params, 100000)
        path = tmp / name
        np.savetxt(path, np.column_stack((t, y, gate)), delimiter=",", header="time,iL,vo,pwm", comments="")
        files.append((path, None))
    return files


def prepare(root, tmp):
    fits = {r["id"]: r for r in map(json.loads, (root / "Buck_plus_local_v2/inputs/refit.jsonl").read_bytes().splitlines())}
    test = fits["Run_41b28dfefa8297"]
    ref = fits[test["reference_path"]]
    assert ref["sha256"] == test["reference_sha256"]
    pair = []
    with zipfile.ZipFile(root / "Buck_plus_upload/holdout/BuckLab_90plus6_CSV.zip") as z:
        for name, item, path in [("A.csv", ref, test["reference_path"]),
                                 ("B.csv", test, "G05/10_Run_41b28dfefa8297.csv")]:
            raw = z.read(path)
            assert hashlib.sha256(raw).hexdigest() == item["sha256"] and item["fit"]["valid"]
            file = tmp / name
            file.write_bytes(raw)
            pair.append((file, item))
    return pair


def seed(owner, pair):
    """Restore previous 7-parameter estimates for this exact browser session and pair."""
    from backend import main
    from backend.data import read_csv, suggest_mapping
    from backend.schemas import Mapping
    from test_fault_v2_fit import native_result

    uuid.UUID(owner)
    runs = []
    for i, (path, item) in enumerate(pair):
        dataset = read_csv(path.read_bytes(), path.name)
        assert dataset.sha256 == item["sha256"]
        mapping = Mapping(**suggest_mapping(dataset))
        fit = item["fit"]
        result = native_result(dataset, mapping, fit, vin=fit["vin_est_V"], resistance_ohm=fit["load_est_ohm"])
        result["filename"] = path.name
        job_id = str(uuid.uuid4())
        metadata = {"filename": path.name, "sha256": dataset.sha256}
        created = time.time() - 1 + i
        with main.lock:
            main.jobs[job_id] = dict(owner=owner, created=created, status="complete", result=result,
                                     dataset_id=str(uuid.uuid4()), dataset_snapshot=metadata, error=None)
        runs.append(job_id)
    return runs


async def serve(tmp):
    os.environ.update(APP_ENV="test", APP_ACCESS_TOKEN="", ARCHIVE_DIR=str(tmp / "archive"),
                      AGENT_RUNTIME_DIR=str(tmp / "agent"), DEEPSEEK_API_KEY="local-test-only",
                      PYTHON_DOTENV_DISABLED="1")
    dotenv.load_dotenv = lambda *args, **kwargs: False
    connect = socket.socket.connect

    def loopback(sock, addr):
        if not ipaddress.ip_address(addr[0]).is_loopback:
            raise RuntimeError("non-local connection refused")
        return connect(sock, addr)

    socket.socket.connect = loopback
    from backend import main, harness_runtime, manual_import
    manual_import.database = lambda: tmp / "manuals.sqlite3"
    harness_runtime.ROOT = tmp / "harness"
    calls = []

    async def model(messages, tools, invoke, budget):
        names = [t["function"]["name"] for t in tools]
        if "lookup_fault" in names:
            info = json.loads(messages[-1]["content"])
            ids = info["review_ids"]
            # Use genuine tool receipts on both turns. First try an excluded ID,
            # then confirm the retained hypothesis with its legacy spelling.
            wrong = not calls
            lookup = await invoke("lookup_fault", {"fault_ids": ["C02", "F07"]})
            a, b = (entry["fit"]["parameters"] for _, entry in pair)
            assert len(a) == len(b) == 7
            for key, value in a.items():
                expected = dict(A=value, B=b[key], change_pct=100*(b[key]/value-1))
                assert info["metrics"]["pann." + key] == expected
            calls.append(dict(kind="review", ids=ids, cards=lookup["fault_ids"],
                              source=info["pann_source"], pann=info["pann_status"]))
            return json.dumps(dict(status="decided", fault_id="F07" if wrong else "capacitor_esr",
                                   summary="Rejected proposal" if wrong else "ESR increase",
                                   support=["Terminal resistance ratio exceeds 2.5."], contradictions=[],
                                   next_check="Repeat measurement.", evidence_ids=["port_r_ratio", "pann.rC_ohm"],
                                   source_ids=lookup["source_ids"]))
        calls.append(dict(kind="explanation", tools=names))
        return "V2 offline explanation for the selected comparison."

    harness_runtime.run = model
    native = "--native" in sys.argv
    pair = native_pair(tmp) if native else prepare(Path(os.environ["BUCK_V2_OUTPUTS"]), tmp)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        config = uvicorn.Config(main.app, log_level="error", access_log=False, lifespan="off")
        server = uvicorn.Server(config)
        serving = asyncio.create_task(server.serve(sockets=[sock]))
        while not server.started:
            if serving.done():
                await serving
                raise RuntimeError("server did not start")
            await asyncio.sleep(.05)
        reply(base="http://127.0.0.1:" + str(sock.getsockname()[1]), files=[str(p) for p, _ in pair])
        try:
            while line := await asyncio.to_thread(sys.stdin.readline):
                msg = json.loads(line)
                if msg.get("seed"):
                    ids = seed(msg["seed"], pair)
                    reply(ids=ids)
                elif "bad_training" in msg:
                    # Training error is server-side only. A browser cannot waive the gate.
                    with main.lock:
                        metrics = main.jobs[ids[1]]["result"]["training_metrics"]
                        metrics["current_nrmse_pct"] = (5.1 if msg["bad_training"] else
                                                       pair[1][1]["fit"]["train_nrmse_pct"]["iL"])
                    reply(updated=True)
                else:
                    reply(calls=calls)
        finally:
            server.should_exit = True
            await serving


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="buck-v2-e2e-") as directory:
        asyncio.run(serve(Path(directory)))
