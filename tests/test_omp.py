import json
import tempfile
import unittest
from pathlib import Path
from looptill.config import load, ConfigError
from looptill.executors import run_step

BASE=Path(__file__).resolve().parents[1]

class OmpTests(unittest.TestCase):
    def test_provider(self):
        c=load(BASE/'examples/omp.toml')
        self.assertEqual(c['agents']['probe']['provider'],'omp')
        self.assertEqual(c['agents']['probe']['executable'],'omp')
    def test_reject_claude_turn_limit(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'x.toml'; p.write_text((BASE/'examples/omp.toml').read_text().replace('tools = []','tools = []\nmax_turns = 5'))
            with self.assertRaises(ConfigError): load(p)
    def test_event_stream(self):
        import sys
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); fake=p/'omp'
            message={'role':'assistant','stopReason':'stop','content':[{'type':'text','text':json.dumps({'outcome':'success','summary':'ok','data':{}})}],'usage':{'input':10,'output':2,'cacheRead':3,'cacheWrite':0,'cost':{'total':.01}}}
            events=[{'type':'message_end','message':message},{'type':'agent_end'}]
            fake.write_text('#!'+sys.executable+'\nimport sys,json\nsys.stdin.read()\nassert "--no-tools" in sys.argv and "--model" in sys.argv\nfor event in '+repr(events)+': print(json.dumps(event))\n'); fake.chmod(0o700)
            c=load(BASE/'examples/omp.toml'); c['agents']['probe']['executable']=str(fake)
            r=run_step(c['steps'][0],c,{'project':d,'results':{}},p/'logs',5,lambda:False)
            self.assertEqual(r['outcome'],'success'); self.assertEqual(r['tokens'],15)
    def test_bad_final_json(self):
        from looptill.omp import parse_events
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'events'; p.write_text('\n'.join(json.dumps(e) for e in [{'type':'message_end','message':{'role':'assistant','stopReason':'stop','content':[{'type':'text','text':'not JSON'}]}},{'type':'agent_end'}]))
            with self.assertRaises(ValueError): parse_events(p,{'outcomes':['success'],'data_fields':{}},{'outcome':'success'})
