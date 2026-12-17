'use strict';

const http = require('http');
const { URL } = require('url');
const store = require('./lib/store');
const svc = require('./lib/service');

const PORT = parseInt(process.env.PORT || '8080', 10);
const MAX_BODY = 20 * 1024 * 1024;

const ID_RE_SRC = '^[A-Za-z0-9_.:-]{1,64}$';

// route table: method, regex, auth required, roles allowed (null = special), idempotent
const ROUTES = [
  { method: 'GET', re: /^\/health$/, auth: false, name: 'health' },
  { method: 'GET', re: /^\/dashboard$/, auth: false, name: 'dashboard' },
  { method: 'POST', re: /^\/yanks$/, auth: true, roles: ['feed'], name: 'yanks', idem: true },
  { method: 'POST', re: /^\/freezes$/, auth: true, roles: ['ops', 'team'], name: 'freezes', idem: true },
  { method: 'POST', re: /^\/_test\/reset$/, auth: false, name: 'reset' },
  { method: 'GET', re: /^\/_test\/export$/, auth: false, name: 'export' },
  { method: 'POST', re: /^\/_test\/import$/, auth: false, name: 'import' },
  { method: 'POST', re: /^\/tokens$/, auth: true, roles: ['ops'], name: 'tokens', idem: true },
  { method: 'POST', re: /^\/releases$/, auth: true, roles: ['feed'], name: 'releases', idem: true },
  { method: 'POST', re: /^\/advisories$/, auth: true, roles: ['feed'], name: 'advisories', idem: true },
  { method: 'POST', re: new RegExp('^/advisories/(' + ID_RE_SRC.slice(1, -1) + ')/amendments$'), auth: true, roles: ['feed'], name: 'amendments', idem: true },
  { method: 'POST', re: new RegExp('^/advisories/(' + ID_RE_SRC.slice(1, -1) + ')/withdrawal$'), auth: true, roles: ['feed'], name: 'withdrawal', idem: true },
  { method: 'POST', re: new RegExp('^/advisories/(' + ID_RE_SRC.slice(1, -1) + ')/exploited$'), auth: true, roles: ['feed'], name: 'exploited', idem: true },
  { method: 'POST', re: /^\/acceptances$/, auth: true, roles: ['ops', 'team'], name: 'acceptances', idem: true },
  { method: 'GET', re: new RegExp('^/advisories/(' + ID_RE_SRC.slice(1, -1) + ')$'), auth: true, roles: ['ops'], name: 'get-advisory' },
  { method: 'POST', re: new RegExp('^/deployments/(' + ID_RE_SRC.slice(1, -1) + ')/scans$'), auth: true, roles: ['scanner'], name: 'scans', idem: true },
  { method: 'POST', re: new RegExp('^/deployments/(' + ID_RE_SRC.slice(1, -1) + ')/changes$'), auth: true, roles: ['ops'], name: 'changes', idem: true },
  { method: 'GET', re: new RegExp('^/deployments/(' + ID_RE_SRC.slice(1, -1) + ')$'), auth: true, roles: ['ops', 'team'], name: 'get-deployment' },
  { method: 'POST', re: /^\/plans$/, auth: true, roles: ['ops'], name: 'plans', idem: true },
  { method: 'GET', re: /^\/exposures$/, auth: true, roles: ['ops', 'team'], name: 'exposures' },
  { method: 'GET', re: /^\/summary$/, auth: true, roles: ['ops'], name: 'summary' }
];

let state = store.loadSnapshot();
if (!state || state.fmt !== svc.FMT) state = svc.freshState();

// Rebuild pkgIndex Sets from array form (after snapshot load or import)
function rebuildPkgIndexSets(st) {
  if (st.pkgIndex) {
    for (const pkg of Object.keys(st.pkgIndex)) {
      if (Array.isArray(st.pkgIndex[pkg])) {
        st.pkgIndex[pkg] = new Set(st.pkgIndex[pkg]);
      }
    }
  }
}

// Rebuild exposureIndex from exposures array
function rebuildExposureIndex(st) {
  st.exposureIndex = {};
  if (st.exposures) {
    for (let i = 0; i < st.exposures.length; i++) {
      const exp = st.exposures[i];
      if (exp.closed_day === null) {
        if (!st.exposureIndex[exp.deployment_id]) st.exposureIndex[exp.deployment_id] = {};
        st.exposureIndex[exp.deployment_id][exp.advisory_id] = i;
      }
    }
  }
}

// Rebuild canonical pkgIndex from advisories (for validation)
function rebuildCanonicalPkgIndex(st) {
  const canonical = {};
  for (const advId of Object.keys(st.advisories)) {
    const adv = st.advisories[advId];
    if (!canonical[adv.package]) canonical[adv.package] = new Set();
    canonical[adv.package].add(advId);
  }
  return canonical;
}

rebuildPkgIndexSets(state);
rebuildExposureIndex(state);

let opSeq = (typeof state.applied_seq === 'number' && state.applied_seq > 0) ? state.applied_seq : 0;

// Mutex for state-replacing operations (import, reset)
let stateReplaceLock = Promise.resolve();

// Replay the write-ahead log over the snapshot. Entries at or before the
// snapshot's applied_seq are already reflected in it.
function replayEntry(e) {
  if (e.t === 'stale') {
    if (!state.idempotency[e.callerId]) state.idempotency[e.callerId] = {};
    state.idempotency[e.callerId][e.key] = { path: e.path, bodyKey: e.bodyKey, status: e.status, body: e.body };
    state.applied_seq = e.seq;
    return;
  }
  let r = null;
  if (e.name === 'tokens') r = svc.applyTokens(state, e.parsed);
  else if (e.name === 'releases') r = svc.applyReleases(state, e.parsed);
  else if (e.name === 'advisories') r = svc.applyAdvisories(state, e.parsed);
  else if (e.name === 'amendments') r = svc.applyAmendment(state, e.advId, e.parsed);
  else if (e.name === 'withdrawal') r = svc.applyWithdrawal(state, e.advId, e.parsed);
  else if (e.name === 'exploited') r = svc.applyExploited(state, e.advId, e.parsed);
  else if (e.name === 'acceptances') r = svc.applyAcceptance(state, e.parsed);
  else if (e.name === 'scans') r = svc.applyScan(state, state.deployments[e.depId], e.parsed);
  else if (e.name === 'changes') r = svc.applyChanges(state, state.deployments[e.depId], e.parsed);
  else if (e.name === 'plans') r = svc.applyPlans(state, e.parsed);
  else if (e.name === 'yanks') r = svc.applyYanks(state, e.parsed);
  else if (e.name === 'freezes') r = svc.applyFreezes(state, e.parsed);
  if (r && r.advanceDay !== undefined && r.advanceDay > state.highest_day) {
    state.highest_day = r.advanceDay;
  }
  if (e.parsed && e.t === 'op') {
    if (!state.history) state.history = [];
    state.history.push({ day: e.parsed.day, name: e.name, parsed: e.parsed, depId: e.depId || null, advId: e.advId || null, status: e.status });
  }
  if (!state.idempotency[e.callerId]) state.idempotency[e.callerId] = {};
  state.idempotency[e.callerId][e.key] = { path: e.path, bodyKey: e.bodyKey, status: e.status, body: e.body };
  state.applied_seq = e.seq;
}

for (const e of store.readWal()) {
  if (typeof e.seq !== 'number' || e.seq <= state.applied_seq) continue;
  try {
    replayEntry(e);
    if (e.seq > opSeq) opSeq = e.seq;
  } catch (err) {
    break; // torn or inconsistent tail: stop replay
  }
}
// Rebuild indexes after WAL replay (in case snapshot had arrays)
rebuildPkgIndexSets(state);
rebuildExposureIndex(state);
svc.recalculateCurrent(state);
rebuildExposureIndex(state);
// Startup compaction: fold the log into the snapshot.
store.writeSnapshot(state);
store.truncateWal();

function send(res, status, bodyObj) {
  if (status === 204) {
    res.writeHead(204);
    res.end();
    return;
  }
  const text = JSON.stringify(bodyObj === undefined ? null : bodyObj);
  res.writeHead(status, { 'Content-Type': 'application/json' });
  res.end(text);
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let size = 0;
    req.on('data', (c) => {
      size += c.length;
      if (size > MAX_BODY) {
        reject(new Error('body too large'));
        req.destroy();
        return;
      }
      chunks.push(c);
    });
    req.on('end', () => resolve(Buffer.concat(chunks).toString('utf8')));
    req.on('error', reject);
  });
}

function getCaller(token) {
  return svc.callerOf(state, token);
}

// RULING S1-R2: integer fields accept only JSON integer literals. The reviver
// sees the raw source text of each number, so 1.0 and 1e0 are rejected even
// though JSON.parse would hand back the integer 1.
function intLiteralReviver(k, v, ctx) {
  if (typeof v === 'number' && ctx && typeof ctx.source === 'string' &&
      /[.eE]/.test(ctx.source)) {
    throw new Error('non-integer literal');
  }
  return v;
}

function dashboardHtml() {
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Exposure Dashboard</title><style>body{font-family:system-ui,sans-serif;margin:2rem;color:#172033}header{display:flex;gap:.5rem;flex-wrap:wrap}input,select,button{font:inherit;padding:.5rem}#error{color:#8b0000;font-weight:600}main{margin-top:1rem}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(10rem,1fr));gap:.75rem}.card{background:#f3f5f8;padding:1rem;border-radius:.4rem}table{width:100%;border-collapse:collapse;margin-top:1rem}th,td{text-align:left;border-bottom:1px solid #ccd;padding:.5rem}@media(max-width:600px){body{margin:.75rem}table{display:block;overflow-x:auto}}</style></head><body><h1>Exposure Dashboard</h1><header><label>Ops token <input data-testid="dashboard-token" type="password"></label><button data-testid="dashboard-open">Open</button><button data-testid="dashboard-refresh">Refresh</button></header><div id="error" data-testid="dashboard-error" hidden></div><main id="fleet" hidden><section class="cards"><div class="card">Day <strong data-testid="summary-day">0</strong></div><div class="card">Open exposures <strong data-testid="summary-open-exposures">0</strong></div><div class="card">Overdue <strong data-testid="summary-overdue">0</strong></div><div class="card">Exploited open <strong data-testid="summary-exploited-open">0</strong></div><div class="card">Risk <strong data-testid="summary-risk">0</strong></div></section><label>Ecosystem <select data-testid="exposures-ecosystem"><option value="">All ecosystems</option><option value="plain">plain</option><option value="wren">wren</option><option value="heron">heron</option><option value="crane">crane</option></select></label><div data-testid="exposures"></div></main><script>(()=>{const q=s=>document.querySelector(s);let ok=false;async function load(){const token=q('[data-testid="dashboard-token"]').value;const err=q('[data-testid="dashboard-error"]');const fleet=q('#fleet');const box=q('[data-testid="exposures"]');try{const headers={Authorization:'Bearer '+token};const eco=q('[data-testid="exposures-ecosystem"]').value;const [s,r]=await Promise.all([fetch('/summary',{headers}),fetch('/exposures?limit=50'+(eco?'&ecosystem='+encodeURIComponent(eco):''),{headers})]);if(!s.ok||!r.ok)throw new Error('Invalid ops token');const sj=await s.json(),ej=await r.json();for(const [k,v] of Object.entries({'summary-day':sj.day,'summary-open-exposures':sj.open_exposures,'summary-overdue':sj.overdue,'summary-exploited-open':sj.exploited_open,'summary-risk':sj.risk}))q('[data-testid="'+k+'"]').textContent=String(v);box.replaceChildren();for(const e of ej.exposures){const tr=document.createElement('tr');tr.dataset.testid='exposure-'+e.deployment_id+'/'+e.advisory_id;for(const [suffix,text] of [['-package',e.ecosystem+' '+e.package],['-version',e.version],['-due',String(e.fix_by)],['-state',e.exploited?'exploited':e.overdue?'overdue':'open']]){const td=document.createElement('td');td.dataset.testid='exposure-'+e.deployment_id+'/'+e.advisory_id+suffix;td.textContent=text;tr.appendChild(td)}box.appendChild(tr)}err.hidden=true;fleet.hidden=false;ok=true}catch(e){err.textContent=e.message;err.hidden=false;fleet.hidden=true;box.replaceChildren();ok=false}}q('[data-testid="dashboard-open"]').addEventListener('click',load);q('[data-testid="dashboard-refresh"]').addEventListener('click',load);q('[data-testid="exposures-ecosystem"]').addEventListener('change',()=>{if(ok)load()})})();</script></body></html>`;
}

async function handle(req, res) {
  let route = null;
  let m = null;
  const u = new URL(req.url, 'http://localhost');
  const pathname = u.pathname;
  for (const r of ROUTES) {
    if (r.method === req.method) {
      m = r.re.exec(pathname);
      if (m) { route = r; break; }
    }
  }
  if (!route) {
    send(res, 404, svc.err('not_found', 'no such path'));
    return;
  }

  // token
  let caller = null;
  if (route.auth) {
    const h = req.headers['authorization'];
    if (typeof h !== 'string' || !h.startsWith('Bearer ')) {
      send(res, 401, svc.err('unauthenticated', 'missing or unknown token'));
      return;
    }
    const token = h.slice(7);
    caller = getCaller(token);
    if (!caller) {
      send(res, 401, svc.err('unauthenticated', 'missing or unknown token'));
      return;
    }
    // what the caller may do
    if (!route.roles.includes(caller.kind)) {
      send(res, 403, svc.err('forbidden', 'not allowed'));
      return;
    }
  }

  const query = {};
  for (const k of u.searchParams.keys()) query[k] = u.searchParams.get(k);

  // ids in the path
  let dep = null;
  let adv = null;
  if (route.name === 'exploited' || route.name === 'amendments' || route.name === 'withdrawal') {
    adv = state.advisories[m[1]];
    if (!adv) { send(res, 404, svc.err('not_found', 'unknown advisory')); return; }
  } else if (route.name === 'get-advisory') {
    adv = state.advisories[m[1]];
    if (!adv) { send(res, 404, svc.err('not_found', 'unknown advisory')); return; }
  } else if (route.name === 'scans' || route.name === 'changes' || route.name === 'get-deployment') {
    dep = state.deployments[m[1]];
    if (!dep) { send(res, 404, svc.err('not_found', 'unknown deployment')); return; }
    if (caller && caller.kind === 'team' && dep.team_id !== caller.team_id) {
      send(res, 404, svc.err('not_found', 'unknown deployment'));
      return;
    }
  }

  // body
  let parsedBody = undefined;
  if (req.method === 'POST') {
    let raw;
    try {
      raw = await readBody(req);
    } catch (e) {
      send(res, 422, svc.err('validation_failed', 'bad body'));
      return;
    }
    try {
      parsedBody = JSON.parse(raw.length ? raw : 'null', intLiteralReviver);
    } catch (e) {
      send(res, 422, svc.err('validation_failed', 'malformed body'));
      return;
    }
  }

  if ((route.name === 'freezes' || route.name === 'acceptances') && caller.kind === 'team') {
    const target = state.deployments[parsedBody && parsedBody.deployment_id];
    if (!target || target.team_id !== caller.team_id) {
      send(res, 404, svc.err('not_found', 'unknown deployment'));
      return;
    }
  }
  if (route.name === 'dashboard') {
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
    res.end(dashboardHtml());
    return;
  }
  if (route.name === 'health') {
    send(res, 200, { status: 'ok' });
    return;
  }
  if (route.name === 'reset') {
    const doReset = async () => {
      const r = svc.doReset(parsedBody);
      if (r.replaceState) {
        r.replaceState.applied_seq = opSeq;
        state = r.replaceState;
        rebuildPkgIndexSets(state);
        rebuildExposureIndex(state);
        store.writeSnapshot(state);
        store.truncateWal();
      }
      send(res, r.status, r.body);
    };
    stateReplaceLock = stateReplaceLock.then(doReset, doReset);
    await stateReplaceLock;
    return;
  }
  if (route.name === 'import') {
    const doImport = async () => {
      const r = svc.doImport(parsedBody);
      if (r.replaceState) {
        r.replaceState.applied_seq = opSeq;
        state = r.replaceState;
        // doImport already rebuilds pkgIndex Sets
        store.writeSnapshot(state);
        store.truncateWal();
      }
      send(res, r.status, r.body);
    };
    stateReplaceLock = stateReplaceLock.then(doImport, doImport);
    await stateReplaceLock;
    return;
  }
  if (route.name === 'export') {
    send(res, 200, svc.serializeStateForExport(state));
    return;
  }
  if (route.name === 'get-advisory') {
    send(res, 200, { advisory: svc.advisoryView(adv) });
    return;
  }
  if (route.name === 'get-deployment') {
    const r = svc.handleDeployment(state, caller, dep.deployment_id, query.as_of);
    send(res, r.status, r.body);
    return;
  }
  if (route.name === 'exposures') {
    const r = svc.handleExposures(state, caller, query);
    send(res, r.status, r.body);
    return;
  }
  if (route.name === 'summary') {
    const r = svc.handleSummary(state, query);
    send(res, r.status, r.body);
    return;
  }

  // the seven idempotent endpoints
  let v = null;
  if (route.name === 'tokens') v = svc.validateTokens(parsedBody);
  else if (route.name === 'releases') v = svc.validateReleases(parsedBody);
  else if (route.name === 'advisories') v = svc.validateAdvisories(parsedBody);
  else if (route.name === 'amendments') v = svc.validateAmendment(parsedBody, adv.ecosystem);
  else if (route.name === 'withdrawal') v = svc.validateWithdrawal(parsedBody);
  else if (route.name === 'exploited') v = svc.validateExploited(parsedBody);
  else if (route.name === 'acceptances') v = svc.validateAcceptance(parsedBody);
  else if (route.name === 'scans') v = svc.validateScan(parsedBody);
  else if (route.name === 'changes') v = svc.validateChanges(parsedBody);
  else if (route.name === 'plans') v = svc.validatePlans(parsedBody);
  else if (route.name === 'yanks') v = svc.validateYanks(parsedBody);
  else if (route.name === 'freezes') v = svc.validateFreezes(parsedBody);
  if (v.fail) {
    send(res, v.status, v.body);
    return;
  }

  // idempotency key
  const key = req.headers['idempotency-key'];
  if (typeof key !== 'string' || key.length < 1 || key.length > 200) {
    send(res, 422, svc.err('validation_failed', 'bad idempotency key'));
    return;
  }
  const callerId = caller.id;
  const bodyKey = svc.stableStringify(parsedBody);
  if (!state.idempotency[callerId]) state.idempotency[callerId] = {};
  const rec = state.idempotency[callerId][key];
  if (rec) {
    if (rec.path === pathname && rec.bodyKey === bodyKey) {
      send(res, rec.status, rec.body);
      return;
    }
    send(res, 409, svc.err('idempotency_key_reuse', 'key reused'));
    return;
  }

  // Ordinary requests retain the nondecreasing-day rule. Scans may be up to
  // fourteen days late, except below an imported document's fixed floor.
  const day = v.parsed.day;
  const scanFloor = Math.max(state.highest_day - 14, state.scan_min || 0);
  if (day < state.highest_day && (route.name !== 'scans' || day < scanFloor)) {
    const r = { status: 409, body: svc.err('stale_time', 'stale day'), record: true };
    await recordAndRespond(req, res, pathname, route, callerId, key, bodyKey, r, null);
    return;
  }

  // state + apply - serialize with state-replacing operations
  let r = null;
  const doMutate = async () => {
    if (route.name === 'tokens') r = svc.applyTokens(state, v.parsed);
    else if (route.name === 'releases') r = svc.applyReleases(state, v.parsed);
    else if (route.name === 'advisories') r = svc.applyAdvisories(state, v.parsed);
    else if (route.name === 'amendments') r = svc.applyAmendment(state, m[1], v.parsed);
    else if (route.name === 'withdrawal') r = svc.applyWithdrawal(state, m[1], v.parsed);
    else if (route.name === 'exploited') r = svc.applyExploited(state, m[1], v.parsed);
    else if (route.name === 'acceptances') r = svc.applyAcceptance(state, v.parsed);
    else if (route.name === 'scans') r = svc.applyScan(state, dep, v.parsed);
    else if (route.name === 'changes') r = svc.applyChanges(state, dep, v.parsed);
    else if (route.name === 'plans') r = svc.applyPlans(state, v.parsed);
    else if (route.name === 'yanks') r = svc.applyYanks(state, v.parsed);
    else if (route.name === 'freezes') r = svc.applyFreezes(state, v.parsed);
    r.apply = true;
    if (dep) r.depId = dep.deployment_id;
    if (adv) r.advId = adv.advisory_id;
    await recordAndRespond(req, res, pathname, route, callerId, key, bodyKey, r, v.parsed);
  };
  // Queue this mutation behind any ongoing state-replacing operation
  stateReplaceLock = stateReplaceLock.then(doMutate, doMutate);
  await stateReplaceLock;
}

async function recordAndRespond(req, res, pathname, route, callerId, key, bodyKey, r, parsed) {
  if (r.advanceDay !== undefined && r.advanceDay > state.highest_day) {
    state.highest_day = r.advanceDay;
  }
  if (r.apply && parsed) {
    if (!state.history) state.history = [];
    state.history.push({ day: parsed.day, name: route.name, parsed: JSON.parse(JSON.stringify(parsed)), depId: r.depId || null, advId: r.advId || null, status: r.status });
  }
  if (r.recalculate) {
    svc.recalculateCurrent(state);
    if (route.name === 'scans' && r.status === 200) {
      r.body = { deployment: svc.deploymentView(state.deployments[r.depId]) };
    }
  }
  if (r.record) {
    state.idempotency[callerId][key] = {
      path: pathname,
      bodyKey: bodyKey,
      status: r.status,
      body: r.body
    };
    opSeq += 1;
    const entry = {
      t: r.apply ? 'op' : 'stale',
      seq: opSeq,
      name: route.name,
      path: pathname,
      callerId: callerId,
      key: key,
      bodyKey: bodyKey,
      status: r.status,
      body: r.body,
      parsed: r.apply ? parsed : null,
      depId: r.depId || null,
      advId: r.advId || null
    };
    // fsync the WAL before the response: crash-safe per §2.
    await store.appendWalSync(entry);
    state.applied_seq = opSeq;
  }
  send(res, r.status, r.body);
}

const server = http.createServer((req, res) => {
  handle(req, res).catch((e) => {
    try {
      send(res, 500, svc.err('internal', 'internal error'));
    } catch (e2) {
      // response already sent
    }
  });
});

server.listen(PORT, '0.0.0.0', 1024, () => {
  process.stdout.write('listening on ' + PORT + '\n');
});
