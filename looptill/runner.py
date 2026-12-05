"""Sequential state machine, persisted after each transition."""
import fcntl
import hashlib
import json
import math
import os
import time
import uuid
from pathlib import Path
from .config import get_path, ConfigError
from .executors import run_step
from .telemetry import budget_reason, record_usage, recover_usage, extend_limits, event, diagnostic

def digest(obj): return hashlib.sha256(json.dumps(obj,sort_keys=True,allow_nan=False).encode()).hexdigest()
def save(folder,s):
    p=folder/'state.json'; tmp=folder/'state.tmp'
    with tmp.open('w',encoding='utf-8') as f:
        json.dump(s,f,indent=2,allow_nan=False); f.flush(); os.fsync(f.fileno())
    os.replace(tmp,p)
    fd=os.open(folder,os.O_DIRECTORY)
    try: os.fsync(fd)
    finally: os.close(fd)

def read(folder): return json.loads((folder/'state.json').read_text())
def new(config,project,root):
    root.mkdir(parents=True,exist_ok=True,mode=0o700)
    folder=root/(time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8]); folder.mkdir(mode=0o700)
    s=dict(name=config['name'],project=str(Path(project).resolve()),config=config,config_digest=digest(config),status='suspended',reason='new',step=config['steps'][0]['id'],iteration=1,visits={},steps=0,agent_invocations=0,tokens=0,cost_usd=0.0,unknown_usage=0,unknown_cost=0,elapsed=0.0,results={},history=[],success_streak=0,best=None,stalled=0,metrics=[],inflight=None)
    save(folder,s); return folder

def show(s):
    print(f"{s['name']} | {s['status']} | iteration {s['iteration']} | step {s['step']} | {s['steps']} steps | {s['tokens']:,} reported tokens | ${s['cost_usd']:.4f} estimated | unknown usage/cost: {s['unknown_usage']}/{s['unknown_cost']}",flush=True)
    if s.get('usage'): print('Usage: '+json.dumps(s['usage'])+f" | unknown category invocations: {s.get('unknown_categories',0)} | turns: {s.get('model_turns','unknown')} | tools: {s.get('tool_calls','unknown')}",flush=True)
    if s.get('metrics'): print('Progress: '+ ' → '.join(str(x['value']) for x in s['metrics'][-12:]),flush=True)
    if s.get('reason'): print('Reason: '+s['reason'],flush=True)

def run(folder,*,approve=False,retry_uncertain=False,executor=run_step,extensions=None):
    folder=Path(folder).resolve()
    with (folder/'lock').open('a') as lock:
        try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise ConfigError('run already active')
        s=read(folder); c=s['config']; limits=c['limits']; byid={x['id']:x for x in c['steps']}; ids=list(byid)
        if digest(c)!=s['config_digest']: raise ConfigError('resolved configuration changed')
        if s['status'] in ('completed','failed'): return s
        recover_usage(folder,s)
        pending=s.get('pending_result')
        if pending is None and s.get('reason')=='agent budget reached or telemetry missing; inspect completed result' and not s['inflight']:
            last=s['history'][-1] if s['history'] else {}
            if last.get('step')!=s['step'] or last.get('sequence')!=s['steps'] or last.get('iteration')!=s['iteration'] or s['step'] not in s['results'] or last.get('outcome')!=s['results'][s['step']]['outcome'] or last.get('outcome') in ('timeout','stopped','error','budget','denied'):
                raise ConfigError('cannot verify completed legacy result')
            pending={'step':s['step'],'sequence':s['steps']}
            s['pending_result']=pending
            save(folder,s)
        if extensions:
            if s['status'] not in ('suspended','stopped'): raise ConfigError('budget extension requires a suspended or stopped run')
            extend_limits(s,extensions)
            s['config_digest']=digest(c)
            save(folder,s)
            event(folder,'budget_extended',limits=extensions)
        if s.get('reason') in ('progress stalled','progress metric missing','progress metric not finite numeric'):
            return s
        if s['inflight']:
            if not retry_uncertain:
                s.update(status='suspended',reason='uncertain prior operation; inspect logs and external effects before --retry-uncertain'); save(folder,s); return s
            if s['inflight']['kind']=='agent':
                s['unknown_usage']+=1; s['unknown_cost']+=1; record_usage(s,{})
            s['elapsed']+=max(0,time.time()-s['inflight']['started'])
            s['inflight']=None
        if approve and s.get('reason')!='approval required': raise ConfigError('no pending approval')
        (folder/'stop').unlink(missing_ok=True)
        started=time.monotonic(); prior=s['elapsed']
        def elapsed(): return prior+time.monotonic()-started
        def stop(): return (folder/'stop').exists()
        def end(status,reason):
            s.update(status=status,reason=reason,elapsed=elapsed()); save(folder,s); event(folder,'run_status',status=status,reason=reason); show(s); return s
        while True:
            if stop(): return end('stopped','operator stop')
            if s['iteration']>limits['max_iterations']: return end('suspended','iteration limit')
            if not pending and s['steps']>=limits['max_steps']: return end('suspended','step limit')
            remaining=limits['max_duration_seconds']-elapsed()
            if remaining<=0: return end('suspended','duration limit')
            reason=budget_reason(s,limits)
            if reason: return end('suspended',reason)
            sid=s['step']; step=c['finish'] if sid=='finish' else byid[sid]; kind=step['type']
            if pending:
                if pending!={'step':sid,'sequence':s['steps']} or s['inflight'] or sid not in s['results']:
                    raise ConfigError('invalid pending result')
                r=s['results'][sid]; out=r['outcome']
                event(folder,'completed_result_reused',step=sid,sequence=s['steps'])
            else:
                if s['visits'].get(sid,0)>=step.get('max_visits',limits['max_steps']): return end('suspended',f'visit limit: {sid}')
                if kind=='approval' and not approve: return end('suspended','approval required')
                if kind=='agent' and s['agent_invocations']>=limits['max_agent_invocations']: return end('suspended','agent invocation limit')
                s['status']='running'; s['reason']=''; s['steps']+=1; s['visits'][sid]=s['visits'].get(sid,0)+1
                if kind=='agent': s['agent_invocations']+=1
                s['inflight']={'step':sid,'kind':kind,'started':time.time(),'sequence':s['steps']}; s['elapsed']=elapsed(); save(folder,s)
                print(f"[{s['iteration']}.{s['steps']}] {sid}",flush=True)
                event(folder,'step_started',step=sid,iteration=s['iteration'],sequence=s['steps'])
                step_started=time.monotonic()
                if kind=='approval': r={'outcome':'approved'}; approve=False
                else:
                    s['remaining_cost']=max(0,limits['max_estimated_cost_usd']-s['cost_usd']) if 'max_estimated_cost_usd' in limits else None
                    try: r=executor(step,c,s,folder/'artifacts'/f"{s['steps']:06d}-{sid}",min(remaining,limits['max_step_seconds'],step.get('timeout_seconds',limits['max_step_seconds'])),stop)
                    except (OSError,ValueError,KeyError) as e: r={'outcome':'error','detail':str(e)}
                if kind=='agent':
                    record_usage(s,r)
                    s['tokens']+=r.get('tokens',0); s['cost_usd']+=r.get('cost_usd',0)
                    s['unknown_usage']+=int('tokens' not in r); s['unknown_cost']+=int('cost_usd' not in r)
                duration=time.monotonic()-step_started
                s['results'][sid]=r; s['history'].append({'iteration':s['iteration'],'step':sid,'sequence':s['steps'],'outcome':r['outcome'],'tokens':r.get('tokens'),'cost_usd':r.get('cost_usd'),'usage':r.get('usage'),'model_turns':r.get('model_turns'),'tool_calls':r.get('tool_calls'),'duration':duration,'exit_code':r.get('exit_code')}); s['inflight']=None
                out=r['outcome']; s['elapsed']=elapsed()
                event(folder,'step_finished',step=sid,sequence=s['steps'],outcome=out,usage=r.get('usage'),cost_usd=r.get('cost_usd'))
                if out in ('timeout','stopped','error','budget','denied'):
                    diagnostic(folder,sid,s['steps'],r)
                    s['inflight']={'step':sid,'kind':'unknown','started':time.time(),'sequence':s['steps']}; return end('stopped' if out=='stopped' else 'suspended',f'{sid}: {out}; operation may have side effects')
                pending={'step':sid,'sequence':s['steps']}
                s['pending_result']=pending
                save(folder,s)
                if kind=='agent' and budget_reason(s,limits):
                    return end('suspended','agent budget reached or telemetry missing; inspect completed result')
            pending=None
            s.pop('pending_result',None)
            if sid=='finish':
                expected=step.get('expect','true' if kind=='condition' else 'success')
                s['success_streak']=s['success_streak']+1 if out==expected else 0
                finished=s['success_streak']>=step.get('consecutive_successes',1)
                target='next_iteration'
            else:
                target=step.get('on',{}).get(out)
                if target is None:
                    if out not in ('success','true','approved'):
                        s['inflight']={'step':sid,'kind':'unknown','started':time.time(),'sequence':s['steps']}
                        return end('suspended',f'unhandled outcome {out} at {sid}')
                    target=ids[ids.index(sid)+1] if ids.index(sid)+1<len(ids) else 'finish'
                # All paths to completion and iteration boundaries must evaluate finish.
                if target in ('complete','next_iteration'): target='finish'
            if target=='next_iteration':
                if 'progress' in c:
                    p=c['progress']
                    try: value=get_path(s['results'],p['field'])
                    except KeyError: return end('suspended','progress metric missing')
                    if type(value) not in (int,float) or not math.isfinite(value): return end('suspended','progress metric not finite numeric')
                    s['metrics'].append({'iteration':s['iteration'],'value':value}); best=s['best']; delta=p.get('min_delta',0)
                    improved=best is None or ((best-value if p['direction']=='minimize' else value-best)>0 and (best-value if p['direction']=='minimize' else value-best)>=delta)
                    if improved: s['best']=value; s['stalled']=0
                    else: s['stalled']+=1
                    if not finished and s['stalled']>=p['max_stalled_iterations']: return end('suspended','progress stalled')
                if finished: return end('completed','finish condition satisfied')
                s['iteration']+=1; s['visits']={}; s['results']={}; target=ids[0]
            if target in ('suspend','failed'):
                if target=='suspend': s['inflight']={'step':sid,'kind':'unknown','started':time.time(),'sequence':s['steps']}
                return end('failed' if target=='failed' else 'suspended',f'configured transition after {sid}: {out}')
            s['step']=target; save(folder,s)
