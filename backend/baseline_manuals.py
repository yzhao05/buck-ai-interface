"""L/C knowledge references saved separately from the seven replay values."""
import re
from typing import Literal

from pydantic import Field

from .schemas import StrictModel


class ManualLimit(StrictModel):
    manual_id: str = Field(min_length=1, max_length=80)
    part_id: str | None = Field(default=None, max_length=180)
    decrease_pct: float = Field(gt=0, le=100, allow_inf_nan=False, strict=True)
    increase_pct: float = Field(gt=0, le=10000, allow_inf_nan=False, strict=True)
    esr_increase_pct: float | None = Field(default=None, gt=0, le=10000, allow_inf_nan=False, strict=True)
    basis: Literal["engineering", "fra_low", "fra_standard"] = "engineering"


class ManualLimits(StrictModel):
    L: ManualLimit | None = None
    C: ManualLimit | None = None


def catalogue():
    from .knowledge import knowledge_index
    docs, _ = knowledge_index()
    groups = {}
    # Only component references. Exclude PSU, troubleshooting and converter manuals.
    known = {**dict.fromkeys(("01", "02", "03", "04", "05", "06"), "C"),
             **dict.fromkeys(("07", "08", "09"), "L")}
    for doc in docs.values():
        mid = doc.get("manual_id")
        if doc.get("kind") != "manual" or not mid:
            continue
        if mid not in known and not mid.startswith("pdf-"):
            continue
        groups.setdefault(mid, []).append(doc)
    result = {"L": [], "C": []}
    for mid, rows in groups.items():
        head = next((d for d in rows if d["id"] == "manual-"+mid), rows[0])
        kind = known.get(mid)
        if not kind:
            # Only suggest imported documents with an unambiguous component family.
            title = head["source_file"]+" "+" ".join(d["title"] for d in rows)
            found = [k for k, pat in [("L", r"电感|inductor|inductance|choke"),
                                      ("C", r"电容|capacitor|capacitance")] if re.search(pat, title, re.I)]
            if len(found) != 1:
                continue
            kind = found[0]
        item = dict(id=mid, title=head["title"], file=head["source_file"],
                    locator=head["locator"], note=head["content"].split("\n", 1)[-1].split("\n")[0][:350],
                    parts=[])
        for d in rows:
            if not d["id"].endswith("-spec"):
                continue
            text = d["content"].split("\n", 1)[-1]
            spec = re.search(r"^nominal (L|capacitance) = ([\d.]+) [µμu]([HF])\b", text, re.M)
            if not spec or spec[3] != ("H" if kind == "L" else "F"):
                continue
            voltage = re.search(r"^rated voltage = ([\d.]+) V\b", text, re.M)
            item["parts"].append(dict(id=d["id"], name=text.splitlines()[0], value=float(spec[2]),
                                      voltage=float(voltage[1]) if voltage else None, locator=d["locator"]))
        result[kind].append(item)
    return result


def checked_limits(limits):
    if not limits or not (limits.L or limits.C):
        return {}
    choices = catalogue()
    for key in ("L", "C"):
        rule = getattr(limits, key)
        if not rule:
            continue
        manual = next((d for d in choices[key] if d["id"] == rule.manual_id), None)
        if not manual or (key == "L" and rule.esr_increase_pct is not None):
            raise ValueError("Invalid component manual or ESR limit")
        part = next((p for p in manual["parts"] if p["id"] == rule.part_id), None)
        if rule.part_id and not part:
            raise ValueError("Part does not belong to the selected manual")
        if rule.basis != "engineering":
            low = rule.basis == "fra_low"
            bound = 30 if low else 25
            if (key != "C" or rule.manual_id != "02" or
                    rule.decrease_pct != bound or rule.increase_pct != bound or
                    (part and part["voltage"] and (part["voltage"] <= 10) != low)):
                raise ValueError("Inconsistent FR-A endurance limit")
    return limits.model_dump(exclude_none=True)
