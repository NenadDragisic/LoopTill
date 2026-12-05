import argparse
import json
import os
import sys
from pathlib import Path
from .config import load, ConfigError
from .runner import new,run,read,show

def main(argv=None):
    p=argparse.ArgumentParser(prog='looptill'); p.add_argument('--project',default='.')
    sub=p.add_subparsers(dest='action',required=True)
    studio = sub.add_parser('studio', help='open the read-only run monitor')
    studio.add_argument('--port', type=int, default=8765, help='loopback port (0 chooses a free port)')
    for name in ('validate','run'):
        q=sub.add_parser(name); q.add_argument('workflow'); q.add_argument('--provider',choices=['claude','omp'],help='override workflow default; explicit agent providers win')
        if name=='run': q.add_argument('--trust-workflow',action='store_true',help='confirm local commands and prompts are trusted')
    for name in ('status','report','resume','stop'):
        q=sub.add_parser(name); q.add_argument('run_id',nargs='?')
        if name=='resume':
            q.add_argument('--extend-limit',action='append',default=[],metavar='KEY=VALUE',help='explicitly increase an existing resource limit')
            q.add_argument('--approve',action='store_true'); q.add_argument('--retry-uncertain',action='store_true'); q.add_argument('--trust-workflow',action='store_true')
    a=p.parse_args(argv); project=Path(a.project).resolve(); root=project/'.looptill'/'runs'
    try:
        if os.name!='posix': raise ConfigError('v0.1 requires POSIX (Linux/macOS/WSL)')
        if a.action == 'studio':
            from .studio import serve
            if not 0 <= a.port <= 65535: raise ConfigError('invalid Studio port')
            serve(project, a.port)
            return 0
        if a.action in ('validate','run'):
            c=load(a.workflow,provider=a.provider)
            if a.action=='validate': print(json.dumps({'valid':True,'name':c['name'],'steps':[x['id'] for x in c['steps']],'limits':c['limits']},indent=2)); return 0
            if not a.trust_workflow: raise ConfigError('inspect workflow and scripts, then pass --trust-workflow')
            folder=new(c,project,root); print(f'Run ID: {folder.name}',flush=True); s=run(folder)
        else:
            if a.run_id and (Path(a.run_id).name!=a.run_id or a.run_id in ('.','..')): raise ConfigError('invalid run ID')
            if a.run_id: folder=root/a.run_id
            else:
                candidates=sorted(x for x in root.iterdir() if (x/'state.json').is_file()) if root.exists() else []
                if not candidates: raise ConfigError('no runs found')
                folder=candidates[-1]
            if a.action=='stop':
                read(folder); (folder/'stop').touch(); print('Stop requested:',folder.name); return 0
            if a.action=='report':
                s=read(folder); print(json.dumps({k:v for k,v in s.items() if k not in ('config','results')},indent=2)); return 0
            if a.action=='status': show(read(folder)); return 0
            if not a.trust_workflow: raise ConfigError('resume requires --trust-workflow')
            extensions={}
            for item in a.extend_limit:
                key,sep,value=item.partition('=')
                if not sep or key in extensions: raise ConfigError('expected unique KEY=VALUE extensions')
                extensions[key]=float(value) if key=='max_estimated_cost_usd' else int(value)
            s=run(folder,approve=a.approve,retry_uncertain=a.retry_uncertain,extensions=extensions)
        return 0 if s['status']=='completed' else 2
    except (OSError,ValueError,TypeError,KeyError) as e:
        print(f'LoopTill: {e}',file=sys.stderr); return 1
    except KeyboardInterrupt:
        print('Interrupted. Inspect the last operation before resuming.',file=sys.stderr); return 130
