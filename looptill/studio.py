"""Read-only local Studio service."""
import fcntl
import hmac
import json
import os
import re
import secrets
import stat
from contextlib import ExitStack, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

CHUNK = 64 * 1024
ASSETS = Path(__file__).with_name('studio_static')
SAFE_NAME = re.compile(r'[a-zA-Z0-9_][a-zA-Z0-9_.-]*\Z')
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
EVENT_FIELDS = ('version', 'time', 'type', 'step', 'sequence', 'iteration',
                'outcome', 'status', 'reason')


class RunStore:
    def __init__(self, root, project=None):
        self.root = Path(root)
        self.anchor = Path(project) if project is not None else self.root
        self.root_parts = self.root.relative_to(self.anchor).parts

    @contextmanager
    def _directory(self, *parts):
        with ExitStack() as stack:
            parent = os.open(self.anchor, DIRECTORY_FLAGS)
            stack.callback(os.close, parent)
            for part in (*self.root_parts, *parts):
                parent = os.open(part, DIRECTORY_FLAGS, dir_fd=parent)
                stack.callback(os.close, parent)
            yield parent

    @contextmanager
    def _file(self, *parts):
        if any(not SAFE_NAME.fullmatch(part) for part in parts):
            raise ValueError('Invalid path component')
        with self._directory(*parts[:-1]) as parent:
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            with os.fdopen(fd, 'rb') as stream:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise ValueError('Expected a regular file')
                yield stream

    def _state(self, run):
        with self._file(run, 'state.json') as stream:
            state = json.load(stream)
        if not isinstance(state, dict):
            raise ValueError('Invalid checkpoint')
        return state

    def _summary(self, run, state):
        status = state.get('status', 'unknown')
        reason = state.get('reason')
        if status == 'running' and not self._is_running(run):
            status = 'unknown'
            reason = 'Last checkpoint says running, but the runner lock is no longer held'
        return {'id': run, 'name': state.get('name', run),
                'status': status, 'reason': reason,
                'iteration': state.get('iteration'), 'step': state.get('step'),
                'elapsed': state.get('elapsed')}

    def _is_running(self, run):
        try:
            with self._file(run, 'lock') as stream:
                fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        except (OSError, ValueError):
            pass
        return False

    def runs(self):
        try:
            with self._directory() as directory, os.scandir(directory) as entries:
                ids = sorted((entry.name for entry in entries
                              if entry.is_dir(follow_symlinks=False)), reverse=True)
        except FileNotFoundError:
            return []
        result = []
        for run in ids:
            try:
                result.append(self._summary(run, self._state(run)))
            except (OSError, ValueError):
                result.append(self._summary(run, {'status': 'unreadable'}))
        return result

    def detail(self, run):
        state = self._state(run)
        keys = ('step', 'sequence', 'iteration', 'outcome', 'usage', 'cost_usd',
                'model_turns', 'tool_calls', 'duration', 'exit_code')
        history = [{key: item.get(key) for key in keys} for item in state.get('history', [])
                   if isinstance(item, dict)]
        summary = self._summary(run, state)
        inflight = state.get('inflight')
        active = ({'step': inflight.get('step'), 'sequence': inflight.get('sequence'),
                   'outcome': 'In progress'}
                  if isinstance(inflight, dict) and summary['status'] == 'running' else None)
        graph = workflow_graph(state.get('config'))
        return {**summary, 'history': history, 'inflight': active, 'graph': graph,
                'terminalEdge': recorded_terminal(state, history, graph)}

    def events(self, run, offset):
        try:
            with self._file(run, 'events.jsonl') as stream:
                size = os.fstat(stream.fileno()).st_size
                if offset > size:
                    offset = 0
                items = []
                remaining = CHUNK
                if offset:
                    stream.seek(offset - 1)
                    if stream.read(1) != b'\n':
                        skipped = stream.readline(remaining)
                        remaining -= len(skipped)
                while remaining:
                    start = stream.tell()
                    line = stream.readline(remaining)
                    if not line.endswith(b'\n'):
                        if len(line) < CHUNK:
                            stream.seek(start)
                        break
                    remaining -= len(line)
                    try:
                        item = json.loads(line)
                        if isinstance(item, dict):
                            items.append({key: item[key] for key in EVENT_FIELDS if key in item})
                    except ValueError:
                        continue
                return {'items': items, 'offset': stream.tell()}
        except FileNotFoundError:
            return {'items': [], 'offset': 0}

    def log(self, run, sequence, name, offset):
        if name not in ('stdout', 'stderr'):
            raise ValueError('Invalid log stream')
        state = self._state(run)
        records = [*state.get('history', []), state.get('inflight')]
        attempt = next((item for item in records if isinstance(item, dict)
                        and str(item.get('sequence')) == sequence), None)
        if not attempt:
            raise FileNotFoundError('Unknown attempt')
        artifact = f"{int(sequence):06d}-{attempt['step']}"
        with self._file(run, 'artifacts', artifact, name + '.log') as stream:
            size = os.fstat(stream.fileno()).st_size
            start = max(0, size - CHUNK) if offset is None else min(size, offset)
            stream.seek(start)
            chunk = stream.read(CHUNK)
            return {'text': chunk.decode('utf-8', 'replace'), 'start': start,
                    'offset': stream.tell(), 'size': size}


def recorded_terminal(state, history, graph):
    if not history or not graph or state.get('pending_result'):
        return None
    last = history[-1]
    step, outcome = last['step'], last['outcome']
    if (not isinstance(step, str) or not isinstance(outcome, str)
            or type(last['sequence']) is not int or type(last['iteration']) is not int
            or last['iteration'] != state.get('iteration') or step != state.get('step')):
        return None
    status, reason = state.get('status'), state.get('reason')
    if status == 'completed' and step == 'finish' and reason == 'finish condition satisfied':
        return {'from': step, 'outcome': outcome, 'to': 'end'}
    if reason == f'configured transition after {step}: {outcome}':
        target = {'suspended': 'suspend', 'failed': 'failed'}.get(status)
        edge = {'from': step, 'outcome': outcome, 'to': target}
        if target and edge in graph['edges']:
            return edge
    return None


def workflow_graph(config):
    if not isinstance(config, dict) or not config.get('steps') or not config.get('finish'):
        return None
    try:
        steps = config['steps']
        nodes = []
        edges = []
        for index, step in enumerate(steps):
            agent = config.get('agents', {}).get(step.get('agent'), {})
            nodes.append({'id': step['id'], 'type': step['type'], 'provider': agent.get('provider')})
            transitions = dict(step.get('on', {}))
            outcomes = {'command': ['success'], 'condition': ['true'], 'approval': ['approved']}
            default_outcomes = outcomes.get(step['type'], agent.get('outcomes', ['success']))
            for outcome in default_outcomes:
                if outcome in ('success', 'true', 'approved'):
                    transitions.setdefault(outcome, steps[index+1]['id'] if index+1 < len(steps) else 'finish')
            for outcome, target in transitions.items():
                edges.append({'from': step['id'], 'outcome': outcome,
                              'to': 'finish' if target in ('complete', 'next_iteration') else target})
        finish = config['finish']
        agent = config.get('agents', {}).get(finish.get('agent'), {})
        nodes.append({'id': 'finish', 'type': 'finish', 'provider': agent.get('provider')})
        max_iterations = config.get('limits', {}).get('max_iterations')
        if max_iterations is None or max_iterations > 1:
            edges.append({'from': 'finish', 'to': steps[0]['id'], 'outcome': 'next iteration'})
        return {'nodes': nodes, 'edges': edges, 'maxIterations': max_iterations}
    except (AttributeError, KeyError, TypeError):
        return None


def handler_for(store, session_key):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def _send(self, status, data, content_type='application/json'):
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Security-Policy',
                             "default-src 'none'; script-src 'self'; style-src 'self'; "
                             "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(data)

        def _json(self, status, value):
            self._send(status, json.dumps(value).encode())

        def do_GET(self):
            port = self.server.server_port
            host = self.headers.get('Host')
            allowed = {f'127.0.0.1:{port}', f'localhost:{port}'}
            if (host not in allowed or self.headers.get('Origin') not in (None, f'http://{host}')
                    or self.headers.get('Sec-Fetch-Site') == 'cross-site'):
                self._json(403, {'error': 'Studio accepts same-origin loopback requests only'})
                return
            try:
                url = urlsplit(self.path)
                asset = {'/': ('index.html', 'text/html'), '/monitor.css': ('monitor.css', 'text/css'),
                         '/monitor.js': ('monitor.js', 'text/javascript')}.get(url.path)
                if asset:
                    self._send(200, (ASSETS / asset[0]).read_bytes(), asset[1] + '; charset=utf-8')
                    return
                authorization = self.headers.get('Authorization', '')
                if not hmac.compare_digest(authorization.encode(), f'Bearer {session_key}'.encode()):
                    self._json(403, {'error': 'Open the session URL printed by LoopTill Studio'})
                    return
                parts = url.path.split('/')
                if parts == ['', 'api', 'runs']:
                    result = store.runs()
                elif parts[:3] == ['', 'api', 'runs'] and len(parts) == 4:
                    result = store.detail(parts[3])
                elif parts[:3] == ['', 'api', 'runs'] and len(parts) in (5, 7):
                    query = parse_qs(url.query)
                    offset = int(query['offset'][0]) if 'offset' in query else None
                    if offset is not None and not 0 <= offset < 2**63:
                        raise ValueError('Invalid offset')
                    if len(parts) == 5 and parts[4] == 'events':
                        result = store.events(parts[3], offset or 0)
                    elif len(parts) == 7 and parts[4] == 'logs':
                        result = store.log(parts[3], parts[5], parts[6], offset)
                    else:
                        raise FileNotFoundError
                else:
                    raise FileNotFoundError
                self._json(200, result)
            except FileNotFoundError:
                self._json(404, {'error': 'Run data unavailable'})
            except (OSError, ValueError, TypeError, KeyError):
                self._json(400, {'error': 'Unreadable run data or invalid request'})

    return Handler


def serve(project, port):
    key = secrets.token_urlsafe(32)
    store = RunStore(project / '.looptill' / 'runs', project=project)
    with ThreadingHTTPServer(('127.0.0.1', port), handler_for(store, key)) as server:
        print(f'LoopTill Studio: http://127.0.0.1:{server.server_port}/#key={key}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
