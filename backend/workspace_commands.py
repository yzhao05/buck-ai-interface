"""Browser-owned actions. Only propose typed operations against the requesting workspace."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .knowledge_base.ui import UI_DOCUMENTS


class Model(BaseModel):
    model_config = ConfigDict(extra='forbid')


Name = Annotated[str, Field(min_length=1, max_length=1024)]


class Record(Model):
    id: Name
    name: str = Field(max_length=512)
    kind: Literal['wave', 'run']
    method: str = Field(default='', max_length=64)
    seven_pann: bool = False


class WorkspaceContext(Model):
    request_id: str = Field(min_length=1, max_length=128)
    device: str = Field(max_length=100)
    records: list[Record] = Field(max_length=600)
    controls: dict[str, list[Annotated[str,Field(max_length=128)]]] = Field(default_factory=dict,max_length=500)


class Compare(Model):
    op: Literal['compare']
    reference_source: Literal['auto','measured'] | None = None
    selection: Literal['current','latest'] | None = None
    method: Literal['all', 'pann', 'circuit_fit', 'weighted_integral', 'integral'] | None = None
    wave_a: Name | None = None
    wave_b: Name | None = None
    run_a: Name | None = None
    run_b: Name | None = None
    then: Literal['view', 'explain', 'export', 'diagnose'] = 'view'


class Control(Model):
    op: Literal['activate', 'set', 'expand', 'collapse', 'focus', 'choose']
    target: str = Field(pattern=r'^[a-zA-Z][\w-]{0,99}$')
    value: str | None = Field(default=None, max_length=1024)


class Zoom(Model):
    op: Literal['zoom']
    start_s: float = Field(allow_inf_nan=False)
    end_s: float = Field(allow_inf_nan=False)


class Command(Model):
    instruction_quote: str = Field(min_length=1, max_length=4000)
    steps: list[Compare | Control | Zoom] = Field(min_length=1, max_length=20)


CONTROLS = {c for doc in UI_DOCUMENTS for c in doc['controls']}


def tool(name, description, schema):
    return {'type':'function', 'function':{'name':name, 'description':description, 'parameters':schema}}


CATALOG = tool('read_workspace_catalog', 'List current-device wave/run IDs and filenames (newest first per kind) or controls with their allowed option values. Filter by name or ID. For PANN use seven_pann records. For control usage and Chinese names search the UI knowledge base.',
               {'type':'object','properties':{'query':{'type':'string'},'kind':{'enum':['wave','run','control']}},'additionalProperties':False})
schema = Command.model_json_schema()
# Keep the tool portable across function-call providers that do not resolve local $refs.
schema['properties']['steps']['items'] = {'anyOf':[t.model_json_schema() for t in (Compare, Control, Zoom)]}
schema.pop('$defs', None)
OPERATE = tool('operate_workspace', 'Apply explicit user commands to the real UI. For comparisons use a compare step: selection=latest for the last two, current to keep the displayed selection. Named wave/run IDs come from read_workspace_catalog. Use then=explain, export or diagnose when requested. For other controls use IDs from UI help. Values for select controls can be option values or exact visible labels. Use existing identification tools for fit configuration/start. Use focus for credentials, local file choice or protected settings; never request secrets in chat.', schema)


def catalog(ctx, args):
    query = str(args.get('query','')).casefold()
    if args.get('kind')=='control':
        return [{'id':k,'options':v} for k,v in ctx.controls.items() if k in CONTROLS and query in k.casefold()][:100]
    return [r.model_dump() for r in ctx.records if (not args.get('kind') or args['kind']==r.kind)
            and (query in r.name.casefold() or query in r.id.casefold())][:100]


def proposal(request, arguments):
    command = Command.model_validate(arguments)
    if not command.instruction_quote.strip() or command.instruction_quote.strip() not in request.message:
        raise ValueError('Quote the current user instruction requesting this action.')
    ctx = request.workspace_context
    by_kind = {kind:{r.id:r for r in ctx.records if r.kind==kind} for kind in ('wave','run')}
    for step in command.steps:
        if isinstance(step, Compare):
            if step.reference_source == 'auto' and step.wave_a:
                raise ValueError('Select a measured waveform A or the automatic model reference.')
            for kind in by_kind:
                a,b = (getattr(step,kind+'_'+s) for s in ('a','b'))
                if a and a==b:
                    raise ValueError('Select two distinct records.')
                for key in (a,b):
                    if key is None:
                        continue
                    row = by_kind[kind].get(key)
                    if not row or (kind=='run' and step.method not in (None,'all') and
                                   (row.method!=step.method or (step.method=='pann' and not row.seven_pann))):
                        raise ValueError('Record or method does not match the current workspace catalog.')
        elif isinstance(step, Zoom):
            if step.end_s <= step.start_s:
                raise ValueError('Supply an increasing waveform time interval in seconds.')
        elif step.target not in CONTROLS:
            raise ValueError('Unknown control. Search the UI knowledge base for its control ID.')
        elif step.op in ('set','choose') and step.value is None:
            raise ValueError('Supply a value or exact item name.')
        elif step.op == 'set' and step.target in {'api-url','access-token','sync-code','plecs-executable','plecs-model-directory'}:
            raise ValueError('Use focus to open the original settings field; enter connection details on the device.')
    return {'type':'workspace_command','id':ctx.request_id,'steps':[s.model_dump(exclude_none=True) for s in command.steps]}
