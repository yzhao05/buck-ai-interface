"""PDF of the selected A/B records, retaining each waveform's measured time axis."""
from datetime import datetime
from io import BytesIO
from typing import Literal
from xml.sax.saxutils import escape

from pydantic import Field, model_validator
from reportlab.graphics.shapes import Drawing, Line, PolyLine, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle

from .comparison import DeviceComparison, Evidence
from .report import Chart, Points  # Registers the bundled Chinese/Latin font.


class ComparisonChart(Chart):
    pwm: Points | None = None

    @model_validator(mode="after")
    def measured_gate(self):
        if self.pwm is not None and (len(self.pwm) != len(self.time_s) or any(v not in (0,1) for v in self.pwm)):
            raise ValueError("PWM must be aligned binary gate samples.")
        return self


class ComparisonReport(Evidence):
    language: Literal["zh", "en"]
    exported_at: datetime
    comparison: DeviceComparison
    charts: list[ComparisonChart | None] = Field(default_factory=list, max_length=2)

    @model_validator(mode="after")
    def match_plot_sides(self):
        if any(chart and (i >= len(self.comparison.waves) or not self.comparison.waves[i])
               for i, chart in enumerate(self.charts)):
            raise ValueError("Each plot requires the matching waveform selection.")
        return self


def overlay(charts, channel, title):
    traces = [(chart.time_s, getattr(chart,channel), color, dash) for chart,(color,dash) in zip(charts, (("#087b71",None),("#b36b18",[5,3])))
              if chart and getattr(chart,channel) is not None]
    left = min(chart.time_s[0] for chart in charts if chart)
    right = max(chart.time_s[-1] for chart in charts if chart)
    low, high = min(min(y) for _,y,_,_ in traces), max(max(y) for _,y,_,_ in traces)
    if low == high:
        pad = max(abs(low)*.05, .001)
        low, high = low-pad, high+pad
    drawing = Drawing(500,126)
    font = {"fontName":"BuckReportSans","fontSize":8}
    drawing.add(String(5,115,title,**font))
    drawing.add(Line(52,22,485,22,strokeColor=colors.grey))
    drawing.add(Line(52,22,52,102,strokeColor=colors.grey))
    drawing.add(String(49,98,f"{high:.4g}",textAnchor="end",**font))
    drawing.add(String(49,22,f"{low:.4g}",textAnchor="end",**font))
    drawing.add(String(52,6,f"{left*1e3:.5g} ms",**font))
    drawing.add(String(485,6,f"{right*1e3:.5g} ms",textAnchor="end",**font))
    for times, values, color, dash in traces:
        points = []
        for t,y in zip(times,values):
            x_pos=52+433*(t-left)/(right-left)
            if channel == "pwm" and points:
                points.extend((x_pos,points[-1]))
            points.extend((x_pos,22+80*(y-low)/(high-low)))
        drawing.add(PolyLine(points,strokeColor=colors.HexColor(color),strokeDashArray=dash,strokeWidth=.75))
    return drawing


def build_comparison_pdf(body: ComparisonReport) -> bytes:
    pair = body.comparison
    def t(zh,en):
        return zh if body.language == "zh" else en
    def num(value):
        return "—" if value is None else f"{value:.6g}"
    style = ParagraphStyle("comparison",fontName="BuckReportSans",fontSize=9,leading=14,wordWrap="CJK")
    heading = ParagraphStyle("comparison heading",parent=style,fontSize=13,leading=20,spaceBefore=9,spaceAfter=3,keepWithNext=True)
    def p(value,fmt=style):
        return Paragraph(escape(str(value)),fmt)
    title=t("波形与辨识结果对比","Waveform and identification comparison")
    buf=BytesIO()
    doc=SimpleDocTemplate(buf,pagesize=A4,rightMargin=38,leftMargin=38,topMargin=32,bottomMargin=32,title=title,author="Buck Lab")
    story=[p(title,heading),p(t("设备工作区","Device workspace")+" · "+pair.workspace.name),
           p(body.exported_at.isoformat(timespec="seconds"))]
    sides = (t("A · 基准","A · Baseline"), t("B · 待测","B · Subject"))
    replay = pair.waves[0].model_reference if pair.waves and pair.waves[0] else None
    wave_label = t("模型参考与实测波形","Model reference and measured waveform") if replay else t("CSV 波形","CSV waveforms")
    for label,records in [(wave_label,pair.waves),(t("辨识记录","Identification runs"),pair.runs)]:
        if not any(records):
            continue
        story.append(p(label,heading))
        for side,record in zip(sides,records):
            if not record:
                continue
            story.extend([p(f"{side}  {record.filename}"),p(f"ID  {record.id}"),p("SHA-256  "+(record.sha256 or "—"))])
            if hasattr(record,"method"):
                story.append(p(f"{record.method} · {record.mode}"))
            else:
                story.append(p(f"{t('电流 RMS','Current RMS')} {num(record.current_rms_A)} A   ·   "
                               f"{t('平均输出电压','Mean output voltage')} {num(record.voltage_mean_V)} V"))
        if records is pair.waves and any(body.charts):
            story.append(p(t("青色 A，棕色 B；时间单位 ms。","Teal A, amber B. Time in ms.")))
            for key,caption in [("current_A",t("电感电流 (A)","Inductor current (A)")),
                                ("voltage_V",t("输出电压 (V)","Output voltage (V)")),
                                ("pwm",t("实际门极 PWM","Measured gate PWM"))]:
                sides_with_signal = [side for side,chart in zip(("A","B"),body.charts)
                                     if chart and getattr(chart,key) is not None]
                if sides_with_signal:
                    if len(sides_with_signal)==1:
                        side=sides_with_signal[0]
                        caption += " · " + t(f"仅 {side}",f"{side} only")
                    story.append(overlay(body.charts,key,caption))
    if pair.parameters:
        labels = {"estimated":t("估计","Estimated"), "weak":t("弱可辨识","Weak"), "fixed":t("固定","Fixed"),
                  "ignored":t("忽略","Omitted"),"unobservable":t("不可辨识","Unobservable"),"unavailable":"—",
                  "unknown":t("状态未知","Status unknown")}
        rows=[[t("参数","Parameter"),t("设备基准","Baseline"),*sides,t("差值 B−A","Difference B−A")]]
        for row in pair.parameters:
            comparable = row.statusA in ("estimated","weak") and row.statusB in ("estimated","weak")
            delta = row.b-row.a if comparable and row.a is not None and row.b is not None else None
            rows.append([f"{row.label} ({row.unit})",num(row.baseline),f"{num(row.a)} · {labels[row.statusA]}",
                         f"{num(row.b)} · {labels[row.statusB]}",num(delta)])
        grid=Table([[p(v) for v in row] for row in rows],colWidths=(128,68,103,103,92),repeatRows=1)
        grid.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#deefed")),
                                  ("VALIGN",(0,0),(-1,-1),"TOP"),("LINEBELOW",(0,0),(-1,-1),.3,colors.lightgrey)]))
        story.append(grid)
    if replay and any(pair.runs):
        story.append(p(t("波形 A 根据设备基准生成。参数表的 A、B 分别来自选中的两次辨识。",
                         "Waveform A uses the saved device baseline. Parameter rows A and B come from the selected identification runs.")))
    elif any(pair.waves) and any(pair.runs) and not pair.sources_match():
        story.append(p(t("所选波形与辨识记录的来源未逐侧匹配，数值差异应分别解释。",
                         "Waveform and identification sources do not match on both sides; interpret these comparisons separately.")))
    story.append(p(t("对比结论","Comparison assessment"),heading))
    assessment=pair.assessment
    story.append(p(t("人工选择","User selection")+" · "+(assessment.manual_label or assessment.manual or t("尚未判定","Unassessed"))))
    if replay:
        story.append(p(t("A 为七参数模型参考，回放 B 的实际 PWM。初始输出电容电压为 12 V。",
                         "A is a seven-parameter model replay of B's measured PWM. Initial capacitor voltage is 12 V.")))
        story.append(p(f"Vin {num(replay.vin)} V · R {num(replay.resistance_ohm)} Ω · {num(replay.frequency_hz/1000)} kHz"))
        story.append(p("RMSE · "+num(replay.current_rmse_A)+" A / "+num(replay.voltage_rmse_V)+" V"))
        story.append(p(" · ".join(f"{key} = {num(value)}" for key,value in replay.parameters.model_dump().items())))
    else:
        story.append(p(t("用户已声明 A 为健康参考","User declared A healthy") if assessment.reference_healthy else
                       t("A 的健康状态未确认","Health of reference A is unconfirmed")))
    detection=assessment.diagnosis
    if detection:
        if detection.knowledge_scope=="out_of_domain":
            label=t("超出诊断范围","Outside Diagnostic Range")
        elif detection.status=="normal":
            label=t("未发现异常","No Abnormality Detected")
        elif detection.status=="inconclusive":
            label=t("数据不足，无法判断","Insufficient Data")
        elif not detection.candidates:
            label=t("检测到异常，原因待定","Abnormality Detected, Cause Unknown")
        elif len(detection.candidates)>1:
            label=t("存在多个可能原因","Multiple Possible Causes")
        elif detection.interpretation=="operating_change":
            label=t("符合工况变化","Consistent with an operating-condition change")
        else:
            label=t("存在器件故障候选","Possible component fault")
        story.append(p(t("波形检测","Waveform assessment")+" · "+label))
        if detection.event_time_s is not None:
            story.append(p(t("异常起点","Detected onset")+f" · {detection.event_time_s*1e6:.5g} µs"))
        if detection.candidates:
            story.append(p(t("候选解释","Candidate explanations")+" · "+", ".join(assessment.candidate_labels or detection.candidates)))
        if detection.v2:
            stage = detection.v2
            names = ("B+", "C+", "D+")
            story.append(p("V2 · " + "    ".join(
                name + " " + (" / ".join(ids) or "—")
                for name, ids in zip(names, (stage.b, stage.c, stage.d)))))
            status = t("通过配对及质量检查", "Pair and quality checks passed") if stage.pann_status == "accepted" else t(
                "未采用参数证据", "Parameter evidence excluded") + " (" + stage.pann_status + ")"
            story.append(p("PANN · " + status))
        decision = detection.agent
        if decision and decision.status == "fallback":
            story.append(p(t("DeepSeek 未给出判定，保留 Python 判断。", "No DeepSeek decision. Python assessment retained.")))
        elif decision:
            from .knowledge_base.faults import BY_CODE
            profile = BY_CODE.get(decision.candidate)
            label = t("原因待定", "Uncertain")
            if profile and decision.status == "decided":
                label = profile["fault_id"] + " " + t(profile["name"], profile["name_en"])
            story.append(p("DeepSeek · " + label, heading))
            story.append(p(decision.summary))
            for title, values in [(t("支持", "Support"), decision.support),
                                  (t("反证与局限", "Counterevidence and limits"), decision.contradictions),
                                  (t("核验建议", "Suggested check"), [decision.next_check]),
                                  (t("指标", "Metrics"), decision.observations),
                                  (t("来源", "Sources"), [", ".join(decision.source_ids)])]:
                for value in values:
                    if value:
                        story.append(p(title + " · " + value))
    else:
        story.append(p(t("此对比尚无自动故障检测结果。","No automated fault assessment is available for this comparison.")))
    doc.build(story)
    return buf.getvalue()
