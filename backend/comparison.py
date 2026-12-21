"""Bounded evidence shared by the device comparison report and read-only Agent."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


Text = Annotated[str, Field(max_length=512)]
Identifier = Annotated[str, Field(min_length=1, max_length=1024)]
Number = Annotated[float, Field(ge=-1e30, le=1e30)]
Status = Literal["estimated", "weak", "fixed", "ignored", "unobservable", "unavailable", "unknown"]


class Workspace(Evidence):
    id: Text
    name: Text


class Source(Evidence):
    id: Identifier
    filename: Text
    sha256: Annotated[str, Field(pattern="^(?:[a-fA-F0-9]{64})?$")] = ""
    # Ordered column names and units; the same CSV may be mapped differently.
    signals: list[Text | None] = Field(default_factory=list, max_length=7)

    def matches_source(self, other):
        if not self.sha256 or self.sha256 != other.sha256 or self.signals != other.signals:
            return False
        return len(self.signals) == 7 and all(self.signals[i] for i in (0,1,2,4,5,6))


class DisplayBand(Evidence):
    start_s: Number
    end_s: Number
    current_min_A: Number
    current_max_A: Number
    voltage_min_V: Number
    voltage_max_V: Number


class BaselineParameters(Evidence):
    L_uH: float = Field(gt=0)
    rL_ohm: float = Field(ge=0)
    Cw_pF: float = Field(ge=0)
    C_uF: float = Field(gt=0)
    rC_ohm: float = Field(ge=0)
    ESL_nH: float = Field(ge=0)
    Ron_ohm: float = Field(ge=0)


class ReferenceReplay(Evidence):
    parameters: BaselineParameters
    vin: float = Field(gt=0)
    resistance_ohm: float = Field(gt=0)
    frequency_hz: float = Field(gt=0)
    current_rmse_A: float = Field(ge=0)
    voltage_rmse_V: float = Field(ge=0)


class Wave(Source):
    model_reference: ReferenceReplay | None = None
    rows: int | None = Field(default=None, ge=0)
    start_s: Number | None = None
    end_s: Number | None = None
    current_rms_A: Number | None = None
    current_min_A: Number | None = None
    current_max_A: Number | None = None
    voltage_mean_V: Number | None = None
    voltage_min_V: Number | None = None
    voltage_max_V: Number | None = None
    mean_duty: Number | None = None
    display_envelope: list[DisplayBand] = Field(default_factory=list, max_length=8)


class Run(Source):
    method: Text = ""
    mode: Text = ""
    current_rmse_A: Number | None = None
    voltage_rmse_V: Number | None = None
    quality: Text | None = None
    current_nrmse_pct: Number | None = None
    voltage_nrmse_pct: Number | None = None
    pann_completed_epochs: int | None = Field(default=None, ge=0)
    pann_stop_reason: Text | None = None
    pann_fit_end_s: Number | None = None
    train_end_s: Number | None = None
    pwm_source: Literal["measured", "controller"] | None = None
    review_reasons: list[Text] = Field(default_factory=list, max_length=32)


class Parameter(Evidence):
    key: Text
    label: Text
    unit: Text
    baseline: float | None = Field(default=None, ge=0)
    a: Number | None
    b: Number | None
    statusA: Status
    statusB: Status


class WindowMetrics(Evidence):
    current_mean_A: Number | None
    voltage_mean_V: Number | None
    current_peak_A: Number | None
    voltage_peak_V: Number | None
    current_min_A: Number | None
    voltage_min_V: Number | None
    current_pp_A: Number | None
    voltage_pp_V: Number | None
    current_ripple_A: Number | None
    voltage_ripple_V: Number | None
    on_slope_A_per_us: Number | None
    off_slope_A_per_us: Number | None
    dv_di_ohm: Number | None
    duty_pct: Number | None
    gate_edges: int


class FaultWindow(Evidence):
    start_s: Number
    end_s: Number
    cycles: Number
    observed: WindowMetrics
    reference: WindowMetrics
    delta: WindowMetrics


class Recovery(Evidence):
    status: Literal["persistent", "recovered", "insufficient_data", "no_event"]
    abnormal_cycles: int
    recovery_count: int
    observed_cycles: int
    first_recovery_s: Number | None


class PhysicalFeatures(Evidence):
    period_s: Number
    event_time_s: Number | None
    before: FaultWindow | None
    after: FaultWindow | None
    tail: FaultWindow | None
    recovery: Recovery


class FaultCard(Evidence):
    id: Text
    code: Text
    fault_id: Text
    name: Text
    name_en: Text
    mechanism: Text
    mechanism_en: Text
    support: Text
    support_en: Text
    contradiction: Text
    contradiction_en: Text
    alternatives: Text
    alternatives_en: Text
    verify: Text
    verify_en: Text
    observations: list[Text] = Field(max_length=8)
    observations_en: list[Text] = Field(max_length=8)


class FaultAgentDecision(Evidence):
    status: Literal["decided", "uncertain", "fallback"]
    candidate: Text | None = None
    summary: Text = ""
    support: list[Text] = Field(default_factory=list, max_length=6)
    contradictions: list[Text] = Field(default_factory=list, max_length=6)
    next_check: Text = ""
    evidence_ids: list[Text] = Field(default_factory=list, max_length=16)
    observations: list[Text] = Field(default_factory=list, max_length=32)
    source_ids: list[Text] = Field(default_factory=list, max_length=16)
    tools: list[Text] = Field(default_factory=list, max_length=4)
    pann_status: Text = "no_pair"
    reason: Literal["unavailable", "timeout", "invalid_response", "insufficient", "busy", "error"] | None = None


class ComparisonStages(Evidence):
    version: Literal["V2"]
    a: list[Text] = Field(max_length=17)
    b: list[Text] = Field(max_length=17)
    c: list[Text] = Field(max_length=17)
    d: list[Text] = Field(max_length=17)
    pann_status: Literal["accepted", "no_pair", "unverified_pair", "review_only", "condition_mismatch",
                         "file_or_mapping_mismatch", "not_a_pann_pair", "model_mismatch", "pre_event_only"]
    fusion_reason: Text
    decision_reason: Text
    indicators: dict[Annotated[str, Field(max_length=64)], Number] = Field(max_length=16)


class Detection(Evidence):
    status: Literal["normal","abnormal","inconclusive"]
    reason: Text
    interpretation: Text
    event_time_s: Number | None = None
    candidates: list[Text] = Field(default_factory=list, max_length=32)
    evidence: dict[Annotated[str, Field(max_length=64)], Number] = Field(default_factory=dict,max_length=36)
    physical_features: PhysicalFeatures | None = None
    knowledge_scope: Literal["matched","out_of_domain","too_distant","insufficient","quiet","ambiguous"] | None = None
    knowledge_evidence: list[FaultCard] = Field(default_factory=list, max_length=16)
    agent: FaultAgentDecision | None = None
    v2: ComparisonStages | None = None

    @model_validator(mode="after")
    def coherent_stages(self):
        # Reports and explanations may come from a reloaded browser. Recheck
        # internal consistency here, without treating the snapshot as a tool receipt.
        if not self.v2:
            return self
        from .fault_v2 import BY_ID, GATE, stages
        v = self.v2
        for stage in (v.a, v.b, v.c, v.d):
            if len(set(stage)) != len(stage) or not set(stage) <= BY_ID.keys() | {"H00"}:
                raise ValueError("Invalid V2 identifiers")
            if len(set(stage) & GATE) == 1 or ("H00" in stage and len(stage) > 1):
                raise ValueError("Invalid V2 ambiguity")
        if v.a and v.pann_status != "accepted":
            raise ValueError("Excluded PANN evidence cannot vote")
        fused, final, reason = stages(v.b, v.a, v.indicators)
        decision = "retain_fusion" if final == fused else "numeric_support_and_counterevidence"
        if (v.c, v.d, v.fusion_reason, v.decision_reason) != (fused, final, reason, decision):
            raise ValueError("Inconsistent V2 stages")
        if (self.status == "normal") != (final == ["H00"]):
            raise ValueError("Invalid V2 health state")
        expected = [BY_ID[k] for k in final if k != "H00"]
        if self.candidates != expected or (expected and self.status != "abnormal"):
            raise ValueError("V2 conclusion does not match displayed candidates")
        if self.agent:
            self._check_review()
        return self

    def _check_review(self):
        from .fault_v2 import BY_ID, GATE, can_narrow
        from .knowledge_base.faults import DOC_IDS

        vote, stage = self.agent, self.v2
        if vote.status != "decided" and vote.candidate is not None:
            raise ValueError("A withheld decision cannot assert a cause")
        if vote.status == "fallback":
            return
        if not self.candidates or GATE.intersection(stage.d):
            raise ValueError("No distinct V2 verdict available")
        if vote.status == "uncertain":
            if len(stage.d) == 1:
                raise ValueError("A review cannot clear an existing single decision")
            return
        if vote.candidate not in self.candidates or not vote.evidence_ids or not vote.support:
            raise ValueError("Missing support for a V2 candidate")
        if not all(DOC_IDS[BY_ID[k]] in vote.source_ids for k in stage.d):
            raise ValueError("Missing V2 fault card")
        if len(stage.d) > 1:
            choice = stage.d[self.candidates.index(vote.candidate)]
            cited = {k: value for k, value in stage.indicators.items() if k in vote.evidence_ids}
            if (not vote.contradictions or not can_narrow(stage.d, choice, stage.indicators)
                    or not can_narrow(stage.d, choice, cited)):
                raise ValueError("Missing V2 counterevidence")


class Assessment(Evidence):
    reference_healthy: bool = False
    manual: Text | None = None
    manual_label: Text | None = None
    diagnosis: Detection | None = None
    candidate_labels: list[Text] = Field(default_factory=list, max_length=32)


class DeviceComparison(Evidence):
    workspace: Workspace
    waves: list[Wave | None] = Field(max_length=2)
    runs: list[Run | None] = Field(max_length=2)
    parameters: list[Parameter] = Field(default_factory=list,max_length=12)
    assessment: Assessment

    @model_validator(mode="after")
    def valid_pairs(self):
        wave_pair = len(self.waves) == 2 and all(self.waves)
        run_pair = len(self.runs) == 2 and all(self.runs)
        if not (wave_pair or run_pair):
            raise ValueError("Select two waveforms or two identification results.")
        if wave_pair and self.waves[0].id == self.waves[1].id or run_pair and self.runs[0].id == self.runs[1].id:
            raise ValueError("A comparison requires two distinct records.")
        if self.assessment.diagnosis and not (wave_pair and self.assessment.reference_healthy):
            raise ValueError("A fault diagnosis requires the selected pair and a declared healthy reference.")
        diagnosis = self.assessment.diagnosis
        if diagnosis and diagnosis.v2 and diagnosis.v2.pann_status == "accepted":
            if (not self.sources_match() or not self.parameters or
                    any(r.method != "pann" or r.mode != "FULL_STAGE" or r.pann_fit_end_s is not None
                        or r.pwm_source == "controller" or not r.signals[3] for r in self.runs)):
                raise ValueError("V2 PANN evidence requires the corresponding seven-parameter pair")
        if any(w and w.model_reference for w in self.waves):
            if not wave_pair or self.waves[1].model_reference or self.assessment.reference_healthy:
                raise ValueError("A generated reference must be A in a complete pair and cannot be declared measured healthy.")
            if len(self.waves[1].signals) != 7 or not self.waves[1].signals[3]:
                raise ValueError("A generated reference requires B's measured gate mapping.")
        if self.parameters and not run_pair:
            raise ValueError("Parameter comparisons require both identification results.")
        return self

    def sources_match(self):
        return (len(self.waves) == len(self.runs) == 2 and
                all(w and r and w.matches_source(r) for w,r in zip(self.waves,self.runs)))
