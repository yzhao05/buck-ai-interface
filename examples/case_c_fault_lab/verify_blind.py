"""Run inference without case names, then unblind and report both event-time challenges."""
import argparse
import hashlib
import json
import sys
from lab_paths import LAB, backend_root, blind_id as alias
sys.path.insert(0, str(backend_root()))
from backend.data import read_csv, suggest_mapping
from backend.fault_diagnosis import LIBRARY, diagnose
from backend import fault_diagnosis
from backend.schemas import Mapping
from pathlib import Path

GROUPS = {"blind": 403, "blind_phase": 428}
NAMES = {
    "healthy": "健康状态", "output_load_step": "负载突增",
    "mosfet_short": "MOSFET 漏源短路", "mosfet_open": "MOSFET 无法导通",
    "gate_drive_loss": "MOSFET 驱动信号丢失", "gate_source_damage": "MOSFET Vgs 过低",
    "diode_open": "续流二极管开路", "diode_short": "续流二极管短路",
    "capacitor_open": "电容开路", "capacitor_leakage": "电容漏电",
    "capacitor_short": "电容短路", "capacitance_loss": "电容量突降",
    "capacitor_esr": "电容 ESR 突增", "intermittent_contact": "电容接触不良",
    "winding_open": "电感断路", "shorted_turns": "电感内部线圈短路",
    "core_damage": "电感量突降",
}
MEANING = {"normal": "未见异常", "inconclusive": "证据不足", "abnormal": "检测到变化"}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def diagnostic_digest():
    backend = Path(fault_diagnosis.__file__).parent
    digest = hashlib.sha256()
    for name in ("fault_diagnosis.py", "fault_discrimination.py", "fault_features.py", "pann_fault_windows.py",
                 "data.py", "knowledge_base/faults.py", "knowledge_base/fault_profiles.json"):
        digest.update(name.encode()+b"\0")
        digest.update((backend/name).read_text(encoding="utf8").encode("utf8"))
    return digest.hexdigest()


def read(path):
    dataset = read_csv(path.read_bytes(), "signal.csv")
    return dataset, Mapping(**suggest_mapping(dataset))


def predict():
    ref_path = LAB / "reference/healthy_C.csv"
    ref, ref_map = read(ref_path)
    for group in GROUPS:
        rows = {}
        for path in sorted((LAB / group).glob("*.csv")):
            dataset, mapping = read(path)
            rows[path.stem] = {"sha256": dataset.sha256,
                               "prediction": diagnose(dataset, mapping, ref, ref_map)}
        if not rows:
            raise FileNotFoundError(f"No challenge CSVs in {LAB/group}; run batch_plecs.py --all first.")
        payload = {"library_sha256": sha(LIBRARY), "diagnostic_source_sha256": diagnostic_digest(),
                   "reference_sha256": sha(ref_path), "records": rows}
        (LAB / ("predictions_" + group + ".json")).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8")


def label(row):
    if row["status"] != "abnormal":
        return MEANING[row["status"]]
    causes = row["candidates"]
    if not causes:
        return "发现变化，位置未定"
    return "、".join(NAMES[k] for k in causes)


def report(require_browser=False, browser_dir="browser"):
    key = json.loads((LAB / "case_key.json").read_text(encoding="utf8"))
    groups = {}
    lines = ["# 工况 C 的 Buck 器件故障实验", "",
             "在同一健康启动条件下，每次只注入一种故障。输入为 28 V，主负载 6 Ω，开关频率 100 kHz。每份波形长 800 µs，PLECS 内部步长 2 ns。"
             "网页使用绕组电流、输出端电压和 T1 实际门极，与一次独立健康运行按时间比较。", "",
             "## 独立验证", "",
             "用 343 µs 和 463 µs 两批注入记录建立波形特征库。F08「MOSFET 无法导通」的早期标定在 343 µs 遇到原生求解器过零失败，改到 344 µs，保持电路和 2 ns 步长。"
             "随后对匿名波形逐份推断，保存预测后才按答案表统计。403 µs 和 428 µs 相差 2.5 个开关周期，后者相对前者错开半个周期。器件值、控制器和故障强度沿用工况 C。", "",
             "| 注入时刻 | 故障组检测到变化 | 返回候选包含注入类型 | 注入类型为唯一候选 | 健康状态 | 负载突增 |",
             "|---|---|---|---|---|---|"]
    for group, event in GROUPS.items():
        payload = json.loads((LAB / ("predictions_" + group + ".json")).read_text(encoding="utf8"))
        assert payload["library_sha256"] == sha(LIBRARY)
        if payload.get("diagnostic_source_sha256") != diagnostic_digest():
            raise ValueError(f"Stale {group} predictions. Run verify_blind.py predict for the current detector.")
        assert payload["reference_sha256"] == sha(LAB / "reference/healthy_C.csv")
        records = payload["records"]
        assert set(records) == {alias(name) for name in key}
        rows = {}
        for stem, item in key.items():
            trial = records[alias(stem)]
            assert trial["sha256"] == sha(LAB / group / (alias(stem) + ".csv"))
            rows[item["code"]] = trial["prediction"]
        groups[group] = rows
        faults = {k:v for k,v in rows.items() if k not in ("healthy","output_load_step")}
        count = len(faults)
        found = sum(r["status"] == "abnormal" for r in faults.values())
        hit = sum(k in r["candidates"] for k,r in faults.items())
        only = sum(r["candidates"] == [k] for k,r in faults.items())
        lines.append(f"| {event} µs | {found}/{count} | {hit}/{count} | {only}/{count} | "
                     f"{label(rows['healthy'])} | {label(rows['output_load_step'])} |")
        print(group, found, hit, only, label(rows["output_load_step"]))
    lines += ["", "## 逐项实验", "", "括号内为程序根据波形估计的变化起点，单位 µs。单个候选表示它在本特征库内最符合；多候选按相似度排列。", "",
              "| 注入或对照（点开 PLECS） | 403 µs 组（点开 CSV） | 428 µs 组（点开 CSV） |",
              "|---|---|---|"]
    for stem, item in key.items():
        code = item["code"]
        cells = []
        for group in GROUPS:
            answer = groups[group][code]
            t = answer["event_time_s"]
            desc = label(answer) + (f"（{t*1e6:.3f}）" if t is not None else "")
            cells.append(f"[{desc}]({group}/{alias(stem)}.csv)")
        lines.append(f"| [{NAMES[code]}](models/{stem}.plecs) | " + " | ".join(cells) + " |")
    # Independently compare the response from the real browser form with the
    # batch inference, including the exact files and calibration asset in use.
    matched = 0
    seen = 0
    for stem, item in key.items():
        sample = alias(stem)
        record = LAB / browser_dir / (sample + ".json")
        if not record.is_file():
            continue
        seen += 1
        browser = json.loads(record.read_text(encoding="utf8"))
        saved = groups["blind"][item["code"]]
        if (browser["sha256"] == sha(LAB / "blind" / (sample + ".csv"))
            and browser["reference_sha256"] == sha(LAB / "reference/healthy_C.csv")
            and browser["calibration_sha256"] == sha(LIBRARY)
            and all(browser["response"].get(k) == saved[k] for k in ("status","candidates","event_time_s","interpretation"))):
            matched += 1
    if require_browser and matched != len(key):
        raise ValueError(f"Only {matched}/{len(key)} browser records agree with this run.")
    if seen:
        lines += ["", f"403 µs 组共有 {seen} 份浏览器记录。经逐份核对输入、标定库、状态、候选、起点和解释，"
                   f"{matched}/{len(key)} 份与本次盲测一致。[浏览器原始记录]({browser_dir}/)"]
    phase = groups["blind_phase"]
    lines += ["", f"F04「电容接触不良」在 428 µs 组返回 {len(phase['intermittent_contact']['candidates'])} 个候选。"]
    cap_onset = phase["capacitance_loss"]["event_time_s"]
    if cap_onset is not None:
        lines.append(f"同组 C01「电容量突降」在 {cap_onset*1e6:.3f} µs 检出，估计值相对实际断开时刻相差 {cap_onset*1e6-428:+.3f} µs。")
    legacy_paths = {stem: LAB / "legacy" / (alias(stem) + ".json") for stem in key}
    if all(p.is_file() for p in legacy_paths.values()):
        lines.extend(legacy_summary(key, legacy_paths))
    lines += ["", "## 在网页复现", "",
              "1. 将上表任一故障 CSV 作为主波形上传。映射 time（s）、iL（A）、vo（V）、pwm（实际 T1 门极）。",
              "2. 将右栏切换到「波形与辨识结果对比」，选择「突发故障诊断」，在底部展开「器件故障检测」，选择[健康参考 CSV](reference/healthy_C.csv)，确认相同的四列映射。",
              "3. 点击「对比波形并检测故障」，查看变化起点和全部候选。可先比较「MOSFET 无法导通」与「MOSFET 漏源短路」两行，再试「健康状态」和「负载突增」。", "",
              "## 解释范围", "",
              "两份记录应使用相同的电源、负载计划、控制器、初态和起始时刻，前五个开关周期应健康。100 kHz 时按 0.625 µs 分箱，"
              "变化起点反映可分辨的持续偏差。分类需要约 20 个后续开关周期，记录末尾的故障可能只触发报警。", "",
              "开短路采用有限高阻或低阻模拟。F12「MOSFET 驱动信号丢失」与 F13「MOSFET Vgs 过低」在本模型中产生相同的四列波形。"
              "F13 描述一种可能的现象。CSV 只记录数字门极状态，未独立测量栅源电压，无法区分这两项。"
              "F07「电感量突降」也可能由磁芯损伤以外的原因引起。验证覆盖工况 C 的单故障、无附加噪声仿真。", "",
              "[模型接线与导出](模型接线与等效边界.md) · [403 µs 预测](predictions_blind.json) · [428 µs 预测](predictions_blind_phase.json)"]
    if (LAB / "calibration_evidence.json").exists():
        lines.append("[标定记录](calibration_evidence.json)")
    (LAB / "实验结果.md").write_text("\n".join(lines) + "\n", encoding="utf8")


def legacy_summary(key, paths):
    lines = ["", "## 原七参数 PANN 对照", "",
             "403 µs 组所有七个参数留空，训练预算 200 轮，按原规则早停。使用实际门极，前 70% 训练、后 30% 留出。", "",
             "| 实际注入 | 原 PANN 质量 | 完成轮数 | 留出电流 RMSE（A） | 留出电压 RMSE（V） |", "|---|---|---|---|---|"]
    exceed = {}
    for stem, item in key.items():
        path = paths[stem]
        legacy = json.loads(path.read_text(encoding="utf8"))
        assert legacy["sha256"] == sha(LAB / "blind" / (alias(stem)+".csv"))
        m = legacy.get("metrics", {})
        if m:
            exceed[item["code"]] = max(m["current_nrmse_pct"], m["voltage_nrmse_pct"]) > 5
        def metric(field):
            value = m.get(field)
            return f"{value:.4g}" if value is not None else "—"
        quality = legacy.get("quality") or legacy.get("error", "无结果")
        lines.append(f"| [{NAMES[item['code']]}](legacy/{path.name}) | {quality} | "
                     f"{legacy.get('completed_epochs','—')} | {metric('current_rmse_A')} | {metric('voltage_rmse_V')} |")
    fault_flags = {code: flag for code, flag in exceed.items() if code not in ("output_load_step", "healthy")}
    missed = [NAMES[code] for code, flag in fault_flags.items() if not flag]
    lines += ["", f"留出电流或电压 NRMSE 超过 5% 的故障有 {sum(fault_flags.values())}/{len(fault_flags)} 个。"
              f"低于阈值的故障包括{'、'.join(missed) or '无'}。"]
    if "output_load_step" in exceed:
        lines.append(f"T01「负载突增」{'也超限' if exceed['output_load_step'] else '未超限'}。")
    lines += ["", "PANN 用实际门极作为功率级输入。门极停脉冲的故障记录仍可能得到很小的电流和电压残差。"
              "健康记录本身也可能触发弱可辨识或训练稳定性提示。"]
    return lines


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["predict", "report"])
    parser.add_argument("--require-browser", action="store_true", help="Require a matching browser record for every 403 us run.")
    parser.add_argument("--browser-dir", default="browser", help="Browser evidence directory inside this lab.")
    args = parser.parse_args()
    if args.action == "predict":
        predict()
    else:
        folder = (LAB / args.browser_dir).resolve().relative_to(LAB).as_posix()
        report(args.require_browser, folder)
