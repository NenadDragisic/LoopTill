const el = id => document.getElementById(id);
const board = el('board');
const camera = {x: 0, y: 0, scale: 1};
const svgNamespace = 'http://www.w3.org/2000/svg';
const formatNumber = value => value == null ? 'Unavailable' : Number(value).toLocaleString();
let runs = [];
let run;
let runId = new URLSearchParams(location.search).get('run');
let iteration;
let step;
let pinnedIteration;
let pinnedStep;
let pinnedSequence;
let sequence;
let eventOffset = 0;
let events = [];
let filter = 'all';
let tab = 'timeline';
let stream = 'stdout';
let logPage;
let logRequest = 0;
let generation = 0;
let drag;
let suppressClick = false;
let graphKey;
let fitted = true;
const pageUrl = new URL(location.href);
const suppliedKey = new URLSearchParams(pageUrl.hash.slice(1)).get('key');
if (suppliedKey) {
    sessionStorage.setItem('looptill-studio-key', suppliedKey);
    pageUrl.hash = '';
    history.replaceState(null, '', pageUrl);
}

async function get(path) {
    const key = sessionStorage.getItem('looptill-studio-key');
    const response = await fetch(path, {cache: 'no-store', headers: key ? {Authorization: 'Bearer ' + key} : {}});
    if (!response.ok) throw new Error((await response.json()).error);
    return response.json();
}

function runPath() {
    return '/api/runs/' + encodeURIComponent(runId);
}

function setOptions(id, entries, selected) {
    el(id).replaceChildren(...entries.map(([value, label]) => new Option(label, value)));
    el(id).value = selected ?? '';
    el(id).disabled = !entries.length;
}

function selectRun(id) {
    if (runId === id) return;
    runId = id;
    generation++;
    logRequest++;
    run = iteration = step = sequence = graphKey = undefined;
    pinnedIteration = pinnedStep = pinnedSequence = undefined;
    eventOffset = 0;
    events = [];
    logPage = undefined;
    const url = new URL(location.href);
    if (id) url.searchParams.set('run', id);
    else url.searchParams.delete('run');
    history.replaceState(null, '', url);
    render();
}

function renderRuns() {
    const query = el('search').value.trim().toLowerCase();
    el('runs').replaceChildren();
    for (const item of runs) {
        if (filter === 'attention' && item.status !== 'suspended') continue;
        if (![item.id, item.name, item.status].join(' ').toLowerCase().includes(query)) continue;
        const button = document.createElement('button');
        button.className = 'run';
        button.setAttribute('aria-pressed', item.id === runId);
        const dot = document.createElement('span');
        dot.className = 'dot ' + (item.status === 'suspended' ? 'warn' : item.status === 'completed' ? '' : 'stopped');
        dot.textContent = '●';
        dot.setAttribute('aria-hidden', 'true');
        const name = document.createElement('strong');
        name.textContent = item.name;
        const description = document.createElement('small');
        const status = item.status === 'completed' ? 'Succeeded' : item.status;
        description.textContent = status + ' · ' + item.id;
        button.append(dot, name, description);
        button.onclick = () => selectRun(item.id);
        el('runs').append(button);
    }
    if (!el('runs').children.length) el('runs').textContent = runs.length ? 'No matching runs' : 'No saved runs';
}

function applyCamera() {
    el('graph').style.transform = run?.graph ? `translate(${camera.x}px,${camera.y}px) scale(${camera.scale})` : '';
}

function fitBoard() {
    const graph = el('graph');
    if (!run?.graph || !board.clientWidth || !board.clientHeight) return;
    fitted = true;
    const padding = Math.min(40, board.clientWidth * .06);
    const height = Math.max(1, board.clientHeight - 65);
    camera.scale = Math.min(1.25, (board.clientWidth - 2 * padding) / graph.offsetWidth, height / graph.offsetHeight);
    camera.x = (board.clientWidth - graph.offsetWidth * camera.scale) / 2;
    camera.y = (height - graph.offsetHeight * camera.scale) / 2;
    applyCamera();
}

function zoomAt(factor, x, y) {
    if (!run?.graph) return;
    fitted = false;
    const scale = Math.max(.015, Math.min(4, camera.scale * factor));
    const ratio = scale / camera.scale;
    camera.x = x - (x - camera.x) * ratio;
    camera.y = y - (y - camera.y) * ratio;
    camera.scale = scale;
    applyCamera();
}

function svg(name, attributes = {}) {
    const element = document.createElementNS(svgNamespace, name);
    for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
    return element;
}

function renderGraph(records) {
    const graph = el('graph');
    const graphData = run?.graph;
    const key = graphData && JSON.stringify([runId, graphData.nodes, graphData.edges]);
    const changed = key !== graphKey;
    graphKey = key;
    const focused = graph.contains(document.activeElement) ? document.activeElement.dataset.step : undefined;
    graph.replaceChildren();
    graph.className = graphData ? 'graph' : 'fallback';
    el('legend').hidden = !graphData;
    el('step-list').hidden = !graphData;
    if (!graphData) {
        graph.removeAttribute('style');
        graph.textContent = run ? 'Workflow snapshot unavailable' : 'Select a saved run';
        return;
    }
    const {nodes, edges} = graphData;
    const destinations = [...new Set(edges.map(edge => edge.to))].filter(id => !nodes.some(node => node.id === id));
    const columns = [...nodes, ...destinations.map(id => ({id, type: 'terminal'}))];
    const positions = new Map(columns.map((node, index) => [node.id, 20 + index * 220]));
    const recorded = new Set();
    for (let index = 1; index < records.length; index++) {
        const before = records[index - 1];
        const after = records[index];
        if (after.sequence === before.sequence + 1) {
            recorded.add(JSON.stringify([before.step, before.outcome, after.step]));
        }
    }
    const last = records.at(-1);
    const next = run.history.find(item => item.iteration === iteration + 1 && item.sequence === last?.sequence + 1);
    if (last?.step === 'finish' && next) recorded.add(JSON.stringify(['finish', 'next iteration', next.step]));
    const width = 40 + (columns.length - 1) * 220 + 150;
    let lowerLane = 0;
    let upperLane = 0;
    const pendingEdges = edges.filter(edge => positions.has(edge.from) && positions.has(edge.to));
    const adjacentLanes = new Map();
    const paths = pendingEdges.map(edge => {
        const from = positions.get(edge.from);
        const to = positions.get(edge.to);
        if (to === from + 220) {
            const lane = adjacentLanes.get(from) ?? 0;
            adjacentLanes.set(from, lane + 1);
            return {edge, from, to, lane, kind: 'straight'};
        }
        return {edge, from, to, lane: to <= from ? lowerLane++ : upperLane++,
                kind: to <= from ? 'loop' : 'skip'};
    });
    const top = 27 + upperLane * 33;
    const height = top + 123 + lowerLane * 33;
    graph.style.width = width + 'px';
    graph.style.height = height + 'px';
    const layer = svg('svg', {class: 'edges', width, height, 'aria-hidden': 'true'});
    const defs = svg('defs');
    for (const [id, color] of [['arrow', 'var(--muted)'], ['arrow-recorded', 'var(--mint)']]) {
        const marker = svg('marker', {id, viewBox: '0 0 10 10', refX: 10, refY: 5,
            markerWidth: 8, markerHeight: 8, orient: 'auto-start-reverse'});
        marker.append(svg('polygon', {points: '0,0 10,5 0,10', fill: color}));
        defs.append(marker);
    }
    layer.append(defs);
    for (const {edge, from, to, lane, kind} of paths) {
        const seen = recorded.has(JSON.stringify([edge.from, edge.outcome, edge.to]));
        const group = svg('g', {class: [kind, seen ? 'recorded' : ''].join(' ')});
        let path, labelX, labelY;
        if (kind === 'straight') {
            const y = top + 38 + (lane ? Math.min(29, lane * 14) : 0);
            path = `M ${from + 150} ${y} H ${to}`;
            labelX = from + 185;
            labelY = y - 5;
        } else {
            const below = kind === 'loop';
            const fromX = from + (from === to ? 109 : 75);
            const toX = to + (from === to ? 40 : 75);
            const base = top + (below ? 76 : 0);
            const y = below ? base + 22 + lane * 33 : base - 22 - lane * 33;
            path = `M ${fromX} ${base} V ${y} H ${toX} V ${base}`;
            labelX = (fromX + toX) / 2;
            labelY = y + (below ? 17 : -5);
        }
        group.append(svg('path', {d: path, 'marker-end': seen ? 'url(#arrow-recorded)' : 'url(#arrow)'}));
        const label = svg('text', {x: labelX, y: labelY, 'text-anchor': 'middle'});
        label.textContent = edge.outcome === 'next iteration' && graphData.maxIterations
            ? 'next iteration · max ' + graphData.maxIterations : edge.outcome;
        group.append(label);
        layer.append(group);
    }
    graph.append(layer);
    const items = el('accessible-steps');
    items.replaceChildren();
    for (const node of columns) {
        const button = document.createElement('button');
        button.className = 'node';
        button.dataset.step = node.id;
        button.style.left = positions.get(node.id) + 'px';
        button.style.top = top + 'px';
        button.setAttribute('aria-pressed', node.id === step);
        const kind = document.createElement('small');
        kind.textContent = node.type;
        const name = document.createElement('strong');
        name.textContent = node.id;
        button.append(kind, name);
        button.onclick = () => selectStep(node.id);
        graph.append(button);
        const item = document.createElement('li');
        const link = document.createElement('button');
        link.textContent = node.id;
        link.onclick = button.onclick;
        item.append(link);
        for (const edge of edges.filter(edge => edge.from === node.id)) {
            const description = document.createElement('div');
            description.textContent = edge.outcome + ' → ' + edge.to;
            item.append(description);
        }
        items.append(item);
        if (focused === node.id) button.focus({preventScroll: true});
    }
    if (changed) fitBoard();
    else applyCamera();
}

function selectStep(id) {
    pinnedStep = id;
    pinnedSequence = undefined;
    logPage = undefined;
    render();
    if (tab === 'logs') updateLog();
}

function render() {
    el('title').textContent = run ? run.name + ' / ' + runId : 'Run Monitor';
    const iterations = [...new Set((run?.history ?? []).map(item => item.iteration).filter(value => value != null))];
    if (run?.iteration != null && !iterations.includes(run.iteration)) iterations.push(run.iteration);
    iteration = pinnedIteration ?? run?.iteration ?? iterations.at(-1);
    const records = (run?.history ?? []).filter(item => item.iteration === iteration);
    if (iteration === run?.iteration && run?.inflight && !records.some(item => item.sequence === run.inflight.sequence)) {
        records.push(run.inflight);
    }
    const iterationOptions = iterations.map(value => [value, value]);
    if (iterations.length) iterationOptions.unshift(['', 'Current (' + (run?.iteration ?? iterations.at(-1)) + ')']);
    setOptions('iteration-select', iterationOptions, pinnedIteration);
    el('iteration').textContent = iteration != null ? 'Iteration ' + iteration : '';
    const max = run?.graph?.maxIterations;
    el('subtitle').textContent = run?.graph ? 'Saved workflow' + (max ? ' · Max ' + max + ' iterations' : '') : '';
    el('status').hidden = !run;
    el('status').textContent = run ? [run.status, run.reason].filter(Boolean).join(' · ') : '';
    el('status').classList.toggle('attention', run?.status === 'suspended');
    step = pinnedStep ?? (iteration === run?.iteration ? run?.step : undefined)
        ?? records.at(-1)?.step ?? run?.graph?.nodes[0]?.id;
    const attempts = records.filter(item => item.step === step).reverse();
    const attempt = attempts.find(item => item.sequence === pinnedSequence) ?? attempts[0];
    sequence = attempt?.sequence;
    setOptions('attempt', attempts.map(item => [item.sequence, '#' + item.sequence]), sequence);
    const node = run?.graph?.nodes.find(item => item.id === step);
    el('step').textContent = step ?? 'No step selected';
    el('kind').textContent = node?.type ?? '';
    el('provider').textContent = node?.provider === 'omp' ? 'Oh My Pi' : node?.provider ?? '—';
    el('outcome').textContent = attempt?.outcome ?? 'Unavailable';
    el('duration').textContent = attempt?.duration == null ? 'Unavailable' : attempt.duration.toFixed(2) + ' s';
    el('exit').textContent = attempt?.exit_code ?? 'Unavailable';
    el('reported').textContent = attempt?.usage ? 'Reported' : 'Unavailable';
    const usage = attempt?.usage;
    for (const [id, value] of Object.entries({
        'input-usage': usage?.input, 'output-usage': usage?.output, 'cache-usage': usage?.cacheRead,
        'cache-write': usage?.cacheWrite, turns: attempt?.model_turns, calls: attempt?.tool_calls
    })) el(id).textContent = formatNumber(value);
    el('cost').textContent = attempt?.cost_usd == null ? 'Unavailable' : '$' + attempt.cost_usd.toFixed(4);
    el('view-logs').disabled = sequence == null;
    renderTimeline(records);
    const graphRevision = JSON.stringify([runId, run?.graph, iteration, step, records.map(item => [item.sequence, item.outcome])]);
    if (board.dataset.revision !== graphRevision) {
        renderGraph(records);
        board.dataset.revision = graphRevision;
    }
}

function renderTimeline(records) {
    const bySequence = new Map(run?.history.map(item => [item.sequence, item.iteration]) ?? []);
    const visible = events.filter(item => item.iteration != null
        ? item.iteration === iteration
        : item.sequence != null ? bySequence.get(item.sequence) === iteration : true);
    const entries = visible.length ? visible : records.map(item => ({
        step: item.step, outcome: item.outcome, type: 'saved_attempt'
    }));
    el('timeline').replaceChildren(...entries.slice(-120).reverse().map(item => {
        const row = document.createElement('div');
        row.className = 'event' + (item.status === 'suspended' ? ' warn' : '');
        const time = document.createElement('time');
        time.textContent = typeof item.time === 'number'
            ? new Date(item.time * 1000).toLocaleTimeString(undefined, {hourCycle: 'h23'}) : '—';
        const text = [String(item.type ?? 'event').replaceAll('_', ' '), item.step, item.outcome, item.status, item.reason]
            .filter(Boolean).join(' · ');
        row.append(time, text);
        return row;
    }));
    if (!entries.length) el('timeline').textContent = 'No recorded activity for this iteration';
}

async function updateLog(offset, poll = false) {
    const request = ++logRequest;
    if (sequence == null) {
        el('log').textContent = 'Select a recorded attempt';
        el('log-range').textContent = '';
        el('older-log').disabled = true;
        return;
    }
    try {
        const query = offset == null ? '' : '?offset=' + offset;
        const data = await get(runPath() + '/logs/' + sequence + '/' + stream + query);
        if (request !== logRequest) return;
        const pre = el('log');
        const follow = !poll || pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 8;
        const position = pre.scrollTop;
        logPage = data;
        el('older-log').disabled = data.start === 0;
        el('log-range').textContent = `Bytes ${data.start}–${data.offset} of ${data.size}`;
        if (pre.textContent !== data.text) {
            pre.textContent = data.text;
            pre.scrollTop = offset == null && follow ? pre.scrollHeight : position;
        }
    } catch {
        if (request !== logRequest) return;
        logPage = undefined;
        el('older-log').disabled = true;
        el('log-range').textContent = '';
        el('log').textContent = 'Log unavailable for this attempt';
    }
}

function showTab(name) {
    tab = name;
    for (const button of document.querySelectorAll('[data-tab]')) {
        const selected = button.dataset.tab === name;
        button.setAttribute('aria-pressed', selected);
        el(button.dataset.tab).hidden = !selected;
    }
    if (name === 'logs') updateLog();
    else logRequest++;
}

async function poll() {
    try {
        runs = await get('/api/runs');
        if (!runId && runs.length) selectRun(runs[0].id);
        renderRuns();
        if (runId) {
            const current = generation;
            const [detail, batch] = await Promise.all([
                get(runPath()), get(runPath() + '/events?offset=' + eventOffset)
            ]);
            if (current !== generation) return;
            run = detail;
            if (batch.offset < eventOffset) events = [];
            eventOffset = batch.offset;
            events = [...events, ...batch.items].slice(-3000);
            const previousSequence = sequence;
            render();
            const log = el('log');
            if (sequence !== previousSequence) logPage = undefined;
            if (tab === 'logs' && (!logPage || (logPage.offset === logPage.size &&
                log.scrollTop + log.clientHeight >= log.scrollHeight - 8))) await updateLog(undefined, true);
        }
        el('connection').textContent = '';
    } catch (error) {
        el('connection').textContent = (run ? 'Showing last read · ' : '') + error.message;
    } finally {
        setTimeout(poll, 1100);
    }
}

el('search').oninput = renderRuns;
el('view-logs').onclick = () => showTab('logs');
el('older-log').onclick = () => updateLog(Math.max(0, logPage.start - 65536));
el('latest-log').onclick = () => updateLog();
el('theme').onclick = event => {
    event.target.textContent = document.body.classList.toggle('light') ? 'Dark theme' : 'Light theme';
};
el('iteration-select').onchange = event => {
    pinnedIteration = event.target.value === '' ? undefined : Number(event.target.value);
    selectStep(undefined);
};
el('attempt').onchange = event => {
    pinnedSequence = Number(event.target.value);
    logPage = undefined;
    render();
    if (tab === 'logs') updateLog();
};
for (const button of document.querySelectorAll('[data-stream]')) button.onclick = () => {
    stream = button.dataset.stream;
    logPage = undefined;
    for (const item of document.querySelectorAll('[data-stream]')) item.setAttribute('aria-pressed', item === button);
    updateLog();
};
for (const button of document.querySelectorAll('[data-tab]')) button.onclick = () => showTab(button.dataset.tab);
for (const button of document.querySelectorAll('[data-filter]')) button.onclick = () => {
    filter = button.dataset.filter;
    for (const item of document.querySelectorAll('[data-filter]')) item.setAttribute('aria-pressed', item === button);
    renderRuns();
};
for (const button of document.querySelectorAll('[data-zoom]')) button.onclick = () => {
    if (button.dataset.zoom === 'fit') fitBoard();
    else zoomAt(button.dataset.zoom === 'in' ? 1.2 : 1 / 1.2, board.clientWidth / 2, board.clientHeight / 2);
};
board.addEventListener('wheel', event => {
    if (!run?.graph) return;
    event.preventDefault();
    const bounds = board.getBoundingClientRect();
    const delta = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? board.clientHeight : 1);
    zoomAt(Math.exp(-Math.max(-120, Math.min(120, delta)) * .0025),
        event.clientX - bounds.left, event.clientY - bounds.top);
}, {passive: false});
board.addEventListener('pointerdown', event => {
    if (!run?.graph || event.button !== 0 || !event.isPrimary) return;
    suppressClick = false;
    drag = {id: event.pointerId, startX: event.clientX, startY: event.clientY, x: camera.x, y: camera.y, moving: false};
});
window.addEventListener('pointermove', event => {
    if (!drag || event.pointerId !== drag.id) return;
    const dx = event.clientX - drag.startX;
    const dy = event.clientY - drag.startY;
    if (!drag.moving && Math.hypot(dx, dy) < 4) return;
    if (!drag.moving) {
        drag.moving = true;
        board.setPointerCapture(event.pointerId);
        board.classList.add('dragging');
    }
    fitted = false;
    camera.x = drag.x + dx;
    camera.y = drag.y + dy;
    applyCamera();
});
function stopDrag(event) {
    if (!drag || event.pointerId !== drag.id) return;
    suppressClick = drag.moving && event.type === 'pointerup';
    drag = undefined;
    board.classList.remove('dragging');
}
window.addEventListener('pointerup', stopDrag);
window.addEventListener('pointercancel', stopDrag);
board.addEventListener('lostpointercapture', stopDrag);
board.addEventListener('click', event => {
    if (!suppressClick || event.detail === 0) return;
    suppressClick = false;
    event.preventDefault();
    event.stopPropagation();
}, true);
for (const button of document.querySelectorAll('[data-view]')) button.onclick = () => {
    const monitor = button.dataset.view === 'monitor';
    el('monitor').hidden = !monitor;
    el('designer').hidden = monitor;
    for (const item of document.querySelectorAll('[data-view]')) item.setAttribute('aria-pressed', item === button);
    if (monitor && !el('graph').style.transform) fitBoard();
};
new ResizeObserver(() => { if (fitted) fitBoard(); }).observe(board);
render();
poll();
