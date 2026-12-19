"""Agent-selected full-text access independent of keyword ranking."""
import asyncio
import json
from pathlib import Path

import pytest

from backend import chat
from backend.knowledge import DOCUMENTS, list_knowledge, read_knowledge, retrieve
from backend.knowledge_base.ui import UI_DOCUMENTS
from backend.schemas import ChatRequest
from test_agent_knowledge import fake_provider, no_execution, run


def call(name, **arguments):
    return {'role': 'assistant', 'content': None, 'tool_calls': [{
        'id': name, 'type': 'function', 'function': {
            'name': name, 'arguments': json.dumps(arguments)}}]}


def test_catalogue_pages_cover_every_document_once_without_full_text():
    ids, offset = [], 0
    while offset is not None:
        page = list_knowledge(offset=offset, limit=7)
        assert page['total'] == len(DOCUMENTS)
        assert all(d['summary'] and 'content' not in d for d in page['entries'])
        ids.extend(d['id'] for d in page['entries'])
        offset = page['next_offset']
    assert ids == [d['id'] for d in DOCUMENTS]
    categories = [list_knowledge(category=category, limit=100) for category in ('method', 'formula', 'ui','fault')]
    assert [p['total'] for p in categories] == [9, 27, len(UI_DOCUMENTS),16]
    assert {d['id'] for d in categories[2]['entries']} == {d['id'] for d in UI_DOCUMENTS}
    manual_ids = {d['id'] for d in DOCUMENTS if d.get('kind') == 'manual'}
    assert list_knowledge(category='manual')['total'] == len(manual_ids)
    assert set(ids) == manual_ids | {d['id'] for page in categories for d in page['entries']}
    assert list_knowledge(offset=10000)['entries'] == []


def test_direct_read_is_complete_ordered_and_reports_missing_ids():
    result = read_knowledge(['ui-overview', 'unknown-id', 'buck-map', 'ui-overview'])
    assert [d['id'] for d in result['documents']] == ['ui-overview', 'buck-map']
    assert result['missing_ids'] == ['unknown-id']
    assert result['documents'][1] == next(d for d in DOCUMENTS if d['id'] == 'buck-map')
    result['documents'][1]['references'].clear()
    assert read_knowledge(['buck-map'])['documents'][0]['references']


@pytest.mark.parametrize("component, ids", [
    ("capacitor", ["F01","F02","F03","F04","C01","C02"]),
    ("inductor", ["F05","F06","F07"]),
    ("mosfet", ["F08","F09","F13"]),
    ("diode", ["F10","F11"]),
    ("gate_driver", ["F12"]),
    ("load", ["T01"]),
])
def test_fault_index_filters_before_pagination(component, ids):
    page = list_knowledge("fault", component=component, limit=1)
    assert page["total"] == len(ids)
    found = page["entries"] + list_knowledge(component=component, offset=1)["entries"]
    assert [row["fault_id"] for row in found] == ids
    assert all(row["component"] == component and row["component_name_en"] for row in found)
    assert all("content" not in row for row in found)
    found[0]["aliases"].clear()
    assert read_knowledge([found[0]["id"]])["documents"][0]["aliases"]


def test_separate_operating_controls_and_old_names():
    assert list_knowledge(case_type="fault")["total"] == 13
    assert list_knowledge(case_type="operating_change")["entries"][0]["fault_id"] == "T01"
    controls = list_knowledge(component="电容", case_type="parameter_step")
    assert [e["fault_id"] for e in controls["entries"]] == ["C01", "C02"]
    assert {e["fault_id"] for e in retrieve("电容故障", 8)} == {"F01","F02","F03","F04"}
    assert retrieve("匝间短路", component="inductor")[0]["fault_id"] == "F06"
    assert retrieve("栅源钳位", component="MOSFET")[0]["fault_id"] == "F13"
    assert retrieve("F13", component="gate_driver") == []
    assert retrieve("MOSFET 驱动信号丢失", component="mosfet") == []
    assert retrieve("MOSFET faults", component="inductor") == []
    assert retrieve("电容故障", case_type="parameter_step") == []
    assert [d["fault_id"] for d in retrieve("电容有哪些故障", component="capacitor")] == ["F01","F02","F03","F04"]
    assert [d["fault_id"] for d in retrieve("MOSFET 故障有哪些", case_type="fault")] == ["F08","F09","F13"]
    assert [d["fault_id"] for d in retrieve("电容故障有哪些", component="capacitor")] == ["F01","F02","F03","F04"]
    assert retrieve("F6",component="inductor")[0]["fault_id"] == "F06"
    assert not list_knowledge(component="load", case_type="fault")["entries"]


@pytest.mark.parametrize("kwargs", [
    dict(category="manual", component="inductor"),
    dict(component="unknown"), dict(component=["diode"]),
    dict(case_type="all"), dict(case_type=True),
    dict(manual_id="04", component="capacitor"),
])
def test_fault_filters_never_fall_back_to_other_categories(kwargs):
    with pytest.raises(ValueError):
        list_knowledge(**kwargs)


def test_harness_search_separates_the_same_query_by_component(monkeypatch):
    requests = fake_provider(monkeypatch, [
        call('list_knowledge',category="fault", component="mosfet",case_type="fault"),
        call('search_knowledge',query="短路",component="capacitor",case_type="fault",top_k=1),
        call('search_knowledge',query="短路",component="diode",case_type="fault",top_k=1),
        call('search_knowledge',query="短路",component="diode",case_type="fault",top_k=1),
        {'role':'assistant','content':'电容短路与续流二极管短路。[kb:fault-f02][kb:fault-f11]'}])
    result = run()
    catalogue, cap, diode, repeat = [json.loads(req['messages'][-1]['content']) for req in requests[1:]]
    assert {r['fault_id'] for r in catalogue['entries']} == {'F08','F09','F13'}
    assert cap['documents'][0]['fault_id'] == 'F02'
    assert diode['documents'][0]['fault_id'] == 'F11' and not diode.get('cached')
    assert repeat['cached'] and repeat['component']=='diode'
    assert [t['component'] for t in result['tool_calls']] == ['mosfet','capacitor','diode','diode']
    assert {d['id'] for d in result['sources']} == {'fault-f02','fault-f11'}
    for name in ('list_knowledge','search_knowledge'):
        tool = next(t['function'] for t in requests[0]['tools'] if t['function']['name']==name)
        props = tool['parameters']['properties']
        assert 'gate_driver' in props['component']['enum'] and 'operating_change' in props['case_type']['enum']


def test_manual_catalogue_and_curve_lookup_through_agent(monkeypatch):
    overview = list_knowledge('manual', limit=12)
    assert [d['id'] for d in overview['entries']] == [f'manual-{i:02d}' for i in range(1, 13)]
    found = retrieve('Murata MLCC DC bias example capacitance', 4)
    curve = next(d for d in found if d.get('locator') == 'image1' and '-curve-' in d['id'])
    key = curve['id']
    assert any(d['id'] == key for d in list_knowledge('manual', manual_id='06', limit=100)['entries'])
    replies = [call('read_knowledge', ids=[key], x_value=3),
               {'role': 'assistant', 'content': f'图示读数约为 −19%。[kb:{key}]'}]
    requests = fake_provider(monkeypatch, replies)
    result = run()
    point = json.loads(requests[1]['messages'][-1]['content'])['curve_lookup']
    assert point['status'] == 'sample' and -21 < point['y'] < -18 and point['y_unit'] == '%'
    assert result['sources'][0]['id'] == key
    assert read_knowledge([key], x_value=3.25)['curve_lookup']['status'] == 'between_samples'
    outside = read_knowledge([key], x_value=7)['curve_lookup']
    assert outside['status'] == 'outside_sampled_range' and outside['y'] is None


def test_tdk_catalogue_and_legacy_lookup_agree():
    key = 'tdk-slf12565t-470m2r4-pf-dc-bias'
    for category in ('all', 'manual'):
        offset, ids = 0, []
        while offset is not None:
            page = list_knowledge(category, offset=offset, limit=7, manual_id='08')
            ids.extend(entry['id'] for entry in page['entries'])
            offset = page['next_offset']
        assert ids.count(key) == 1
    for current, expected in [(3, 42.8), (3.75, 38.1), (5, None)]:
        value = read_knowledge([key], x_value=current)['curve_lookup']
        assert value == read_knowledge([key], dc_current_A=current)['curve_lookup']
        assert value['inductance_uH'] == expected


@pytest.mark.parametrize('query', ['744373460082', '查744373460082的额定电流', 'Part 744373460082.'])
def test_numeric_part_number_selects_its_source(query):
    hit, = retrieve(query, 1)
    assert hit['manual_id'] == '09'
    assert '744373460082' in hit['title'] + hit['content']


def test_distributed_manual_data_contains_only_project_reference_entries():
    import csv
    from backend.knowledge_base.manuals import PUBLIC_CSV
    with PUBLIC_CSV.open(encoding='utf-8-sig', newline='') as stream:
        rows = list(csv.DictReader(stream))
    assert {r['manual_id'] for r in rows if r['kind'] == 'overview'} == {f'{i:02d}' for i in range(1, 13)}
    assert {r['kind'] for r in rows} == {'overview', 'curve', 'specification'}
    assert all(len(json.loads(r['points_json'])) == 3 for r in rows if r['kind'] == 'curve')


def test_catalogue_ids_sources_and_ui_summaries_are_connected():
    root = Path(__file__).resolve().parents[1]
    assert len({d['id'] for d in DOCUMENTS}) == len(DOCUMENTS)
    for entry in list_knowledge(limit=100)['entries']:
        doc = read_knowledge([entry['id']])['documents'][0]
        assert entry['title'] == doc['title']
        for reference in doc.get('references', []):
            if reference.get('path'):
                assert (root / reference['path']).is_file()
        for source in doc.get('implementation_sources', []):
            assert (root / source).is_file()
        if entry['category'] == 'ui':
            assert not entry['summary'].startswith('位置/控件：')
            assert entry['summary'] in doc['content']


def test_search_results_do_not_mutate_direct_read_sources():
    found = retrieve('控制电路 R1 R2 R3 R4 C2 C3 节点方程', 8)
    doc = next(d for d in found if d.get('references'))
    original = read_knowledge([doc['id']])['documents'][0]
    doc['references'].clear()
    assert read_knowledge([doc['id']])['documents'][0] == original


@pytest.mark.parametrize('name,arguments', [
    ('list_knowledge', {'query': 'Buck'}),
    ('list_knowledge', {'offset': True}),
    ('read_knowledge', {'ids': ['buck-map'], 'extra': 1}),
    ('read_knowledge', {'ids': ['buck-map', None]}),
])
def test_invalid_tool_call_cannot_create_citation_evidence(monkeypatch, name, arguments):
    requests = fake_provider(monkeypatch, [call(name, **arguments),
        {'role': 'assistant', 'content': '未经读取的结论。[kb:buck-map]'}])
    result = run()
    assert 'error' in json.loads(requests[1]['messages'][-1]['content'])
    assert result['tool_calls'][0]['status'] == '未执行'
    assert result['retrieved_sources'] == []
    assert result['error_code'] == 'citation_validation_failed'


@pytest.mark.parametrize('arguments', [{'offset': True}, {'offset': -1}, {'limit': 0}, {'limit': 101}, {'category': 'unknown'}])
def test_invalid_catalogue_arguments(arguments):
    with pytest.raises(ValueError):
        list_knowledge(**arguments)


@pytest.mark.parametrize('ids', [[], 'buck-map', [None], [''], ['buck-map'] * 9])
def test_invalid_read_arguments(ids):
    with pytest.raises(ValueError):
        read_knowledge(ids)


def test_agent_browses_and_selects_full_text_without_search(monkeypatch):
    monkeypatch.setattr(chat, 'retrieve', lambda *args: pytest.fail('BM25 must not run'))
    requests = fake_provider(monkeypatch, [
        call('list_knowledge', category='formula', limit=10),
        call('list_knowledge', category='formula', offset=10, limit=10),
        call('read_knowledge', ids=['buck-map', 'buck-physics']),
        call('read_knowledge', ids=['identification-limits']),
        {'role': 'assistant', 'content': '模型与验证的适用范围。[kb:buck-map][kb:identification-limits]'}])
    result = run()
    assert result['mode'] == 'deepseek'
    assert {d['id'] for d in result['sources']} == {'buck-map', 'identification-limits'}
    assert {d['id'] for d in result['retrieved_sources']} == {'buck-map', 'buck-physics', 'identification-limits'}
    assert all(request['tool_choice'] == 'auto' for request in requests)
    assert json.loads(requests[1]['messages'][-1]['content'])['next_offset'] == 10


@pytest.mark.parametrize('tool', [call('list_knowledge', limit=100), call('read_knowledge', ids=['invented'])])
def test_catalogue_or_missing_id_does_not_authorize_citation(monkeypatch, tool):
    fake_provider(monkeypatch, [tool, {'role': 'assistant', 'content': '未经读取的结论。[kb:buck-map]'}])
    result = run()
    assert result['error_code'] == 'citation_validation_failed'
    assert result['retrieved_sources'] == []


def test_new_tools_available_in_bound_result_analysis(monkeypatch):
    from backend import harness_runtime
    monkeypatch.setenv('DEEPSEEK_API_KEY', 'test-only')

    async def harness(messages, tools, execute, budget):
        assert {'list_knowledge', 'read_knowledge'} <= {t['function']['name'] for t in tools}
        assert (await execute('list_knowledge', {'category': 'method'}))['count'] == 9
        assert (await execute('read_knowledge', {'ids': ['identification-limits']}))['count'] == 1
        return '验证范围说明。[kb:identification-limits]'

    monkeypatch.setattr(harness_runtime, 'run', harness)
    async def invoke(name):
        assert name == 'get_identification_result'
        return {'parameters': {}, 'diagnostics': {}}
    result = asyncio.run(chat.answer(ChatRequest(message='解释结果', result_id='result-1', current_result_analysis=True), invoke))
    assert result['mode'] == 'deepseek'


def test_new_tools_are_safe_to_replay():
    from backend.agent_tasks import REPLAYABLE_READS
    assert {'list_knowledge', 'read_knowledge'} <= REPLAYABLE_READS
