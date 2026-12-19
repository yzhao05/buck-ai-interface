from backend import chat
import asyncio

import pytest

from backend import configuration
from backend.schemas import ControllerParameters, ConfigureIdentification, IdentificationPlanProposal
from backend.configuration_fields import validate_structure
from test_configuration import provider, request


def circuit_fit_request():
    from backend.schemas import FitOptionsDraft, Mapping
    req = request('把 L 的优化初值设为 50 µH')
    req.ui_context.options = FitOptionsDraft(mode='FULL_STAGE', method='circuit_fit', pwm_source='measured',
                                              circuit_fit_initial={'C_F': 330e-6, 'rL_ohm': .2})
    req.ui_context.pwm_source_setting = 'auto'
    req.ui_context.mapping = Mapping(time='t', current='i', voltage='v', pwm='gate')
    req.ui_context.columns = ['t', 'i', 'v', 'gate']
    return req


@pytest.mark.parametrize('execute', [False, True])
def test_circuit_fit_chat_start_is_an_si_patch_and_l_remains_free(monkeypatch, execute):
    req = circuit_fit_request()
    changes = {'circuit_fit_initial': {'L_H': 50e-6, 'rL_ohm': None}}
    proposal = ConfigureIdentification(open_panel=True, changes=changes, start_after_apply=execute,
        execution_selection={'methods': ['circuit_fit'], 'pwm_sources': ['auto'],
                             'method_evidence': 'CircuitFit', 'pwm_evidence': 'auto'})
    provider(monkeypatch, proposal.model_dump(exclude_unset=True))
    action = asyncio.run(chat.answer(req, None))['ui_action']
    assert action['changes'] == changes and action['start_after_apply'] is execute
    submitted, _ = validate_structure(req, proposal, action['changes'])
    assert submitted.pwm_source == 'measured'
    assert submitted.circuit_fit_initial == {'L_H': 50e-6, 'C_F': 330e-6}
    assert submitted.inductance_h is None and submitted.capacitance_f is None


def test_circuit_fit_chat_clear_all_or_fix_a_component():
    req = circuit_fit_request()
    for patch, fixed, seeds in [
        ({'circuit_fit_initial': None}, None, None),
        ({'capacitor_esr_ohm': .12, 'circuit_fit_initial': {'rL_ohm': None}}, None, {'C_F': 330e-6}),
        ({'inductance_h': 50e-6}, 50e-6, None),
    ]:
        proposal = ConfigureIdentification(open_panel=True, changes=patch, start_after_apply=False)
        result, _ = validate_structure(req, proposal, proposal.changes.model_dump(exclude_unset=True))
        assert result.inductance_h == fixed and result.circuit_fit_initial == seeds
    assert req.ui_context.options.circuit_fit_initial == {'C_F': 330e-6, 'rL_ohm': .2}


def test_auto_seed_patch_defers_only_the_selected_file_gate_to_browser():
    req = circuit_fit_request()
    req.ui_context.mapping.pwm = None
    req.ui_context.catalog = [{'id': 'csv:test', 'kind': 'csv', 'name': 'target.csv'}]
    for mapping in ({}, {'pwm': 'target_gate'}):
        proposal = dict(open_panel=True, start_after_apply=True, changes={'circuit_fit_initial': {'L_H': 50e-6}},
                        assets={'csv_id': 'csv:test'}, mapping=mapping,
                        execution_selection={'methods': ['circuit_fit'], 'pwm_sources': ['auto'],
                                             'method_evidence': 'CircuitFit', 'pwm_evidence': 'auto'})
        action = configuration.agent_action(req, 'configure_identification', proposal)
        assert action['start_after_apply'] and action['changes'] == {'circuit_fit_initial': {'L_H': 50e-6}}
        assert action['assets'] == {'csv_id': 'csv:test'} and action.get('mapping', {}) == mapping
    for selection in ({'assets': {}, 'mapping': {}}, {'mapping': {'pwm': None}},
                      {'changes': {'pwm_source': 'controller', 'circuit_fit_initial': {'L_H': 50e-6}}}):
        with pytest.raises(ValueError, match='measured PWM'):
            configuration.agent_action(req, 'configure_identification', {**proposal, **selection})


@pytest.mark.parametrize('changes,mapping', [
    ({'circuit_fit_initial': {}}, {}),
    ({'circuit_fit_initial': {'extra': None}}, {}),
    ({'circuit_fit_initial': {'L_H': True}}, {}),
    ({'circuit_fit_initial': {'C_F': 0}}, {}),
    ({'circuit_fit_initial': {'ESL_H': .11}}, {}),
    ({'circuit_fit_initial': {'L_H': 50e-6}, 'capacitance_f': 330e-6}, {}),
    ({'circuit_fit_initial': {'rL_ohm': .1}, 'inductor_resistance_ohm': .2}, {}),
    ({'circuit_fit_initial': {'C_F': 330e-6}, 'method': 'pann'}, {}),
    ({'circuit_fit_initial': {'C_F': 330e-6}}, {'pwm': None}),
])
def test_incompatible_chat_seeds_never_partially_apply(changes, mapping):
    req = circuit_fit_request()
    with pytest.raises(ValueError):
        configuration.agent_action(req, 'configure_identification', {
            'open_panel': True, 'start_after_apply': True, 'changes': changes, 'mapping': mapping})
    assert req.ui_context.options.circuit_fit_initial == {'C_F': 330e-6, 'rL_ohm': .2}


def test_seven_parameter_method_matches_ui_and_rejects_conflicting_requests():
    from backend.schemas import FitOptions, Mapping
    req = request('切换七参数模式')
    for execute in (False, True):
        def merge(**fields):
            action = ConfigureIdentification(open_panel=True, start_after_apply=execute, changes=fields)
            return validate_structure(req, action, fields)[0]
        selected = merge(mode='FULL_STAGE')
        assert (selected.method, selected.pwm_source) == ('circuit_fit', 'measured')
        assert merge(mode='FULL_STAGE', pwm_source='controller').pwm_source == 'controller'
        assert merge(mode='FULL_STAGE', pwm_source='auto').pwm_source == 'controller'
        req.ui_context.mapping = Mapping(time='t', current='i', voltage='v', pwm='gate')
        assert merge(mode='FULL_STAGE', pwm_source='auto').pwm_source == 'measured'
        assert merge(mode='FULL_STAGE', pwm_source='controller').pwm_source == 'controller'
        req.ui_context.mapping = None
        measured = merge(mode='FULL_STAGE', method='pann', pwm_source='auto',
                         inductor_resistance_ohm=.4, winding_capacitance_f=30e-12,
                         capacitor_esr_ohm=.3, capacitor_esl_h=15e-9, switch_resistance_ohm=.04)
        assert measured.pwm_source == 'measured'
        assert merge(mode='FULL_STAGE', method='pann').method == 'pann'
        assert merge(mode='FULL_STAGE', method='pann', pwm_source='measured',
                     inductor_resistance_ohm=.2, winding_capacitance_f=0.,
                     capacitor_esr_ohm=.1, capacitor_esl_h=0., switch_resistance_ohm=.04).method == 'pann'
    with pytest.raises(ValueError, match='circuit_fit'):
        FitOptions(mode='FULL_STAGE', method='weighted_integral')
    req.ui_context.options = selected
    with pytest.raises(ValueError, match='七参数'):
        configuration.batch_action(req, IdentificationPlanProposal(execute=True, clarification='', filename=None,
            pwm_source='unchanged', pwm_evidence='', mode=None, resistance_ohm=None))


def test_incomplete_parasitics_are_editable_but_never_executable():
    from backend.schemas import ChatRequest, FitRequest
    from pydantic import ValidationError
    req = ChatRequest(message='填写电感绕组电阻', ui_context={
        'request_id':'draft', 'options':{'include_parasitics':True}})
    proposal = ConfigureIdentification(open_panel=False, start_after_apply=False, changes={'inductor_resistance_ohm':.25})
    draft, _ = validate_structure(req, proposal, proposal.changes.model_dump(exclude_unset=True))
    assert draft.inductor_resistance_ohm == .25 and draft.capacitor_esr_ohm is None
    req.ui_context.options = draft
    proposal = ConfigureIdentification(open_panel=False, changes={'capacitor_esr_ohm':.12}, start_after_apply=True)
    complete, _ = validate_structure(req, proposal, proposal.changes.model_dump(exclude_unset=True))
    assert complete.capacitor_esr_ohm == .12
    with pytest.raises(ValidationError, match='必须填写'):
        validate_structure(req, ConfigureIdentification(open_panel=False, changes={}, start_after_apply=True), {})
    with pytest.raises(ValidationError, match='必须填写'):
        FitRequest(dataset_id='test', mapping={'time':'t','current':'i','voltage':'v'}, options=draft.model_dump())
    cleared, _ = validate_structure(req, ConfigureIdentification(open_panel=False, changes={}, start_after_apply=False), {'inductor_resistance_ohm':None})
    assert cleared.inductor_resistance_ohm is None
    with pytest.raises(ValidationError):
        ChatRequest(message='x', ui_context={'request_id':'draft','options':{'include_parasitics':True,'capacitor_esr_ohm':-1}})


def test_chat_can_complete_missing_parasitic_fields(monkeypatch):
    from backend.schemas import FitOptionsDraft
    provider(monkeypatch, {'open_panel':False,'changes':{'inductor_resistance_ohm':.25,'capacitor_esr_ohm':.12},'start_after_apply':False})
    req = request('电感绕组电阻0.25欧，电容ESR为0.12欧')
    req.ui_context.options = FitOptionsDraft(include_parasitics=True)
    result = asyncio.run(chat.answer(req, None))
    assert result['ui_action']['changes'] == {'inductor_resistance_ohm':.25,'capacitor_esr_ohm':.12}


@pytest.mark.parametrize('message,changes',[
    ('训练轮数改为300',{'epochs':300}),
    ('时间窗口改为0–0.8 ms',{'start_s':0,'end_s':.0008}),
    ('时间窗口改为100 us到0.8 ms',{'start_s':.0001,'end_s':.0008}),
    ('只把结束时间改为800微秒',{'end_s':.0008}),
    ('Set the time range to 0-.8 ms',{'start_s':0,'end_s':.0008}),
    ('清空开始时间',{'start_s':None}),
    ('关闭滤波',{'pwm_denoise':'none'}),
    ('滤波改为modified-sinc，滤波窗口设为4周期',{'pwm_denoise':'modified_sinc','pwm_filter_cycles':4}),
    ('SG滤波，窗口4周期',{'pwm_denoise':'sg','pwm_filter_cycles':4}),
])
def test_tuning_patch_only_explicit_fields(monkeypatch,message,changes):
    provider(monkeypatch,dict(open_panel=False,changes=changes,start_after_apply=False))
    req=request(message)
    before=req.ui_context.model_dump()
    result=asyncio.run(chat.answer(req,None))
    assert result['ui_action']['changes']==changes, result
    assert not result['ui_action']['start_after_apply']
    assert req.ui_context.model_dump()==before


CASES=[
    ('输入电压改为35 V',{'vin':35}),('开关频率改为80 kHz',{'frequency_hz':80000}),
    ('训练占比设为75%',{'train_fraction':.75}),('窗口初值改为固定测量初值',{'pann_initial_state':'measured'}),
    ('PANN窗口长度改为3周期',{'pann_window_cycles':3}),('PWM来源改为实测',{'pwm_source':'measured'}),
    ('PWM来源改为自动',{'pwm_source':'auto'}),('我确认当前接线和参数一致',{'controller_confirmed':True}),
    ('取消电路确认',{'controller_confirmed':False}),
]
@pytest.mark.parametrize('message,changes',CASES)
def test_all_additional_form_options(monkeypatch,message,changes):
    evidence={'changes.'+key:message for key in changes}
    provider(monkeypatch,dict(open_panel=False,changes=changes,evidence=evidence,start_after_apply=False))
    req=request(message);req.ui_context.options.mode='LC'
    result=asyncio.run(chat.answer(req,None))
    assert result['ui_action']['changes']==changes,result


@pytest.mark.parametrize('key,value',ControllerParameters().model_dump().items())
def test_each_controller_field_is_partial_and_other_values_are_preserved(key,value):
    req=request('设置 '+key+' 为 '+str(value));req.ui_context.options.controller=ControllerParameters(R1_ohm=17000,C2_F=3e-9)
    changes={'controller':{key:value}}
    p=ConfigureIdentification(open_panel=False,start_after_apply=False,changes=changes,evidence={'changes.controller.'+key:req.message})
    merged,_=validate_structure(req,p,changes)
    assert merged.controller.model_dump()=={**req.ui_context.options.controller.model_dump(),key:value}
    assert p.changes.model_dump(exclude_unset=True)==changes


def test_controller_cross_field_limits_and_non_numeric_values():
    with pytest.raises(ValueError):ConfigureIdentification(open_panel=False,start_after_apply=False,changes={'controller':{'R1_ohm':True}})
    req=request('设置占空比下限为0.95');p=ConfigureIdentification(open_panel=False,start_after_apply=False,changes={'controller':{'duty_min':.95}},evidence={'changes.controller.duty_min':req.message})
    with pytest.raises(ValueError):validate_structure(req,p,p.changes.model_dump(exclude_unset=True))


@pytest.mark.parametrize('key,value',dict(time='t',current='i',voltage='v',pwm=None,time_unit='ms',current_unit='mA',voltage_unit='mV').items())
def test_every_mapping_field(key,value):
    req=request('修改映射 '+key+' 为 '+str(value));req.ui_context.columns=['t','i','v','sw'];req.ui_context.mapping={'time':'t','current':'i','voltage':'v','pwm':'sw'}
    # Assignment uses Pydantic explicitly rather than an unchecked test assignment.
    from backend.schemas import Mapping
    req.ui_context.mapping=Mapping.model_validate(req.ui_context.mapping)
    p=ConfigureIdentification(open_panel=False,start_after_apply=False,changes={},mapping={key:value},evidence={'mapping.'+key:req.message})
    _,extra=validate_structure(req,p,{})
    assert extra['mapping']=={key:value}


@pytest.mark.parametrize('section,key,kind',[('assets','csv_id','csv'),('assets','circuit_id','circuit'),('assets','result_id','result'),('analysis','reference_csv_id','csv')])
def test_files_must_come_from_current_private_catalog(section,key,kind):
    req=request('切换到已上传的 example.csv');req.ui_context.catalog=[{'id':'file-1','kind':kind,'name':'example.csv'}]
    p=ConfigureIdentification(open_panel=False,start_after_apply=False,changes={},evidence={section+'.'+key:req.message},**{section:{key:'file-1'}})
    assert validate_structure(req,p,{})[1][section][key]=='file-1'
    req.ui_context.catalog=[]
    with pytest.raises(ValueError):validate_structure(req,p,{})


@pytest.mark.parametrize('key,value',[('truth_L_H',.001),('truth_C_F',.002),('truth_L_H',None),
    ('truth_rL_ohm',.22),('truth_rC_ohm',0),('truth_Cw_F',47e-12),('truth_ESL_H',22e-9),
    ('truth_Ron_ohm',None),('truth_R_ohm',6),('reference_confirmed',True),('calculate_error',True)])
def test_analysis_options(key,value):
    req=request('我确认同一实验同一工况，设置 '+key+' 为 '+str(value)+' 并计算误差')
    p=ConfigureIdentification(open_panel=False,start_after_apply=False,changes={},analysis={key:value},evidence={'analysis.'+key:req.message})
    assert validate_structure(req,p,{})[1]['analysis']=={key:value}


def test_two_method_plan_preserves_tuning_and_nested_controller():
    from test_identification_plan import request as plan_request, proposal
    text='设置训练轮数为300，时间窗口改为0–0.8 ms，R1改为12 kΩ，使用实测PWM运行两种方法'
    parsed=proposal(pwm_source='measured',pwm_evidence='使用实测PWM',tuning={'epochs':300,'start_s':0,'end_s':.0008,'controller':{'R1_ohm':12000}},evidence={'changes.controller.R1_ohm':'R1改为12 kΩ'})
    action=configuration.batch_action(plan_request(text),IdentificationPlanProposal.model_validate(parsed))
    assert action['changes']=={'pwm_source':'measured',**parsed['tuning']}
