"""Oh My Pi headless adapter; provider-specific transport stays outside the runner."""
import json
import math

def parse_events(path,a,result):
    messages=[]; terminal=False
    with path.open(encoding='utf-8') as stream:
        for line in stream:
            if len(line)>4_000_000: raise ValueError('OMP event too large')
            if not line.strip(): continue
            event=json.loads(line)
            if event.get('type')=='message_end':
                msg=event.get('message',{})
                if msg.get('role')=='assistant': messages.append(msg)
            if event.get('type')=='agent_end': terminal=True
    if not messages or not terminal: raise ValueError('missing OMP terminal assistant evidence')
    usage=[m.get('usage') for m in messages]
    keys=('input','output','cacheRead','cacheWrite')
    if all(isinstance(u,dict) and all(type(u.get(k)) is int and u[k]>=0 for k in keys) for u in usage):
        result['usage']={k:sum(u[k] for u in usage) for k in keys}
        result['tokens']=sum(result['usage'].values())
    if all(isinstance(u,dict) and isinstance(u.get('cost'),dict) and type(u['cost'].get('total')) in (int,float) and math.isfinite(u['cost']['total']) and u['cost']['total']>=0 for u in usage):
        result['cost_usd']=sum(u['cost']['total'] for u in usage)
    result['model_turns']=len(messages)
    result['tool_calls']=sum(b.get('type')=='toolCall' for m in messages for b in m.get('content',[]))
    if result['outcome']!='success': return result
    final=messages[-1]
    if final.get('stopReason')!='stop': raise ValueError('OMP did not finish normally')
    raw=''.join(b.get('text','') for b in final.get('content',[]) if b.get('type')=='text').strip()
    obj=json.loads(raw,parse_constant=lambda x: (_ for _ in ()).throw(ValueError(x)))
    if not isinstance(obj,dict) or set(obj)!= {'outcome','summary','data'} or obj['outcome'] not in a['outcomes'] or not isinstance(obj['summary'],str) or not isinstance(obj['data'],dict):
        raise ValueError('invalid OMP result')
    fields=a['data_fields']; types={'string':(str,), 'integer':(int,), 'number':(int,float), 'boolean':(bool,)}
    if set(obj['data'])!=set(fields) or any(type(obj['data'][k]) not in types[v] for k,v in fields.items()):
        raise ValueError('OMP result data does not match configured fields')
    result.update(outcome=obj['outcome'],summary=obj['summary'][:2000],data=obj['data'])
    return result

def run_omp(a,schema,prompt,cwd,folder,timeout,stop,caps,execute):
    argv=[a.get('executable','omp'),'-p','--mode','json','--no-session','--no-title','--no-tools','--no-skills','--no-rules','--no-context-files']
    if a['tools']: argv+=['--tools',','.join(a['tools'])]
    if a.get('model'): argv+=['--model',a['model']]
    if a.get('effort'): argv+=['--thinking',a['effort']]
    if caps: argv+=['--max-cost',str(min(caps))]
    prompt+='\nReturn exactly one JSON object, no Markdown fences, matching this schema:\n'+json.dumps(schema)
    if len(prompt.encode())>64000: return {'outcome':'error','detail':'prompt/context exceeds 64 KB'}
    r=execute(argv,cwd,folder,timeout,stop,prompt)
    if r.get('exit_code')==3: r['outcome']='budget'
    elif r['outcome']=='failure': r['outcome']='error'
    try: return parse_events(folder/'stdout.log',a,r)
    except (OSError,ValueError,KeyError,TypeError,AttributeError) as exc:
        if r['outcome']=='success': r.update(outcome='error',detail=f'invalid OMP response: {exc}')
        return r
