"""CSV ingestion. Original adaptive time samples are retained for computation."""
import csv
import codecs
import hashlib
import io
import re
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .schemas import Mapping

MAX_BYTES = 32 * 1024 * 1024
CSV_TOO_LARGE = "CSV 原文件超过 32 MiB，请缩短导出区间或降低导出采样密度。"


@dataclass
class Dataset:
    name: str
    frame: pd.DataFrame
    sha256: str


def read_csv(raw: bytes, name: str) -> Dataset:
    if not raw:
        raise ValueError("文件为空，请从 PLECS 重新导出数据。")
    if len(raw) > MAX_BYTES:
        raise ValueError(CSV_TOO_LARGE)
    if b"\x00" in raw:
        raise ValueError("请导出 UTF-8 / GB18030 文本 CSV，不支持二进制或 UTF-16 文件。")
    # Validate incrementally: never retain a decoded copy of the entire file.
    encoding = 'utf-8-sig'
    try:
        decoder = codecs.getincrementaldecoder(encoding)()
        for offset in range(0, len(raw), 65536):
            decoder.decode(raw[offset:offset+65536], final=offset+65536 >= len(raw))
    except UnicodeDecodeError:
        encoding = 'gb18030'
    with io.TextIOWrapper(io.BytesIO(raw), encoding=encoding, newline='') as stream:
        sample = stream.read(8192)
    try:
        delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t").delimiter
    except csv.Error:
        delimiter = ","
    try:
        with io.TextIOWrapper(io.BytesIO(raw), encoding=encoding, newline='') as stream:
            first = next(csv.reader(stream, delimiter=delimiter, strict=True), [])
    except csv.Error as exc:
        raise ValueError("CSV 行格式无效，请检查分隔符、引号及每行的列数。") from exc
    if not 3 <= len(first) <= 32:
        raise ValueError("CSV 表头列数应为 3～32，请检查首行和分隔符。")
    if any(not column.strip() for column in first):
        raise ValueError("CSV 表头含空列名，请给每列命名。")
    if len(first) != len(set(first)):
        raise ValueError("CSV 表头存在重复列名，请为每列使用不同名称。")
    try:
        frame = pd.read_csv(io.BytesIO(raw), encoding=encoding, sep=delimiter)
    except pd.errors.ParserError as exc:
        raise ValueError("CSV 行格式无效，请检查分隔符、引号及每行的列数。") from exc
    # More values than headers can make pandas consume the leading signal(s) as an index.
    if not isinstance(frame.index, pd.RangeIndex):
        raise ValueError("CSV 行格式无效，请检查分隔符、引号及每行的列数。")
    if len(frame) < 30:
        raise ValueError("CSV 至少需要 30 行数据。")
    if len(name) > 150 and name.lower().endswith(".csv"):
        name = name[:146] + name[-4:]
    return Dataset(name[:150], frame, hashlib.sha256(raw).hexdigest())


def suggest_mapping(dataset: Dataset) -> dict:
    cols = list(dataset.frame.columns)
    def find(words):
        return next((c for c in cols if any(w in c.lower() for w in words)), None)
    # The nonideal output terminal and the internal capacitor voltage can both
    # appear in one Scope export. Prefer the terminal even when it is listed last.
    output_voltage = find(["load voltage", "output voltage", "负载电压", "输出端电压", "输出电压"])
    if output_voltage is None:
        output_voltage = next((c for c in cols if re.search(r"(?<![a-z0-9])v_?(out|o)(?![a-z0-9])", c, re.I)), None)
    return {"time": find(["time", "时间"]) or cols[0],
            "current": find(["inductor current", "il", "i_l", "电感电流"]) or cols[1],
            "voltage": output_voltage or find(["capacitor voltage", "vout", "vo", "v_o", "电压"]) or cols[2],
            "pwm": find(["pwm", "gate", "relational", "开关"]),
            "time_unit": "s", "current_unit": "A", "voltage_unit": "V"}


def extract(dataset: Dataset, mapping: Mapping):
    columns = [mapping.time, mapping.current, mapping.voltage]
    if mapping.pwm:
        columns.append(mapping.pwm)
    if len(set(columns)) != len(columns):
        raise ValueError("时间、电流、电压、PWM 必须映射到不同列。")
    if any(c not in dataset.frame.columns for c in columns):
        raise ValueError("所选列不存在，请重新映射 CSV 列。")
    a = dataset.frame[columns].apply(pd.to_numeric, errors="coerce").to_numpy(float)
    if not np.isfinite(a).all():
        raise ValueError("所选列包含缺失、非数值或无穷值，请修正 CSV 后重试。")
    a[:, 0] *= {"s": 1, "ms": 1e-3, "us": 1e-6, "ns": 1e-9}[mapping.time_unit]
    a[:, 1] *= {"A": 1, "mA": 1e-3}[mapping.current_unit]
    a[:, 2] *= {"V": 1, "mV": 1e-3}[mapping.voltage_unit]
    dt = np.diff(a[:, 0])
    if (dt < 0).any():
        raise ValueError("时间必须单调递增；检测到倒序或拼接的多条轨迹，请分开上传。")
    notes = []
    duplicates = int((dt == 0).sum())
    if duplicates:
        keep = np.r_[dt != 0, True]  # PLECS event convention: retain post-event sample.
        a = a[keep]
        notes.append(f"合并 {duplicates} 个重复时间点，保留事件后的最后一行。")
    if len(a) < 30 or a[-1, 0] <= a[0, 0]:
        raise ValueError("有效时间点不足。")
    if mapping.pwm:
        if np.max(np.abs(a[:, 3] - np.round(a[:, 3]))) > 1e-5 or a[:, 3].min() < -1e-5 or a[:, 3].max() > 1.00001:
            raise ValueError("PWM 列必须为 0/1 开关状态；占空比或模拟控制电压不能直接替代。")
        a[:, 3] = np.round(a[:, 3])
    dt = np.diff(a[:, 0])
    if np.max(dt) > 1.05 * np.min(dt):
        notes.append("非均匀时间采样：统计使用时间加权；积分法保留原时间轴，PWM 按前值保持。")
    if not mapping.pwm:
        notes.append("未选择 PWM 列：可分析波形。七参数 CircuitFit 可使用模型闭环。简化模型可在确认电路配置后使用已知控制器重建。")
    return a, notes


def weighted_stats(t, y):
    duration = t[-1] - t[0]
    mean = float(np.trapezoid(y, t) / duration)
    return {"mean": mean, "rms": float(np.sqrt(np.trapezoid(y * y, t) / duration)),
            "min": float(y.min()), "max": float(y.max()), "peak_to_peak": float(np.ptp(y))}


def chart_data(a, predicted=None, limit=2400):
    # Min/max envelope for analog traces; preserve representative transitions.
    if len(a) <= limit:
        idx = np.arange(len(a))
    else:
        selected = {0, len(a) - 1}
        has_gate = a.shape[1] == 4
        points_per_group = 6 + (2 if has_gate else 0) + (4 if predicted is not None else 0)
        groups = max(1, limit // points_per_group)
        sample_edges_by_group = False
        if has_gate:
            edges = np.flatnonzero(np.diff(a[:, 3])) + 1
            sample_edges_by_group = len(edges) > 2 * groups
            if not sample_edges_by_group:
                selected.update(edges.tolist())
        for group in np.array_split(np.arange(len(a)), groups):
            for col in (1, 2):
                selected.update([int(group[np.argmin(a[group, col])]), int(group[np.argmax(a[group, col])])])
            if predicted is not None:
                for col in (0, 1):
                    values = predicted[group, col]
                    selected.update((int(group[np.argmin(values)]), int(group[np.argmax(values)])))
            if sample_edges_by_group:
                edges = np.flatnonzero(np.diff(a[group, 3]))[:2]
                selected.update(group[edges + 1].tolist())
            selected.add(int(group[0]))
            selected.add(int(group[-1]))
        idx = np.array(sorted(selected))
    result = {"time_s": a[idx, 0].tolist(), "current_A": a[idx, 1].tolist(),
              "voltage_V": a[idx, 2].tolist(), "display_points": len(idx),
              "original_points": len(a), "decimated": len(idx) < len(a)}
    if a.shape[1] == 4:
        result["pwm"] = a[idx, 3].tolist()
    if predicted is not None:
        result["predicted_current_A"] = predicted[idx, 0].tolist()
        result["predicted_voltage_V"] = predicted[idx, 1].tolist()
    return result


def waveform_screen(a):
    """Describe excitation and a sustained quiet current tail on the original time axis."""
    t, current, voltage = a[:, :3].T
    threshold = max(1e-9, 0.001 * float(np.max(np.abs(current))))
    active = np.flatnonzero(np.abs(current) > threshold)
    start = int(active[-1]) + 1 if active.size else 0
    flags = []
    evidence = {"flags": flags, "near_zero_threshold_A": threshold}
    if start < len(t):
        duration = float(t[-1] - t[start])
        share = duration / float(t[-1] - t[0])
        evidence["current_tail"] = {"start_s": float(t[start]), "duration_s": duration, "time_fraction": share,
                                    "samples": len(t) - start, "voltage_change_V": float(voltage[-1] - voltage[start])}
        if not active.size:
            flags.append("current_near_zero_throughout")
        elif share >= 0.10 and len(t) - start >= 5:
            flags.append("sustained_near_zero_current_tail")
        if a.shape[1] == 4:
            evidence["current_tail"]["gate_transitions"] = int(np.count_nonzero(np.diff(a[start:, 3])))
    if active.size and np.ptp(current) == 0:
        flags.append("constant_current")
    if np.ptp(voltage) == 0:
        flags.append("constant_voltage")
    if a.shape[1] == 4 and np.ptp(a[:, 3]) == 0:
        flags.append("constant_measured_gate")
    return evidence


def analyze(dataset: Dataset, mapping: Mapping, *, include_chart=True):
    a, notes = extract(dataset, mapping)
    t = a[:, 0]
    tail = a[t >= t[0] + 0.8 * (t[-1] - t[0])]
    result = {"filename": dataset.name, "sha256": dataset.sha256, "rows": len(a),
              "start_s": float(t[0]), "end_s": float(t[-1]), "duration_s": float(t[-1] - t[0]),
              "dt_min_s": float(np.diff(t).min()), "dt_max_s": float(np.diff(t).max()),
              "current": weighted_stats(t, a[:, 1]), "voltage": weighted_stats(t, a[:, 2]),
              "tail_current": weighted_stats(tail[:, 0], tail[:, 1]) if len(tail) > 1 else None,
              "tail_voltage": weighted_stats(tail[:, 0], tail[:, 2]) if len(tail) > 1 else None,
              "tail_note": "最后 20% 时间段的统计，未自动认定为稳态。", "warnings": notes,
              "waveform_screen": waveform_screen(a)}
    if include_chart:
        result["chart"] = chart_data(a)
    if a.shape[1] == 4:
        rises = t[1:][np.diff(a[:, 3]) > 0.5]
        result["pwm"] = {"rising_edges": len(rises),
                         "frequency_hz": float(1 / np.median(np.diff(rises))) if len(rises) > 1 else None,
                         "mean_duty": float(np.sum(a[:-1, 3] * np.diff(t)) / (t[-1] - t[0]))}
    return result
