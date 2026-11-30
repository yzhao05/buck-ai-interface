"""JSON-only bridge for an explicitly configured local PyTorch interpreter."""
import json
import sys
from types import SimpleNamespace

import numpy as np

from .pann_adapter import refine


def main():
    data = json.load(sys.stdin)
    if "full_stage" in data:
        from .pann_full_stage import train_model
        parameters, diagnostics = train_model(**data["full_stage"])
    else:
        parameters, diagnostics = refine(np.asarray(data["train"]), np.asarray(data["initial"]), SimpleNamespace(**data["options"]))
    print(json.dumps({"parameters": parameters.tolist(), "diagnostics": diagnostics}, ensure_ascii=True))


if __name__ == "__main__":
    try:
        main()
    except ValueError as exc:
        # Preserve validation and numerical errors across the local JSON bridge.
        print(json.dumps({"training_error": str(exc)}, ensure_ascii=True))
        sys.exit(2)
