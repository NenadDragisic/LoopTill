import tempfile
import unittest
from pathlib import Path
import json
from looptill.config import load, ConfigError
from looptill.runner import new, run, read, save
from looptill.telemetry import budget_reason

class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p=Path(self.tmp.name)
        f=self.p/'workflow.toml'
        f.write_text('''name="recovery"
[limits]
max_total_tokens=500000
[[steps]]
id="pilot"
type="agent"
agent="pilot"
on={defect="fix"}
[[steps]]
id="fix"
type="command"
command=["true"]
[agents.pilot]
provider="omp"
prompt="pilot"
outcomes=["defect"]
[finish]
type="command"
command=["true"]
''')
        self.folder=new(load(f),self.p,self.p/'runs')
        self.calls=[]
    def execute(self,step,*args):
        self.calls.append(step.get('id','finish'))
        if step.get('id')=='pilot':
            return dict(outcome='defect',tokens=1125177,cost_usd=.3610292,
                        usage=dict(input=74501,output=10804,cacheRead=1039872,cacheWrite=0),
                        model_turns=20,tool_calls=10)
        return {'outcome':'success'}
    def test_completed_result_reused(self):
        s=run(self.folder,executor=self.execute)
        self.assertEqual(s['status'],'suspended')
        self.assertEqual(s['pending_result']['step'],'pilot')
        s=run(self.folder,executor=self.execute)
        self.assertEqual(self.calls,['pilot'])
        s=run(self.folder,executor=self.execute,extensions={'max_total_tokens':3000000})
        self.assertEqual(s['status'],'completed')
        self.assertEqual(self.calls,['pilot','fix','finish'])
        self.assertEqual(s['tokens'],1125177)
        self.assertEqual(s['agent_invocations'],1)
    def test_legacy_recovery(self):
        s=run(self.folder,executor=self.execute)
        for k in ('pending_result','usage','model_turns','tool_calls'):
            s.pop(k,None)
        save(self.folder,s)
        p=self.folder/'artifacts'/'000001-pilot'; p.mkdir(parents=True)
        msg={'role':'assistant','usage':{'input':74501,'output':10804,'cacheRead':1039872,'cacheWrite':0,'cost':{'total':.3610292}}}
        (p/'stdout.log').write_text(json.dumps({'type':'message_end','message':msg})+'\n'+json.dumps({'type':'agent_end'})+'\n')
        s=run(self.folder,executor=self.execute,extensions={'max_total_tokens':3000000})
        self.assertEqual(self.calls,['pilot','fix','finish'])
        self.assertEqual(s['usage']['cacheRead'],1039872)
        self.assertEqual(s['status'],'completed')
    def test_reject_lower_limit(self):
        with self.assertRaises(ConfigError):
            run(self.folder,executor=self.execute,extensions={'max_total_tokens':1})
        self.assertEqual(self.calls,[])
    def test_category_budget(self):
        s={'tokens':1125177,'usage':{'input':74501,'output':10804,'cacheRead':1039872,'cacheWrite':0}}
        self.assertIsNone(budget_reason(s,{'max_uncached_input_tokens':500000}))
        self.assertIsNotNone(budget_reason(s,{'max_total_tokens':500000}))
        s['unknown_categories']=1
        self.assertIsNotNone(budget_reason(s,{'max_output_tokens':500000}))
