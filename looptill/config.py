"""Strict configuration parsing. No evaluation of arbitrary expressions."""
import json
import math
import re
import tomllib
from pathlib import Path

class ConfigError(ValueError):
    pass

TERMINALS = {'complete', 'next_iteration', 'suspend', 'failed'}
DEFAULTS = dict(max_iterations=20, max_steps=200, max_agent_invocations=50,
                max_duration_seconds=7200, max_step_seconds=600)

def require(ok, message):
    if not ok:
        raise ConfigError(message)

def keys(obj, allowed, where):
    require(isinstance(obj, dict), f'{where}: expected table')
    require(not set(obj)-set(allowed), f'{where}: unknown fields {sorted(set(obj)-set(allowed))}')

def positive(n):
    return type(n) in (int, float) and math.isfinite(n) and n > 0

def get_path(obj, path):
    for part in path.split('.'):
        if not isinstance(obj, dict) or part not in obj:
            raise KeyError(path)
        obj = obj[part]
    return obj

def compare(a, op, b=None):
    if op == 'exists': return True
    if op == 'eq': return type(a) is type(b) and a == b or type(a) in (int,float) and type(b) in (int,float) and a == b
    if op == 'ne': return not compare(a, 'eq', b)
    if type(a) not in (int,float) or type(b) not in (int,float):
        raise ConfigError('ordered comparisons require numbers')
    return {'lt': lambda: a<b, 'lte':lambda:a<=b, 'gt':lambda:a>b, 'gte':lambda:a>=b}[op]()

def load(path, provider=None):
    path = Path(path).resolve()
    with path.open('rb') as f: c = tomllib.load(f)
    keys(c, ['name','limits','steps','agents','finish','progress','execution'], 'workflow')
    require(isinstance(c.get('name'),str) and c['name'].strip(), 'name required')
    limits = c.setdefault('limits', {})
    keys(limits, [*DEFAULTS,'max_total_tokens','max_estimated_cost_usd','max_uncached_input_tokens','max_output_tokens','max_cache_read_tokens','max_cache_write_tokens','max_model_turns','max_tool_calls'], 'limits')
    for k,v in DEFAULTS.items(): limits.setdefault(k,v)
    for k,v in limits.items():
        require(positive(v) and (k=='max_estimated_cost_usd' or type(v) is int), f'invalid limit {k}')
    execution = c.setdefault('execution', {})
    keys(execution, ['provider','executable'], 'execution')
    if provider is not None and provider != execution.get('provider','claude'):
        execution.pop('executable',None)
        execution['provider']=provider
    execution.setdefault('provider','claude')
    require(execution['provider'] in ('claude','omp'),'unsupported execution provider')
    if 'executable' in execution: require(isinstance(execution['executable'],str) and execution['executable'],'invalid executable')
    agents = c.setdefault('agents', {})
    require(isinstance(agents,dict), 'agents must be a table')
    for name,a in agents.items():
        keys(a,['prompt','prompt_file','model','effort','tools','allowed_tools','max_turns','timeout_seconds','max_estimated_cost_usd','context','outcomes','data_fields','provider','executable'], f'agent {name}')
        require(('prompt' in a) != ('prompt_file' in a), f'agent {name}: exactly one prompt or prompt_file')
        if 'prompt_file' in a:
            p=(path.parent/a.pop('prompt_file')).resolve(); a['prompt']=p.read_text(encoding='utf-8')
        require(isinstance(a['prompt'],str) and a['prompt'].strip(),f'agent {name}: empty prompt')
        a.setdefault('provider',execution['provider'])
        require(a['provider'] in ('claude','omp'),f'agent {name}: unsupported provider')
        a.setdefault('executable',execution.get('executable',a['provider']) if a['provider']==execution['provider'] else a['provider'])
        require(isinstance(a['executable'],str) and a['executable'],f'agent {name}: invalid executable')
        if a['provider']=='omp':
            require('max_turns' not in a,f'agent {name}: OMP does not support max_turns; use timeout_seconds and invocation limits')
            require(not a.get('allowed_tools'),f'agent {name}: OMP uses tools, not Claude allowed_tools')
            a.setdefault('tools',['read','grep'])
            require(all(isinstance(t,str) and t in ('read','grep','find','ls','edit','write','bash') for t in a['tools']),f'agent {name}: use explicit supported OMP built-in tool names')
        a.setdefault('max_turns',12); a.setdefault('tools',['Read','Grep','Glob']); a.setdefault('allowed_tools',[])
        a.setdefault('context',[]); a.setdefault('outcomes',['success','failure'])
        fields=a.setdefault('data_fields',{})
        require(isinstance(fields,dict) and all(isinstance(k,str) and k and v in ('string','integer','number','boolean') for k,v in fields.items()),f'agent {name}: invalid data_fields')
        for k in ('tools','allowed_tools','context','outcomes'):
            require(isinstance(a[k],list) and all(isinstance(x,str) and x for x in a[k]),f'agent {name}: invalid {k}')
        require(bool(a['outcomes']) and not set(a['outcomes']) & {'timeout','error','budget','denied'},f'agent {name}: invalid outcomes')
        require(type(a['max_turns']) is int and a['max_turns']>0,f'agent {name}: invalid max_turns')
        for k in ('model','effort'):
            if k in a: require(isinstance(a[k],str) and a[k],f'agent {name}: invalid {k}')
        for k in ('timeout_seconds','max_estimated_cost_usd'):
            if k in a: require(positive(a[k]), f'agent {name}: invalid {k}')
    steps=c.get('steps'); require(isinstance(steps,list) and bool(steps),'at least one [[steps]] required')
    ids=[]
    def step(s, where, finish=False):
        keys(s,['id','type','command','agent','field','operator','value','on','timeout_seconds','max_visits','cwd','consecutive_successes','expect'],where)
        t=s.get('type'); require(t in ('command','agent','condition','approval'),f'{where}: invalid type')
        if t=='command': require(isinstance(s.get('command'),list) and bool(s['command']) and all(isinstance(x,str) and x for x in s['command']),f'{where}: command must be argv array')
        if t=='agent': require(s.get('agent') in agents,f'{where}: unknown agent')
        if t=='condition':
            require(isinstance(s.get('field'),str) and s.get('operator') in ('exists','eq','ne','lt','lte','gt','gte'),f'{where}: invalid condition')
            require(s['operator']=='exists' or 'value' in s,f'{where}: missing value')
        for k in ('timeout_seconds','max_visits','consecutive_successes'):
            if k in s: require(type(s[k]) is int and s[k]>0,f'{where}: invalid {k}')
        if 'cwd' in s: require(isinstance(s['cwd'],str),f'{where}: invalid cwd')
        require(isinstance(s.get('on',{}),dict),f'{where}: invalid transitions')
        if finish: require(t!='approval' and not s.get('on'), 'finish cannot have transitions or approval')
    for s in steps:
        step(s,'step'); i=s.get('id'); require(isinstance(i,str) and re.fullmatch(r'[A-Za-z0-9_-]+',i) and i not in TERMINALS|{'finish'},f'invalid step id {i}'); ids.append(i)
    require(len(set(ids))==len(ids),'duplicate step ids')
    for s in steps:
        for out,target in s.get('on',{}).items(): require(isinstance(target,str) and target in set(ids)|TERMINALS|{'finish'},f'unknown transition {target}')
    require('finish' in c,'[finish] required'); step(c['finish'],'finish',True)
    if 'progress' in c:
        p=c['progress']; keys(p,['field','direction','min_delta','max_stalled_iterations'],'progress')
        require(isinstance(p.get('field'),str) and p.get('direction') in ('minimize','maximize'),'invalid progress')
        require(type(p.get('max_stalled_iterations')) is int and p['max_stalled_iterations']>0,'progress requires max_stalled_iterations')
        require(type(p.get('min_delta',0)) in (int,float) and math.isfinite(p.get('min_delta',0)) and p.get('min_delta',0)>=0,'invalid progress min_delta')
    try: json.dumps(c,allow_nan=False)
    except (ValueError,TypeError) as e: raise ConfigError(f'configuration must be JSON-compatible: {e}') from e
    return c
