"""Locate the experiment and the matching Buck backend from either installation."""
import hashlib
import os
from pathlib import Path


LAB = Path(__file__).resolve().parent
BASE = LAB / "source" / "Buck_PANN_Transfer_C_MeasuredPWM.plecs"


def backend_root():
    override = os.environ.get("BUCK_APP_ROOT")
    if override:
        candidates = [Path(override).resolve()]
    else:
        candidates = [path for parent in LAB.parents for path in (parent, parent / "buck-ai-interface")]
    for path in candidates:
        if (path / "backend" / "fault_diagnosis.py").is_file():
            return path
    raise FileNotFoundError("Set BUCK_APP_ROOT to the checkout containing backend/fault_diagnosis.py.")


def blind_id(stem):
    return "Run_" + hashlib.sha256(("fault-challenge-v1/" + stem).encode()).hexdigest()[:10]
