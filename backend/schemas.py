from typing import Annotated, Literal
import json
import math
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator, create_model
from copy import deepcopy
from .vision import ChatImage
from .comparison import DeviceComparison
from .workspace_commands import WorkspaceContext


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


def legacy_pwm_options(options):
    return {'pwm_denoise': 'none', 'pwm_filter_cycles': 1., **options}


class Mapping(StrictModel):
    time: str
    current: str
    voltage: str
    pwm: str | None = None
    time_unit: Literal["s", "ms", "us", "ns"] = "s"
    current_unit: Literal["A", "mA"] = "A"
    voltage_unit: Literal["V", "mV"] = "V"


class AnalysisRequest(StrictModel):
    dataset_id: str
    mapping: Mapping


class ControllerParameters(StrictModel):
    R1_ohm: float = Field(default=11000, ge=1, le=1e9)
    R2_ohm: float = Field(default=85000, ge=1, le=1e9)
    R3_ohm: float = Field(default=120000, ge=1, le=1e9)
    R4_ohm: float = Field(default=47000, ge=1, le=1e9)
    C2_F: float = Field(default=1.1e-9, ge=1e-12, le=1e-3)
    C3_F: float = Field(default=2.7e-9, ge=1e-12, le=1e-3)
    opamp_gain: float = Field(default=1e6, ge=1, le=1e8)
    reference_V: float = Field(default=5, ge=0, le=2000)
    pwm_gain: float = Field(default=.25, gt=0, le=100)
    duty_min: float = Field(default=.1, ge=0, lt=1)
    duty_max: float = Field(default=.9, gt=0, le=1)
    carrier_phase_at_t0: float = Field(default=0, ge=0, lt=1)
    initial_c2_V: float = Field(default=0, ge=-2000, le=2000)
    initial_c3_V: float = Field(default=0, ge=-2000, le=2000)

    @model_validator(mode="after")
    def ordered_duty(self):
        if self.duty_min >= self.duty_max:
            raise ValueError("占空比下限必须小于上限。")
        return self


class FitOptions(StrictModel):
    vin: float = Field(default=28, gt=0, le=2000)
    frequency_hz: float = Field(default=100000, ge=100, le=2000000)
    start_s: float | None = None
    end_s: float | None = None
    train_fraction: float = Field(default=0.7, ge=0.5, le=0.85)
    mode: Literal["LC", "LCR", "LC_RL_RC", "FULL_STAGE"] = "LCR"
    resistance_ohm: float = Field(default=6, gt=0.01, le=100000)
    # "integral" remains available for reproducing older reports/API clients.
    method: Literal["weighted_integral", "pann", "integral", "circuit_fit"] = "pann"
    epochs: int = Field(default=200, ge=10, le=300)
    pann_initial_state: Literal["joint", "measured"] = "joint"
    pann_window_cycles: int = Field(default=0, ge=0, le=3, description="0: training-noise heuristic; 1/2/3: explicit cycles")
    pwm_source: Literal["measured", "controller"] = "measured"
    pwm_denoise: Literal["sg", "modified_sinc", "none"] = "sg"
    pwm_filter_cycles: float = Field(default=6., ge=.1, le=8)
    controller_confirmed: bool = False
    controller: ControllerParameters | None = None
    # Legacy API snapshots interpreted explicit zero as an unknown series resistor.
    joint_zero_is_fixed: bool = False
    inductance_h: float | None = Field(default=None, ge=0, le=1)
    winding_capacitance_f: float | None = Field(default=None, ge=0, le=1e-3)
    capacitance_f: float | None = Field(default=None, ge=0, le=1)
    capacitor_esl_h: float | None = Field(default=None, ge=0, le=.1)
    switch_resistance_ohm: float | None = Field(default=None, ge=0, le=1000)
    include_parasitics: bool = False
    inductor_resistance_ohm: float | None = Field(default=None, ge=0, le=1000)
    capacitor_esr_ohm: float | None = Field(default=None, ge=0, le=1000)
    # Omit absent seeds from serialized configurations to preserve older result identities.
    circuit_fit_initial: dict[str, Annotated[float, Field(strict=True, ge=1e-16)]] | None = Field(
        default=None, max_length=7, exclude_if=lambda value: value is None)

    @field_validator("circuit_fit_initial")
    @classmethod
    def empty_seeds_use_automatic_starts(cls, value):
        return value or None

    @model_validator(mode="after")
    def require_parasitics(self):
        if self.mode == "FULL_STAGE":
            if "method" in self.model_fields_set and self.method == "pann":
                if self.pwm_source != "measured" or self.inductance_h is not None or self.capacitance_f is not None:
                    raise ValueError("非理想 PANN 需要实测 PWM，并将 L、C 留空。")
                self.include_parasitics = True
                return self
            if "method" in self.model_fields_set and self.method != "circuit_fit":
                raise ValueError("七参数模式支持 circuit_fit 或实测 PWM 的 PANN。")
            if "pwm_source" not in self.model_fields_set:
                self.pwm_source = "controller"
            self.method = "circuit_fit"
            self.include_parasitics = True
            return self
        if self.method == "circuit_fit":
            raise ValueError("开关电路波形拟合只适用于七参数模式。")
        if self.mode == "LC_RL_RC":
            self.include_parasitics = True
            return self
        if self.include_parasitics and (self.inductor_resistance_ohm is None or self.capacitor_esr_ohm is None):
            raise ValueError("考虑寄生电阻时，必须填写电感绕组电阻和电容 ESR（Ω，可显式填写 0）。")
        return self

    @model_validator(mode="after")
    def validate_circuit_fit_initial(self):
        if self.circuit_fit_initial is None:
            return self
        if (self.mode != "FULL_STAGE" or self.method != "circuit_fit" or self.pwm_source != "measured"
                or self.inductance_h is not None or self.capacitance_f is not None):
            raise ValueError("CircuitFit initial estimates require measured PWM and free L and C.")
        from .full_stage import PARTS
        available = {key: upper for key, field, _, upper in PARTS if getattr(self, field) is None}
        for key, value in self.circuit_fit_initial.items():
            if key not in available or not math.isfinite(value) or value > available[key]:
                raise ValueError(f"Invalid CircuitFit initial estimate for {key}. Check the free parameters and SI limits.")
        return self


class FitOptionsDraft(FitOptions):
    """Editable form state; execution must still validate with FitOptions."""

    @model_validator(mode="after")
    def require_parasitics(self):
        if self.mode == "FULL_STAGE":
            if self.method == "pann" and "method" in self.model_fields_set:
                self.include_parasitics = True
                return self
            return super().require_parasitics()
        if self.mode == "LC_RL_RC":
            self.include_parasitics = True
        return self


class FitRequest(AnalysisRequest):
    device_workspace: str = Field(default='', max_length=100)
    options: FitOptions = Field(default_factory=FitOptions)


class PatchModel(StrictModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False, strict=True)


def partial_model(name, source, exclude=()):
    fields = {}
    for key, info in source.model_fields.items():
        if key in exclude:
            continue
        field = deepcopy(info)
        field.default = None
        fields[key] = (info.annotation | None, field)
    return create_model(name, __base__=PatchModel, **fields)


ControllerChanges = partial_model('ControllerChanges', ControllerParameters)
MappingChanges = partial_model('MappingChanges', Mapping)
FitChanges = partial_model('FitChanges', FitOptions, ('controller', 'pwm_source', 'method', 'joint_zero_is_fixed', 'circuit_fit_initial'))


class IdentificationTuning(FitChanges):
    epochs: int | None = Field(default=None, strict=True, ge=10, le=300)
    start_s: float | None = Field(default=None, strict=True, allow_inf_nan=False)
    end_s: float | None = Field(default=None, strict=True, allow_inf_nan=False)
    pwm_denoise: Literal['sg', 'modified_sinc', 'none'] | None = None
    pwm_filter_cycles: float | None = Field(default=None, strict=True, ge=.1, le=8, allow_inf_nan=False)
    controller: ControllerChanges | None = None
    pwm_source: Literal['auto', 'measured', 'controller'] | None = None
    controller_confirmed: bool | None = Field(default=None, strict=True)


class IdentificationChanges(IdentificationTuning):
    # Only a single CircuitFit run accepts starting values. Omitted keys retain their current seeds.
    circuit_fit_initial: dict[
        Literal['L_H', 'rL_ohm', 'Cw_F', 'C_F', 'rC_ohm', 'ESL_H', 'Ron_ohm'],
        Annotated[float, Field(strict=True, ge=1e-16)] | None
    ] | None = Field(default=None, min_length=1, max_length=7,
                     description='Partial CircuitFit starting values in SI units. Null clears one seed or the whole map.')
    method: Literal["pann", "weighted_integral","circuit_fit"] | None = None
    mode: Literal["LC", "LCR", "LC_RL_RC", "FULL_STAGE"] | None = None
    resistance_ohm: float | None = Field(default=None, strict=True, gt=0.01, le=100000)


class ConfigurationAssets(StrictModel):
    csv_id: str | None = Field(default=None, max_length=160)
    circuit_id: str | None = Field(default=None, max_length=160)
    result_id: str | None = Field(default=None, max_length=160)


class AnalysisChanges(StrictModel):
    truth_L_H: float | None = Field(default=None, strict=True, gt=0, le=1e30)
    truth_C_F: float | None = Field(default=None, strict=True, gt=0, le=1e30)
    truth_rL_ohm: float | None = Field(default=None, strict=True, ge=0, le=1e30)
    truth_Cw_F: float | None = Field(default=None, strict=True, ge=0, le=1e30)
    truth_rC_ohm: float | None = Field(default=None, strict=True, ge=0, le=1e30)
    truth_ESL_H: float | None = Field(default=None, strict=True, ge=0, le=1e30)
    truth_Ron_ohm: float | None = Field(default=None, strict=True, ge=0, le=1e30)
    truth_R_ohm: float | None = Field(default=None, strict=True, gt=0, le=1e30)
    reference_csv_id: str | None = Field(default=None, max_length=160)
    reference_confirmed: bool | None = Field(default=None, strict=True)
    calculate_error: bool | None = Field(default=None, strict=True)


class ExecutionSelection(StrictModel):
    methods: list[Literal['pann','weighted_integral','circuit_fit']] = Field(default_factory=list, max_length=3)
    pwm_sources: list[Literal['measured','controller','auto']] = Field(default_factory=list, max_length=3)
    method_evidence: str = Field(default='', max_length=1000)
    pwm_evidence: str = Field(default='', max_length=1000)


class ConfigurationExtras(StrictModel):
    execution_selection: ExecutionSelection | None = None
    mapping: MappingChanges = Field(default_factory=MappingChanges)
    assets: ConfigurationAssets = Field(default_factory=ConfigurationAssets)
    analysis: AnalysisChanges = Field(default_factory=AnalysisChanges)
    evidence: dict[str, str] = Field(default_factory=dict, max_length=60)


class ConfigureIdentification(ConfigurationExtras):
    request_selection: bool = Field(default=False, strict=True)
    open_panel: bool = Field(strict=True)
    changes: IdentificationChanges
    start_after_apply: bool = Field(strict=True)
    clarification: str = Field(default='', max_length=500)


class IdentificationPlanProposal(ConfigurationExtras):
    tuning: IdentificationTuning = Field(default_factory=IdentificationTuning)
    execute: bool = Field(strict=True)
    clarification: str = Field(max_length=500)
    filename: str | None = Field(max_length=255)
    pwm_source: Literal['measured', 'controller', 'both', 'unchanged', 'unclear']
    pwm_evidence: str = Field(default='', max_length=500)
    mode: Literal['LC', 'LCR', 'LC_RL_RC'] | None
    resistance_ohm: float | None = Field(strict=True, gt=0.01, le=100000)


class PreviousLocalCsvAction(StrictModel):
    filename: str = Field(max_length=255)
    browser_report: str = Field(max_length=1000)
    current_dataset: str | None = Field(default=None,max_length=255)


class PlecsPorts(StrictModel):
    current_port: int | None = Field(default=None, strict=True, ge=1, le=64)
    voltage_port: int | None = Field(default=None, strict=True, ge=1, le=64)
    pwm_port: int | None = Field(default=None, strict=True, ge=1, le=64)


class PlecsPortContext(PlecsPorts):
    model_name: str = Field(default='', max_length=200)


class PlecsPortAction(StrictModel):
    model_name: str = Field(min_length=1, max_length=200)
    source: Literal['user', 'model']
    instruction_quote: str = Field(min_length=1, max_length=500)
    changes: PlecsPorts


class IdentificationUIContext(StrictModel):
    request_id: str = Field(min_length=1, max_length=128)
    # Separate from the displayed historical result's options.
    options: FitOptionsDraft
    pwm_source_setting: Literal['auto','measured','controller'] | None = None
    mapping: Mapping | None = None
    columns: list[str] = Field(default_factory=list, max_length=300)
    catalog: list[dict[str, str]] = Field(default_factory=list, max_length=300)
    previous_local_csv_action: PreviousLocalCsvAction | None = None
    pending_start: bool = False
    paused_plan: bool = False
    plecs_ports: PlecsPortContext | None = None
    pending_reference_confirmation: bool = False


class ChatMessage(StrictModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=8000)
    images: list[ChatImage] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def user_images_only(self):
        if self.images and self.role != "user":
            raise ValueError("Only user messages can include images")
        return self


PositiveReference = Annotated[float | None, Field(gt=0, le=1e30, exclude_if=lambda v: v is None)]
ParasiticReference = Annotated[float | None, Field(ge=0, le=1e30, exclude_if=lambda v: v is None)]


class ParameterTruth(StrictModel):
    L_H: PositiveReference = None
    C_F: PositiveReference = None
    R_ohm: PositiveReference = None
    rL_ohm: ParasiticReference = None
    Cw_F: ParasiticReference = None
    rC_ohm: ParasiticReference = None
    ESL_H: ParasiticReference = None
    Ron_ohm: ParasiticReference = None

    def references(self):
        return self.model_dump(exclude={"result_id"}, exclude_none=True)

    def check_mode(self, mode, include_parasitics):
        if mode not in ("FULL_STAGE", "LC_RL_RC") and not include_parasitics and (self.L_H is None or self.C_F is None):
            raise ValueError("Provide both L and C ground truth for an ideal model.")

    @model_validator(mode="after")
    def supplied_reference(self):
        if not self.references():
            raise ValueError("Enter a ground-truth value for at least one parameter.")
        return self


class ChatGroundTruth(ParameterTruth):
    result_id: str = Field(min_length=1, max_length=128)


class ExperimentDataset(StrictModel):
    filename: str = Field(default="", max_length=500)
    sha256: str = Field(default="", max_length=64)


class SavedExperiment(StrictModel):
    id: str = Field(min_length=1, max_length=128)
    created: int = Field(ge=0, le=9007199254740991)
    updated: int = Field(ge=0, le=9007199254740991)
    dataset: ExperimentDataset
    result: dict
    ground_truth: ChatGroundTruth | None = None

    @model_validator(mode="after")
    def validate_snapshot(self):
        # Reports created before voltage denoising used unfiltered voltage.
        if isinstance(self.result.get('options'), dict):
            self.result = {**self.result, 'options': legacy_pwm_options(self.result['options'])}
        if len(json.dumps(self.result, allow_nan=False).encode()) > 128*1024:
            raise ValueError("Experiment snapshot exceeds 128 KB")
        parameters = self.result.get("parameters", {})
        if not isinstance(parameters, dict):
            raise ValueError("Invalid experiment parameters")
        full = (self.result.get("options") or {}).get("mode") == "FULL_STAGE"
        keys = ("L_H", "C_F", "R_ohm", "rL_ohm", "rC_ohm", "Cw_F", "ESL_H", "Ron_ohm") if full else ("L_H", "C_F", "R_ohm")
        inactive = ()
        if full:
            from .full_stage import unobservable_keys
            inactive = unobservable_keys(self.result["options"])
            # Early snapshots used solver placeholders for components in inactive branches.
            parameters = {**parameters, **dict.fromkeys(inactive)}
            self.result = {**self.result, "parameters": parameters}
        for key in keys:
            if key in inactive:
                continue
            value = parameters.get(key)
            if (not isinstance(value, (int, float)) or isinstance(value, bool) or not 0 <= value <= 1e30
                    or (value == 0 and (not full or key == "R_ohm"))):
                raise ValueError("Invalid experiment parameters")
        if isinstance(self.result.get('options'), dict) and self.result['options'].get('mode') == 'LC_RL_RC':
            for key in ('rL_ohm', 'rC_ohm'):
                value = parameters.get(key)
                if not isinstance(value, (int, float)) or isinstance(value, bool) or not 0 <= value <= 1000 or not math.isfinite(value):
                    raise ValueError("Invalid experiment series resistance")
        if self.ground_truth and self.ground_truth.result_id != self.id:
            raise ValueError("Ground truth must belong to this experiment")
        return self


class ResultLibraryEntry(SavedExperiment):
    display_name: str = Field(default='', max_length=1024)
    display_time: str = Field(default='', max_length=100)


class ExperimentParameters(StrictModel):
    L_H: float = Field(ge=0, le=1e30)
    C_F: float = Field(ge=0, le=1e30)
    Cw_F: float | None = Field(default=None, ge=0)
    ESL_H: float | None = Field(default=None, ge=0)
    Ron_ohm: float | None = Field(default=None, ge=0)
    R_ohm: float = Field(gt=0, le=1e30)
    rL_ohm: float | None = Field(default=None, ge=0, le=1000)
    rC_ohm: float | None = Field(default=None, ge=0, le=1000)


class ExperimentComparisonContext(StrictModel):
    fixed_step_s: float | None = Field(default=None, gt=0)
    options: FitOptions
    mapping: Mapping
    start_s: float
    end_s: float

    @model_validator(mode="before")
    @classmethod
    def legacy_options(cls, value):
        if isinstance(value, dict) and isinstance(value.get('options'), dict):
            return {**value, 'options': legacy_pwm_options(value['options'])}
        return value

    @model_validator(mode="after")
    def ordered_interval(self):
        if self.end_s <= self.start_s:
            raise ValueError("Comparison interval must have positive duration")
        return self


class ChatExperiment(StrictModel):
    comparison_context: ExperimentComparisonContext | None = None
    id: str = Field(min_length=1, max_length=128)
    dataset: ExperimentDataset
    method: Literal["pann", "weighted_integral", "integral", "circuit_fit"] | None = None
    pwm_source: Literal["measured", "controller"] | None = None
    parameters: ExperimentParameters
    ground_truth: ChatGroundTruth | None = None

    @model_validator(mode="after")
    def truth_matches_experiment(self):
        if self.ground_truth and self.ground_truth.result_id != self.id:
            raise ValueError("Ground truth must belong to this experiment")
        return self


class HistoricalAnalysis(StrictModel):
    id: str = Field(min_length=1, max_length=128)
    request_id: str = Field(min_length=1, max_length=128)
    content: str = Field(min_length=1, max_length=100000)
    method: Literal["pann", "weighted_integral", "integral", "circuit_fit"] | None = None
    pwm_source: Literal["measured", "controller"] | None = None
    result_id: str | None = Field(default=None, max_length=128)


class AnalysisMetadata(StrictModel):
    kind: Literal["identification_analysis"] = "identification_analysis"
    method: Literal["pann", "weighted_integral", "integral", "circuit_fit"] | None = None
    pwm_source: Literal["measured", "controller"] | None = None
    result_id: str | None = Field(default=None, max_length=128)
    filename: str | None = Field(default=None, max_length=1024)


class ConversationMessage(StrictModel):
    id: str = Field(min_length=1, max_length=128)
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=100000)
    created: int | None = None
    request_message_id: str | None = Field(default=None, max_length=128)
    analysis: AnalysisMetadata | None = None


class DiagnosticReference(StrictModel):
    dataset_id: str = Field(min_length=1, max_length=128)
    result_id: str = Field(min_length=1, max_length=128)
    confirmed_same_experiment: Literal[True]


class ChatPdf(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=24000)


class ChatRequest(StrictModel):
    workspace_context: WorkspaceContext | None = None
    device_workspace: str = Field(default='', max_length=100)
    waveform_review: bool = False
    maintenance_guide: Literal["no_csv", "csv_loaded", "pwm_mapped"] | None = None
    device_comparison: DeviceComparison | None = None
    chat_model: Literal["deepseek", "gpt-6.1-terra"] = "deepseek"
    pdf: ChatPdf | None = None
    reasoning_mode: Literal["fast", "thinking"] = "thinking"
    circuit_filename: str = Field(default='', max_length=200)
    enable_diagnostic_controls: bool = False
    diagnostic_reference: DiagnosticReference | None = None
    ui_context: IdentificationUIContext | None = None
    language: Literal["zh", "en"] = "zh"
    identification_enabled: bool = False
    current_result_analysis: bool = False
    message: str = Field(min_length=1, max_length=4000)
    images: list[ChatImage] = Field(default_factory=list, max_length=3)
    history: list[ChatMessage] = Field(default_factory=list, max_length=12)
    dataset_id: str | None = None
    mapping: Mapping | None = None
    options: FitOptions = Field(default_factory=FitOptions)
    result_id: str | None = None
    ground_truth: ChatGroundTruth | None = None
    saved_result: SavedExperiment | None = None
    result_library: list[ResultLibraryEntry] = Field(default_factory=list, max_length=200)
    experiments: list[ChatExperiment] = Field(default_factory=list, max_length=200)
    # Legacy clients only. New clients send the searchable full conversation.
    analysis_history: list[HistoricalAnalysis] = Field(default_factory=list, max_length=4)
    analysis_history_total: int = Field(default=0, ge=0, le=10000)
    analysis_history_requested: bool = False
    conversation_messages: list[ConversationMessage] = Field(default_factory=list, max_length=10000)
    conversation_retrieval_requested: bool = False

    @field_validator("reasoning_mode", mode="before")
    @classmethod
    def legacy_auto_mode(cls, value):
        return "thinking" if value == "auto" else value

    @model_validator(mode="before")
    @classmethod
    def legacy_saved_options(cls, value):
        if isinstance(value, dict) and value.get('saved_result') and isinstance(value.get('options'), dict):
            return {**value, 'options': legacy_pwm_options(value['options'])}
        return value

    @model_validator(mode="after")
    def truth_matches_result(self):
        if self.waveform_review and (not self.dataset_id or not self.mapping or self.device_comparison or self.maintenance_guide
                or self.current_result_analysis or self.workspace_context or self.ui_context or self.identification_enabled
                or self.saved_result or self.result_id or self.history or self.conversation_messages or self.experiments
                or self.result_library or self.images or self.pdf or self.analysis_history or self.enable_diagnostic_controls):
            raise ValueError("Waveform review requires the current dataset and mapping in a read-only request.")
        if self.maintenance_guide and (self.device_comparison or self.workspace_context or self.ui_context or self.current_result_analysis
                or self.identification_enabled or self.enable_diagnostic_controls or self.dataset_id or self.result_id or self.saved_result
                or self.mapping or self.ground_truth or self.diagnostic_reference or self.images or self.pdf or self.history
                or self.conversation_messages or self.experiments or self.result_library or self.analysis_history):
            raise ValueError("A maintenance walkthrough uses only the current CSV status.")
        if self.workspace_context and (self.device_comparison or self.current_result_analysis or self.workspace_context.device != self.device_workspace):
            raise ValueError("Workspace commands require a general chat in the selected device.")
        if self.device_comparison and (self.identification_enabled or self.current_result_analysis or self.ui_context
                or self.dataset_id or self.result_id or self.saved_result or self.history or self.conversation_messages
                or self.experiments or self.result_library or self.images or self.pdf or self.mapping
                or self.enable_diagnostic_controls or self.analysis_history):
            raise ValueError("Device comparison analysis is bound to the selected snapshots.")
        if len({run.id for run in self.result_library}) != len(self.result_library):
            raise ValueError('Result library IDs must be unique.')
        if self.diagnostic_reference and (not self.enable_diagnostic_controls or self.diagnostic_reference.result_id != self.result_id):
            raise ValueError('Reference must belong to the selected diagnostic result.')
        if self.saved_result:
            if self.identification_enabled or self.saved_result.id != self.result_id:
                raise ValueError("Saved result analysis must be read-only and match the result ID.")
            snapshot = self.saved_result.result
            if snapshot.get("options") != self.options.model_dump() or snapshot.get("mapping") != (self.mapping.model_dump() if self.mapping else None):
                raise ValueError("Saved result configuration and mapping must match the selected result.")
        if len({m.id for m in self.conversation_messages}) != len(self.conversation_messages):
            raise ValueError("Conversation message IDs must be unique.")
        if sum(len(m.content) for m in self.conversation_messages) > 8000000:
            raise ValueError("Conversation retrieval exceeds the 8 million character request limit.")
        if self.ground_truth and self.ground_truth.result_id != self.result_id:
            raise ValueError("Ground truth must belong to the requested result.")
        if self.ground_truth:
            self.ground_truth.check_mode(self.options.mode, self.options.include_parasitics)
        return self
