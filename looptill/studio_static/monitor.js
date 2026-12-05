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
    const padding = Math.min(18, board.clientWidth * .025);
    const height = Math.max(1, board.clientHeight - 52);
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

function edgeKey(edge) {
    return JSON.stringify([edge.from, edge.outcome, edge.to]);
}

function graphLayout(nodes, edges, terminalEdges) {
    const ids = new Set(nodes.map(node => node.id));
    const forward = new Map();
    for (const edge of edges) {
        if (!ids.has(edge.to) || edge.outcome === 'next iteration') continue;
        if (!forward.has(edge.from)) forward.set(edge.from, []);
        forward.get(edge.from).push(edge.to);
    }
    // Follow the first configured branch before placing the alternatives.
    const order = [];
    const placed = new Set();
    const visit = id => {
        while (id && !placed.has(id)) {
            placed.add(id);
            order.push(id);
            id = forward.get(id)?.find(to => !placed.has(to));
        }
    };
    visit(nodes[0].id);
    for (const id of order) {
        for (const target of forward.get(id) ?? []) visit(target);
    }
    for (const node of nodes) visit(node.id);
    const columns = Math.min(order.length, Math.max(3, Math.ceil(Math.sqrt(order.length + 1))));
    const rows = Math.ceil(order.length / columns);
    const cardWidth = Math.max(168, ...nodes.map(node => 24 + node.id.length * 9));
    const cardHeight = 55;
    const gap = Math.max(106, ...edges.map(edge => 28 + edge.outcome.length * 7.5));
    const left = 56;
    const positions = new Map(order.map((id, index) => {
        const row = Math.floor(index / columns);
        const column = row % 2 ? columns - 1 - index % columns : index % columns;
        return [id, {row, column, x: left + column * (cardWidth + gap), y: 0}];
    }));
    const terminalsBySource = new Map();
    for (const edge of terminalEdges) {
        if (!terminalsBySource.has(edge.from)) terminalsBySource.set(edge.from, []);
        terminalsBySource.get(edge.from).push(edge);
    }
    const cardsRight = left + columns * cardWidth + (columns - 1) * gap;
    const routes = [];
    const lanes = Array(rows).fill(0);
    let outside = 0;
    const declared = new Map(nodes.map((node, index) => [node.id, index]));
    for (const edge of edges) {
        const from = positions.get(edge.from);
        const to = positions.get(edge.to);
        if (!from || !to) continue;
        const loop = edge.outcome === 'next iteration' || declared.get(edge.to) <= declared.get(edge.from);
        const direct = !loop && from.row === to.row && Math.abs(from.column - to.column) === 1;
        const row = Math.min(from.row, to.row);
        const vertical = from.column === to.column && !loop;
        const outer = loop && edge.outcome !== 'next iteration';
        routes.push({edge, from, to, loop, direct, vertical, row,
            lane: direct || vertical ? 0 : outer ? outside++ : lanes[row]++, outer});
    }
    const rowY = [];
    let y = 70;
    for (let row = 0; row < rows; row++) {
        rowY.push(y);
        const chips = Math.max(0, ...order.filter(id => positions.get(id).row === row)
            .map(id => terminalsBySource.get(id)?.length ?? 0));
        const endpointSpace = positions.get('finish')?.row === row ? 59 : 0;
        y += cardHeight + Math.max(endpointSpace, 33 + chips * 25) + lanes[row] * 24;
    }
    for (const position of positions.values()) position.y = rowY[position.row];
    return {positions, routes, rowY, cardWidth, cardHeight, gap, left, cardsRight,
        footerY: y + 13, width: cardsRight + Math.max(55, outside * 18 + 82)};
}

function renderGraph(records) {
    const graph = el('graph');
    const data = run?.graph;
    const key = data && JSON.stringify([runId, data.nodes, data.edges]);
    const changed = key !== graphKey;
    graphKey = key;
    const focused = graph.contains(document.activeElement) ? document.activeElement.dataset.step : undefined;
    graph.replaceChildren();
    graph.className = data ? 'graph' : 'fallback';
    el('legend').hidden = !data;
    el('step-list').hidden = !data;
    if (!data) {
        graph.removeAttribute('style');
        graph.textContent = run ? 'Workflow snapshot unavailable' : 'Select a saved run';
        return;
    }
    const {nodes, edges} = data;
    const ids = new Set(nodes.map(node => node.id));
    const terminalEdges = edges.filter(edge => !ids.has(edge.to));
    const terminal = iteration === run.iteration ? run.terminalEdge : null;
    const current = iteration === run.iteration;
    const recorded = new Set();
    for (let index = 1; index < records.length; index++) {
        const before = records[index - 1];
        const after = records[index];
        if (Number.isInteger(before.sequence) && after.sequence === before.sequence + 1) {
            recorded.add(edgeKey({from: before.step, outcome: before.outcome, to: after.step}));
        }
    }
    const last = records.at(-1);
    const next = Number.isInteger(last?.sequence) && run.history.find(item =>
        item.iteration === iteration + 1 && item.sequence === last.sequence + 1);
    if (last?.step === 'finish' && next) {
        recorded.add(edgeKey({from: 'finish', outcome: 'next iteration', to: next.step}));
    }
    if (terminal) recorded.add(edgeKey(terminal));

    const layout = graphLayout(nodes, edges, terminalEdges);
    const {positions, routes, rowY, cardWidth, cardHeight, gap, cardsRight, footerY, width} = layout;
    const height = terminalEdges.length ? footerY + 50 + Math.ceil(terminalEdges.length / 3) * 31 : footerY;
    graph.style.width = width + 'px';
    graph.style.height = height + 'px';
    const layer = svg('svg', {class: 'edges', width, height, 'aria-hidden': 'true'});
    const defs = svg('defs');
    for (const [name, color] of [['configured', 'var(--edge)'], ['recorded', 'var(--mint)'], ['stop', 'var(--amber)']]) {
        const marker = svg('marker', {id: 'arrow-' + name, viewBox: '0 0 10 10', refX: 10, refY: 5,
            markerUnits: 'userSpaceOnUse', markerWidth: 8, markerHeight: 8, orient: 'auto'});
        marker.append(svg('polygon', {points: '0,0 10,5 0,10', fill: color}));
        defs.append(marker);
    }
    const lines = svg('g');
    const labels = svg('g');
    layer.append(defs, lines, labels);
    graph.append(layer);

    function draw(path, {seen = false, stop = false, loop = false, label, x, y, rotation, anchor = 'middle'} = {}) {
        const style = stop ? 'stop' : seen ? 'recorded' : 'configured';
        const group = svg('g', {class: style + (loop ? ' loop' : '')});
        group.append(svg('path', {class: 'edge-gap', d: path}), svg('path', {
            class: 'edge-line', d: path, 'marker-end': 'url(#arrow-' + style + ')'
        }));
        if (label) {
            const text = svg('text', {x, y, 'text-anchor': anchor});
            if (rotation) text.setAttribute('transform', `rotate(${rotation} ${x} ${y})`);
            text.textContent = label;
            labels.append(text);
        }
        lines.append(group);
    }

    // Side ports are allocated independently for each edge at both ends.
    const ports = new Map();
    function port(id, side) {
        const key = id + ':' + side;
        if (!ports.has(key)) ports.set(key, []);
        const lane = {value: 0};
        ports.get(key).push(lane);
        return lane;
    }
    for (const route of routes) {
        const {from, to, vertical, outer, edge} = route;
        const rightward = to.column > from.column;
        route.outSide = outer || vertical || edge.outcome === 'next iteration'
            ? (edge.outcome === 'next iteration' || vertical && from.column === 0 ? -1 : 1)
            : rightward ? 1 : -1;
        route.inSide = outer || vertical || edge.outcome === 'next iteration' ? route.outSide : -route.outSide;
        route.out = port(edge.from, route.outSide);
        route.in = port(edge.to, route.inSide);
    }
    for (const lanes of ports.values()) {
        lanes.forEach((lane, index) => { lane.value = cardHeight * (index + 1) / (lanes.length + 1); });
    }
    routes.sort((a, b) => Number(recorded.has(edgeKey(a.edge))) - Number(recorded.has(edgeKey(b.edge))));
    for (const route of routes) {
        const {edge, from, to, loop, direct, vertical, outer, row, lane, outSide, inSide} = route;
        const sx = from.x + (outSide > 0 ? cardWidth : 0);
        const tx = to.x + (inSide > 0 ? cardWidth : 0);
        const sy = from.y + route.out.value;
        const ty = to.y + route.in.value;
        let path, x, y, rotation, anchor = 'middle';
        let label = edge.outcome;
        if (direct) {
            path = `M${sx} ${sy} C${sx + outSide * gap / 3} ${sy} ${tx + inSide * gap / 3} ${ty} ${tx} ${ty}`;
            x = (sx + tx) / 2;
            y = (sy + ty) / 2 - 8;
        } else {
            const tracks = Math.max(2, Math.floor((gap - 24) / 12));
            const offset = 12 + lane % tracks * 12;
            const startX = sx + outSide * offset;
            const endX = tx + inSide * (offset + 5);
            if (edge.outcome === 'next iteration') {
                const shortReturn = from.row === to.row;
                const startTrack = from.column === 0 && !shortReturn ? sy : footerY - 10;
                path = `M${sx} ${sy} H${startX} V${startTrack} H22 V${ty} H${tx}`;
                x = shortReturn ? 30 : 15;
                y = shortReturn ? startTrack + 18 : (startTrack + ty) / 2;
                anchor = shortReturn ? 'start' : 'middle';
                rotation = shortReturn ? 0 : -90;
            } else if (vertical) {
                const turnX = sx + outSide * (16 + route.out.value / 3);
                path = `M${sx} ${sy} H${turnX} V${ty} H${tx}`;
                x = turnX + 7;
                y = to.row - from.row > 1 ? sy + 35
                    : from.y < to.y ? Math.min(ty - 12, to.y - 14) : (sy + ty) / 2;
                anchor = 'start';
            } else if (outer) {
                const outsideX = cardsRight + 52 + lane * 18;
                const leaveY = from.x + cardWidth === cardsRight ? sy : rowY[from.row] + cardHeight + 18;
                const arriveY = to.x + cardWidth === cardsRight ? ty : rowY[to.row] - 16;
                path = `M${sx} ${sy} H${startX} V${leaveY} H${outsideX} V${arriveY} H${endX} V${ty} H${tx}`;
                x = cardsRight;
                y = leaveY - 7;
                anchor = 'end';
            } else {
                const trackY = rowY[row + 1] == null ? footerY - 27 - lane * 24
                    : rowY[row + 1] - 16 - lane * 24;
                path = `M${sx} ${sy} H${startX} V${trackY} H${endX} V${ty} H${tx}`;
                x = (startX + endX) / 2;
                y = trackY - 7;
                if (Math.abs(startX - endX) < 70) {
                    x = startX + 7;
                    y = to.row - from.row > 1 ? sy + 33 : trackY + 12;
                    anchor = 'start';
                }
            }
            if (loop) {
                label += ' → ' + edge.to;
                if (edge.outcome === 'next iteration' && data.maxIterations) label += ' · max ' + data.maxIterations;
            }
        }
        draw(path, {seen: recorded.has(edgeKey(edge)), loop, label, x, y, anchor, rotation});
    }

    function place(element, x, y) {
        element.style.left = x + 'px';
        element.style.top = y + 'px';
        graph.append(element);
    }
    function marker(text, x, y, seen) {
        const badge = document.createElement('span');
        badge.className = 'graph-endpoint' + (seen ? ' reached' : '');
        badge.textContent = text;
        place(badge, x, y);
    }
    const entry = positions.get(nodes[0].id);
    const startX = entry.x + cardWidth / 2;
    marker('▶  Start', startX, 14, records.some(item => item.step === nodes[0].id));
    draw(`M${startX} 42 V${entry.y}`, {seen: records.some(item => item.step === nodes[0].id)});
    const finish = positions.get('finish');
    const completed = terminal?.from === 'finish' && terminal?.to === 'end';
    if (finish) {
        const endX = finish.x + cardWidth / 2;
        const endY = finish.y + cardHeight + 28;
        marker('◎  End', endX, endY, completed);
        draw(`M${endX} ${finish.y + cardHeight} V${endY}`, {seen: completed});
    }
    const items = el('accessible-steps');
    items.replaceChildren();
    for (const node of nodes) {
        const button = document.createElement('button');
        button.className = 'node diagram-node';
        button.dataset.step = node.id;
        button.title = node.id;
        button.style.width = cardWidth + 'px';
        button.style.height = cardHeight + 'px';
        button.setAttribute('aria-pressed', node.id === step);
        const visited = records.some(item => item.step === node.id);
        const running = current && run.inflight?.step === node.id;
        const stopped = terminal?.from === node.id && !completed;
        const waiting = current && run.status === 'suspended' && !terminal && run.step === node.id;
        button.classList.toggle('visited', visited);
        button.classList.toggle('running', running);
        button.classList.toggle('attention-node', stopped || waiting);
        const face = document.createElement('span');
        face.className = 'node-face';
        const kind = document.createElement('small');
        const state = running ? 'Running' : stopped ? terminal.outcome : waiting ? 'Paused' : '';
        kind.textContent = [node.type, state].filter(Boolean).join(' · ');
        const name = document.createElement('strong');
        name.textContent = node.id;
        face.append(kind, name);
        button.append(face);
        button.onclick = () => selectStep(node.id);
        const position = positions.get(node.id);
        place(button, position.x, position.y);
        const item = document.createElement('li');
        const link = document.createElement('button');
        link.textContent = node.id;
        link.onclick = button.onclick;
        item.append(link);
        for (const edge of edges.filter(edge => edge.from === node.id)) {
            const description = document.createElement('div');
            const seen = recorded.has(edgeKey(edge));
            description.textContent = edge.outcome + ' → ' + edge.to + (seen ? ' (recorded)' : '');
            item.append(description);
        }
        items.append(item);
        if (focused === node.id) button.focus({preventScroll: true});
    }
    if (terminalEdges.length) {
        const panel = document.createElement('section');
        panel.className = 'graph-terminals';
        panel.style.width = cardsRight - layout.left + 'px';
        const title = document.createElement('strong');
        title.textContent = terminal && !completed
            ? (terminal.to === 'suspend' ? '■  Suspended' : '■  Failed') + ' · ' + terminal.from + ' returned ' + terminal.outcome
            : 'Terminal destinations';
        title.classList.toggle('terminal-stop', Boolean(terminal && !completed));
        const incoming = document.createElement('div');
        incoming.className = 'graph-incoming';
        panel.append(title, incoming);
        place(panel, layout.left, footerY);
        const perSource = new Map();
        for (const edge of terminalEdges) {
            const {x, y} = positions.get(edge.from);
            const index = perSource.get(edge.from) ?? 0;
            perSource.set(edge.from, index + 1);
            const seen = recorded.has(edgeKey(edge));
            const name = edge.to === 'suspend' ? 'Suspend' : edge.to === 'failed' ? 'Failed' : edge.to;
            const local = document.createElement('button');
            const remote = document.createElement('button');
            local.className = 'terminal-connector' + (seen ? ' terminal-stop' : '');
            remote.className = 'terminal-reference' + (seen ? ' terminal-stop' : '');
            local.textContent = edge.outcome + ' → ' + name;
            remote.textContent = edge.from + ' · ' + edge.outcome + ' → ' + name;
            local.title = remote.textContent;
            remote.title = remote.textContent;
            const addMatching = active => {
                local.classList.toggle('matching', active);
                remote.classList.toggle('matching', active);
            };
            for (const button of [local, remote]) {
                button.onpointerenter = button.onfocus = () => addMatching(true);
                button.onpointerleave = button.onblur = () => addMatching(local.matches(':hover, :focus') ||
                    remote.matches(':hover, :focus'));
            }
            local.onclick = () => remote.focus({preventScroll: true});
            remote.onclick = () => local.focus({preventScroll: true});
            local.style.width = cardWidth + 'px';
            const chipY = y + cardHeight + 13 + index * 25;
            const portX = x + cardWidth / 2 - index * 17;
            const laneX = x - 10 - index * 9;
            const d = index ? `M${portX} ${y + cardHeight} v6 H${laneX} V${chipY + 12} H${x}`
                : `M${portX} ${y + cardHeight} V${chipY}`;
            draw(d, {seen, stop: seen});
            place(local, x, chipY);
            incoming.append(remote);
        }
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
    const graphRevision = JSON.stringify([runId, run?.graph, run?.terminalEdge, run?.status, run?.step, iteration, step, records.map(item => [item.sequence, item.outcome])]);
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
