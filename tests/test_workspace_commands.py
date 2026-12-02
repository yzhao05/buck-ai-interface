import asyncio
import json

import pytest
from backend import chat,workspace_commands
from backend.schemas import ChatRequest
from test_agent_knowledge import fake_provider,no_execution


def test_chat_proposes_only_bound_comparison(monkeypatch):
    message='对比当前设备的两次七参数 PANN 结果'
    request=ChatRequest(message=message,workspace_context={'request_id':'req','device':'','records':[
        {'kind':'run','id':k,'name':k+'.csv','method':'pann','seven_pann':True} for k in ['a','b']]})
    command={'instruction_quote':message,'steps':[{'op':'compare','method':'pann','run_a':'a','run_b':'b'}]}
    def tool(name,args):
        return {'role':'assistant','content':None,'tool_calls':[{'id':name,'type':'function',
                'function':{'name':name,'arguments':json.dumps(args)}}]}
    calls=fake_provider(monkeypatch,[tool('read_workspace_catalog',{'kind':'run'}),tool('operate_workspace',command),
                                     {'role':'assistant','content':'等待界面回执。'}])
    result=asyncio.run(chat.answer(request,no_execution))
    assert result['ui_action']['steps'][0]['run_b']=='b' and result['ui_action']['id']=='req'
    assert 'read_workspace_catalog' in [t['function']['name'] for t in calls[0]['tools']]
    for invalid in [dict(op='compare',run_a='foreign'),dict(op='compare',method='circuit_fit',run_b='b'),
                    dict(op='activate',target='unknown'),dict(op='set',target='baseline-L_uH')]:
        with pytest.raises(ValueError):
            workspace_commands.proposal(request,dict(command,steps=[invalid]))
    with pytest.raises(ValueError):
        workspace_commands.proposal(request,dict(command,instruction_quote='another message'))
    with pytest.raises(ValueError):
        ChatRequest(**dict(request.model_dump(),current_result_analysis=True))
    zoom={'op':'zoom','start_s':2e-5,'end_s':2.2e-5}
    assert workspace_commands.proposal(request,dict(command,steps=[zoom]))['steps']==[zoom]
    with pytest.raises(ValueError):
        workspace_commands.proposal(request,dict(command,steps=[dict(zoom,end_s=0)]))
