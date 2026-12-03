import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from looptill.config import load, ConfigError
from looptill.runner import new, run, read, save
from looptill.executors import run_step

BASE=Path(__file__).resolve().parents[1]

class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.p=Path(self.tmp.name); self.root=self.p/'runs'
    def config(self,text):
        f=self.p/'workflow.toml'; f.write_text(text); return load(f)
    def launch(self,c,**kw):
        folder=new(c,self.p,self.root)
        with contextlib.redirect_stdout(io.StringIO()): s=run(folder,**kw)
        return folder,s
    def test_countdown(self):
        _,s=self.launch(load(BASE/'examples/countdown.toml'))
        self.assertEqual(s['status'],'completed'); self.assertEqual(s['iteration'],3)
        self.assertEqual([x['value'] for x in s['metrics']],[2,1,0]); self.assertEqual(s['tokens'],0)
    def test_bad_config(self):
        with self.assertRaises(ConfigError): self.config('name="bad"\nunknown=42')
    def test_review_rejection_and_exact_finish(self):
        c=self.config('''name="repair"
[[steps]]
id="fix"
type="agent"
agent="fix"
[[steps]]
id="review"
type="agent"
agent="review"
max_visits=2
on={rejected="fix",approved="complete"}
[finish]
type="command"
command=["true"]
[agents.fix]
prompt="fix"
[agents.review]
prompt="review"
outcomes=["approved","rejected"]
''')
        events=iter(['success','rejected','success','approved','success'])
        def fake(*args): return {'outcome':next(events),'tokens':100,'cost_usd':.01}
        _,s=self.launch(c,executor=fake); self.assertEqual(s['status'],'completed'); self.assertEqual(s['steps'],5); self.assertEqual(s['tokens'],400)
    def test_review_limit(self):
        c=self.config('''name="bounded"
[[steps]]
id="review"
type="agent"
agent="review"
max_visits=2
on={rejected="review"}
[finish]
type="command"
command=["true"]
[agents.review]
prompt="review"
outcomes=["rejected"]
''')
        _,s=self.launch(c,executor=lambda *a:{'outcome':'rejected','tokens':1,'cost_usd':0})
        self.assertEqual(s['reason'],'visit limit: review'); self.assertEqual(s['agent_invocations'],2)
    def test_approval(self):
        c=self.config('''name="gate"
[[steps]]
id="gate"
type="approval"
[finish]
type="command"
command=["true"]
''')
        folder,s=self.launch(c); self.assertEqual(s['reason'],'approval required')
        with contextlib.redirect_stdout(io.StringIO()): s=run(folder,approve=True)
        self.assertEqual(s['status'],'completed')
    def test_crash_uncertain(self):
        c=load(BASE/'examples/countdown.toml'); folder=new(c,self.p,self.root); s=read(folder)
        s['inflight']={'step':'improve','kind':'command','started':0,'sequence':1}; save(folder,s)
        s=run(folder); self.assertIn('uncertain',s['reason']); self.assertFalse((self.p/'remaining.txt').exists())
    def test_config_tamper(self):
        folder=new(load(BASE/'examples/countdown.toml'),self.p,self.root); s=read(folder); s['config']['name']='tampered'; save(folder,s)
        with self.assertRaises(ConfigError): run(folder)
    def test_timeout(self):
        c=self.config(f'''name="timeout"
[[steps]]
id="wait"
type="command"
command=["{sys.executable}","-c","import time; time.sleep(30)"]
timeout_seconds=1
[finish]
type="command"
command=["true"]
''')
        folder,s=self.launch(c); self.assertEqual(s['status'],'suspended'); self.assertIn('timeout',s['reason']); self.assertIsNotNone(s['inflight'])
        s=run(folder); self.assertIn('uncertain',s['reason'])
    def test_budget(self):
        c=load(BASE/'examples/review.toml'); c['limits']['max_total_tokens']=10
        _,s=self.launch(c,executor=lambda *a:{'outcome':'success','tokens':11,'cost_usd':0.1}); self.assertEqual(s['agent_invocations'],1); self.assertEqual(s['status'],'suspended')
    def test_unknown_usage(self):
        c=load(BASE/'examples/review.toml'); _,s=self.launch(c,executor=lambda *a:{'outcome':'success'})
        self.assertEqual(s['unknown_cost'],1); self.assertEqual(s['agent_invocations'],1)
    def test_stall(self):
        c=load(BASE/'examples/countdown.toml'); _,s=self.launch(c,executor=lambda step,*a: {'outcome':'success','data':{'remaining':4}} if step['type']=='command' else {'outcome':'false'})
        self.assertEqual(s['reason'],'progress stalled'); self.assertEqual(s['iteration'],3)
    def test_agent_adapter(self):
        fake=self.p/'claude'; fake.write_text('#!'+sys.executable+'\nimport json,sys\nsys.stdin.read()\nprint(json.dumps({"subtype":"success","is_error":False,"structured_output":{"outcome":"success","summary":"ok","data":{}},"usage":{"input_tokens":5,"output_tokens":3,"cache_read_input_tokens":2},"total_cost_usd":0.01}))\n'); fake.chmod(0o700)
        c=load(BASE/'examples/review.toml'); s={'project':str(self.p),'results':{}}
        with patch.dict(os.environ,{'PATH':str(self.p)+os.pathsep+os.environ['PATH']}): r=run_step(c['steps'][0],c,s,self.p/'logs',3,lambda:False)
        self.assertEqual(r['outcome'],'success'); self.assertEqual(r['tokens'],10)
    def test_finish_not_bypassed(self):
        c=self.config('''name="finish required"
[limits]
max_iterations=1
[[steps]]
id="step"
type="command"
command=["true"]
on={success="complete"}
[finish]
type="command"
command=["false"]
''')
        _,s=self.launch(c); self.assertEqual(s['reason'],'iteration limit')

if __name__=='__main__': unittest.main()
