"""Provider-neutral accounting, recovery and structured local events."""
import json
import math
import time
from .config import ConfigError

CATEGORIES=('input','output','cacheRead','cacheWrite')
LIMITS={'max_total_tokens':'tokens','max_estimated_cost_usd':'cost_usd',
        'max_uncached_input_tokens':'input','max_output_tokens':'output',
        'max_cache_read_tokens':'cacheRead','max_cache_write_tokens':'cacheWrite',
        'max_model_turns':'model_turns','max_tool_calls':'tool_calls'}

def event(folder,kind,**data):
    with (folder/'events.jsonl').open('a',encoding='utf-8') as f:
        f.write(json.dumps(dict(version=1,time=time.time(),type=kind,**data),allow_nan=False)+'\n')

def record_usage(state,result):
    usage=state.setdefault('usage',{k:0 for k in CATEGORIES})
    if result.get('usage') is None:
        state['unknown_categories']=state.get('unknown_categories',0)+1
    else:
        for k in CATEGORIES: usage[k]+=result['usage'][k]
    for k in ('model_turns','tool_calls'):
        if result.get(k) is None: state['unknown_'+k]=state.get('unknown_'+k,0)+1
        else: state[k]=state.get(k,0)+result[k]

def budget_reason(state,limits):
    for limit,key in LIMITS.items():
        if limit not in limits: continue
        if key in CATEGORIES:
            value=state.get('usage',{}).get(key,0)
            unknown=state.get('unknown_categories',0)
        else:
            value=state.get(key,0)
            unknown=state.get({'tokens':'unknown_usage','cost_usd':'unknown_cost'}.get(key,'unknown_'+key),0)
        if unknown or value>=limits[limit]:
            return f'{limit} reached or unknown telemetry'
    return None

def extend_limits(state,extensions):
    limits=state['config']['limits']
    for k,v in extensions.items():
        if k not in LIMITS or k not in limits:
            raise ConfigError('only existing resource limits can be extended: '+k)
        if type(v) not in (int,float) or not math.isfinite(v) or v<=limits[k] or (k!='max_estimated_cost_usd' and type(v) is not int):
            raise ConfigError('extension must be a strictly greater finite limit: '+k)
    limits.update(extensions)

def recover_usage(folder,state):
    if 'usage' in state: return
    from .omp import parse_events
    steps={x['id']:x for x in state['config']['steps']}
    steps['finish']=state['config']['finish']
    state['usage']={k:0 for k in CATEGORIES}
    for h in state['history']:
        step=steps.get(h['step'],{})
        if step.get('type')!='agent': continue
        a=state['config']['agents'][step['agent']]
        r={}
        if a.get('provider')=='omp':
            try:
                r=parse_events(folder/'artifacts'/f"{h['sequence']:06d}-{h['step']}"/'stdout.log',a,{'outcome':'recovery'})
                if r.get('tokens')!=h.get('tokens'): r={}
            except (OSError,ValueError,TypeError,KeyError,AttributeError): r={}
        record_usage(state,r)
    # Unrecorded uncertain invocations cannot be reconstructed safely.
    missing=max(0,state['agent_invocations']-sum(steps.get(h['step'],{}).get('type')=='agent' for h in state['history']))
    for _ in range(missing): record_usage(state,{})

def diagnostic(folder,sid,seq,r):
    path=folder/'artifacts'/f'{seq:06d}-{sid}'
    print(f"Failure: {sid} | exit={r.get('exit_code','unknown')} | {r.get('detail','inspect stderr')}",flush=True)
    print(f"Logs: {path}",flush=True)
    try:
        with (path/'stderr.log').open('rb') as f:
            print(f.read(4096).decode('utf-8','replace').strip(),flush=True)
    except OSError: pass
