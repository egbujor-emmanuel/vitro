'use strict';

const { parseVersion, cmpVersion, versionInRange, NAME_RE, ID_RE } = require('./versions');

const FMT = 'exposure-stage1-v1';

function err(code, message) {
  return { error: { code, message } };
}

function fail(message) {
  return { fail: true, status: 422, body: err('validation_failed', message) };
}

function isInt(x) {
  return typeof x === 'number' && Number.isInteger(x);
}

function isNonEmptyStr(x) {
  return typeof x === 'string' && x.length > 0;
}

function stableStringify(v) {
  if (v === null || typeof v !== 'object') return JSON.stringify(v);
  if (Array.isArray(v)) return '[' + v.map(stableStringify).join(',') + ']';
  const keys = Object.keys(v).sort();
  return '{' + keys.map((k) => JSON.stringify(k) + ':' + stableStringify(v[k])).join(',') + '}';
}

function freshState() {
  return {
    fmt: FMT,
    highest_day: 0,
    feed_token: null,
    scanner_token: null,
    ops_token: null,
    teams: {},
    deployments: {},
    releases: {},
    advisories: {},
    plans: {},
    exposures: [],
    used_tokens: {},
    idempotency: {}
  };
}

// ---------- derived helpers ----------

function tier(sev) {
  if (sev >= 90) return 7;
  if (sev >= 70) return 30;
  if (sev >= 40) return 90;
  return 180;
}

function callerOf(state, token) {
  if (token === state.feed_token) return { kind: 'feed', id: 'feed' };
  if (token === state.scanner_token) return { kind: 'scanner', id: 'scanner' };
  if (token === state.ops_token) return { kind: 'ops', id: 'ops' };
  for (const tid of Object.keys(state.teams)) {
    if (state.teams[tid] === token) return { kind: 'team', id: 'team:' + tid, team_id: tid };
  }
  return null;
}

function weightOf(exp, dep, adv, d) {
  const exploited = adv.exploited_day !== null && adv.exploited_day <= d;
  const overdue = d > exp.fix_by;
  return dep.criticality * adv.severity * (exploited ? 10 : 1) * (overdue ? 5 : 1);
}

function exposureView(state, exp) {
  const adv = state.advisories[exp.advisory_id];
  return {
    deployment_id: exp.deployment_id,
    advisory_id: exp.advisory_id,
    package: exp.package,
    version: exp.version,
    opened_day: exp.opened_day,
    fix_by: exp.fix_by,
    exploited: adv.exploited_day !== null,
    overdue: state.highest_day > exp.fix_by
  };
}

function advisoryView(adv) {
  return {
    advisory_id: adv.advisory_id,
    package: adv.package,
    ranges: adv.ranges.map((r) => ({ introduced: r.introduced, fixed: r.fixed })),
    severity: adv.severity,
    likelihood: adv.likelihood,
    published_day: adv.published_day,
    exploited_day: adv.exploited_day
  };
}

function deploymentView(dep) {
  const packages = Object.keys(dep.packages).sort().map((p) => ({ package: p, version: dep.packages[p] }));
  return {
    deployment_id: dep.deployment_id,
    team_id: dep.team_id,
    criticality: dep.criticality,
    windows: dep.windows,
    packages: packages,
    last_scan_day: dep.last_scan_day
  };
}

function findOpenExposure(state, depId, advId) {
  for (const e of state.exposures) {
    if (e.closed_day === null && e.deployment_id === depId && e.advisory_id === advId) return e;
  }
  return null;
}

function openExposure(state, depId, advId, pkg, version, day) {
  const adv = state.advisories[advId];
  state.exposures.push({
    deployment_id: depId,
    advisory_id: advId,
    package: pkg,
    version: version,
    opened_day: day,
    fix_by: day + tier(adv.severity),
    closed_day: null
  });
}

function inRangeParsed(r, pv) {
  if (r.introducedV !== null && cmpVersion(pv, r.introducedV) < 0) return false;
  if (r.fixedV !== null && cmpVersion(pv, r.fixedV) >= 0) return false;
  return true;
}

function holdsForAdvisory(adv, packages) {
  const v = packages[adv.package];
  if (v === undefined) return null;
  const pv = parseVersion(v);
  for (const r of adv.ranges) {
    if (inRangeParsed(r, pv)) return v;
  }
  return null;
}

// Events that change what runs (or what is published) update the exposure set.
function onScan(state, dep, newPackages, day) {
  const oldPackages = dep.packages;
  dep.packages = newPackages;
  dep.last_scan_day = day;
  const touched = [];
  for (const advId of Object.keys(state.advisories)) {
    const adv = state.advisories[advId];
    if (oldPackages[adv.package] !== undefined || newPackages[adv.package] !== undefined) {
      touched.push(advId);
    }
  }
  for (const advId of touched) {
    const adv = state.advisories[advId];
    const open = findOpenExposure(state, dep.deployment_id, advId);
    const newHold = holdsForAdvisory(adv, newPackages);
    if (open) {
      if (newHold !== null) {
        open.version = newHold;
      } else {
        open.closed_day = day;
      }
    } else if (newHold !== null) {
      openExposure(state, dep.deployment_id, advId, adv.package, newHold, day);
    }
  }
}

function onAdvisoryPublished(state, adv, day) {
  for (const depId of Object.keys(state.deployments)) {
    const dep = state.deployments[depId];
    if (findOpenExposure(state, depId, adv.advisory_id)) continue;
    const hold = holdsForAdvisory(adv, dep.packages);
    if (hold !== null) {
      openExposure(state, depId, adv.advisory_id, adv.package, hold, day);
    }
  }
}

// ---------- plan selection ----------

function computePlan(state, day, slots) {
  const eligible = {};
  for (const depId of Object.keys(state.deployments)) {
    const dep = state.deployments[depId];
    if (dep.windows.includes(((day % 7) + 7) % 7)) eligible[depId] = dep;
  }
  const candidates = [];
  for (const exp of state.exposures) {
    if (exp.closed_day !== null) continue;
    const dep = eligible[exp.deployment_id];
    if (!dep) continue;
    const running = dep.packages[exp.package];
    if (running === undefined) continue;
    const runningV = parseVersion(running);
    const adv = state.advisories[exp.advisory_id];
    // closable: some released version newer than running lies outside every range
    const rel = state.releases[exp.package] || {};
    let closable = false;
    for (const v of Object.keys(rel)) {
      const pv = parseVersion(v);
      if (cmpVersion(pv, runningV) > 0) {
        let outside = true;
        for (const r of adv.ranges) {
          if (inRangeParsed(r, pv)) { outside = false; break; }
        }
        if (outside) { closable = true; break; }
      }
    }
    if (!closable) continue;
    candidates.push({ exp, dep, adv, weight: weightOf(exp, dep, adv, day) });
  }
  candidates.sort((a, b) => {
    if (a.weight !== b.weight) return b.weight - a.weight;
    if (a.exp.deployment_id !== b.exp.deployment_id) {
      return a.exp.deployment_id < b.exp.deployment_id ? -1 : 1;
    }
    return a.exp.advisory_id < b.exp.advisory_id ? -1 : 1;
  });
  const upgrades = [];
  const have = new Set();
  for (const c of candidates) {
    if (upgrades.length >= slots) break;
    const key = c.exp.deployment_id + '|' + c.exp.package;
    if (have.has(key)) continue;
    const runningV = parseVersion(c.dep.packages[c.exp.package]);
    const rel = state.releases[c.exp.package] || {};
    const options = Object.keys(rel)
      .filter((v) => {
        const pv = parseVersion(v);
        if (cmpVersion(pv, runningV) <= 0) return false;
        for (const r of c.adv.ranges) {
          if (inRangeParsed(r, pv)) return false;
        }
        return true;
      })
      .sort((a, b) => {
        const d = rel[a] - rel[b];
        if (d !== 0) return d;
        return cmpVersion(parseVersion(a), parseVersion(b));
      });
    if (options.length === 0) continue;
    upgrades.push({ deployment_id: c.exp.deployment_id, package: c.exp.package, version: options[0] });
    have.add(key);
  }
  upgrades.sort((a, b) => {
    if (a.deployment_id !== b.deployment_id) return a.deployment_id < b.deployment_id ? -1 : 1;
    return a.package < b.package ? -1 : 1;
  });
  return upgrades;
}

// ---------- validation helpers ----------

function checkNoExtra(obj, allowed) {
  for (const k of Object.keys(obj)) {
    if (!allowed.includes(k)) return false;
  }
  return true;
}

function validWindows(w) {
  if (!Array.isArray(w) || w.length === 0) return false;
  const seen = new Set();
  for (const x of w) {
    if (!isInt(x) || x < 0 || x > 6) return false;
    if (seen.has(x)) return false;
    seen.add(x);
  }
  return true;
}

function validDay(body) {
  return isInt(body.day) && body.day >= 0;
}

// ---------- reset / import ----------

function doReset(body) {
  if (typeof body !== 'object' || body === null || Array.isArray(body)) return fail('bad body');
  if (!checkNoExtra(body, ['teams', 'deployments', 'feed_token', 'scanner_token', 'ops_token'])) {
    return fail('unknown field');
  }
  const teams = body.teams;
  const deployments = body.deployments;
  if (!Array.isArray(teams) || !Array.isArray(deployments)) {
    return fail('teams and deployments must be lists');
  }
  if (!isNonEmptyStr(body.feed_token) || !isNonEmptyStr(body.scanner_token) || !isNonEmptyStr(body.ops_token)) {
    return fail('tokens must be non-empty strings');
  }
  const seenTokens = new Set([body.feed_token, body.scanner_token, body.ops_token]);
  if (seenTokens.size !== 3) return fail('duplicate token');
  const seenTeams = new Set();
  const teamMap = {};
  for (const t of teams) {
    if (typeof t !== 'object' || t === null || Array.isArray(t)) return fail('bad team');
    if (!checkNoExtra(t, ['team_id', 'token'])) return fail('unknown field in team');
    if (typeof t.team_id !== 'string' || !ID_RE.test(t.team_id) || !isNonEmptyStr(t.token)) {
      return fail('bad team');
    }
    if (seenTeams.has(t.team_id) || seenTokens.has(t.token)) return fail('duplicate team or token');
    seenTeams.add(t.team_id);
    seenTokens.add(t.token);
    teamMap[t.team_id] = t.token;
  }
  const depMap = {};
  for (const d of deployments) {
    if (typeof d !== 'object' || d === null || Array.isArray(d)) return fail('bad deployment');
    if (!checkNoExtra(d, ['deployment_id', 'team_id', 'criticality', 'windows'])) {
      return fail('unknown field in deployment');
    }
    if (typeof d.deployment_id !== 'string' || !ID_RE.test(d.deployment_id)) return fail('bad deployment_id');
    if (typeof d.team_id !== 'string' || !seenTeams.has(d.team_id)) return fail('unknown team_id');
    if (!isInt(d.criticality) || d.criticality < 1 || d.criticality > 5) return fail('bad criticality');
    if (!validWindows(d.windows)) return fail('bad windows');
    if (depMap[d.deployment_id]) return fail('duplicate deployment_id');
    depMap[d.deployment_id] = {
      deployment_id: d.deployment_id,
      team_id: d.team_id,
      criticality: d.criticality,
      windows: d.windows.slice(),
      packages: {},
      last_scan_day: null,
      changes: []
    };
  }
  const st = freshState();
  st.feed_token = body.feed_token;
  st.scanner_token = body.scanner_token;
  st.ops_token = body.ops_token;
  st.teams = teamMap;
  st.deployments = depMap;
  st.highest_day = 0;
  for (const tok of seenTokens) st.used_tokens[tok] = true;
  return { status: 204, body: null, replaceState: st, persist: true };
}

function doImport(body) {
  const st = body;
  if (typeof st !== 'object' || st === null || Array.isArray(st)) {
    return fail('not a service document');
  }
  if (st.fmt !== FMT) return fail('not a service document');
  const keys = ['highest_day', 'feed_token', 'scanner_token', 'ops_token', 'teams', 'deployments',
    'releases', 'advisories', 'plans', 'exposures', 'used_tokens', 'idempotency'];
  for (const k of keys) {
    if (!(k in st)) return fail('not a service document');
  }
  if (!isInt(st.highest_day) || st.highest_day < 0) return fail('not a service document');
  for (const k of ['feed_token', 'scanner_token', 'ops_token']) {
    if (!isNonEmptyStr(st[k])) return fail('not a service document');
  }
  for (const k of ['teams', 'deployments', 'releases', 'advisories', 'plans', 'used_tokens', 'idempotency']) {
    if (typeof st[k] !== 'object' || st[k] === null || Array.isArray(st[k])) {
      return fail('not a service document');
    }
  }
  if (!Array.isArray(st.exposures)) return fail('not a service document');
  const copy = JSON.parse(JSON.stringify(st));
  copy.fmt = FMT;
  return { status: 204, body: null, replaceState: copy, persist: true };
}

// ---------- endpoint validators (body stage) ----------

function validateTokens(body) {
  if (!validDay(body)) return fail('bad day');
  if (!checkNoExtra(body, ['team_id','token','day','role','feed','scanner'])) return fail('unknown field');
  if (!isNonEmptyStr(body.token)) return fail('bad token');
  const roleKeys = ['role', 'feed', 'scanner'].filter((k) => k in body);
  if (roleKeys.length !== 1) return fail('exactly one of role, feed, scanner');
  let target = null;
  if (roleKeys[0] === 'role') {
    if (body.role === 'feed') target = 'feed';
    else if (body.role === 'scanner') target = 'scanner';
    else if (body.role === 'team') target = 'team';
    else return fail('bad role');
  } else if (roleKeys[0] === 'feed') {
    if (body.feed !== true) return fail('bad feed');
    target = 'feed';
  } else {
    if (body.scanner !== true) return fail('bad scanner');
    target = 'scanner';
  }
  let teamId = null;
  if (body.team_id !== undefined) {
    if (typeof body.team_id !== 'string' || !ID_RE.test(body.team_id)) return fail('bad team_id');
    teamId = body.team_id;
  }
  if (target === 'team' && teamId === null) return fail('team_id required');
  return { parsed: { day: body.day, token: body.token, team_id: teamId, target } };
}

function applyTokens(state, p) {
  if (p.team_id !== null && !(p.team_id in state.teams)) {
    return { status: 404, body: err('not_found', 'unknown team'), persist: true, record: true };
  }
  if (state.used_tokens[p.token]) {
    return { status: 409, body: err('token_taken', 'token already used'), persist: true, record: true };
  }
  if (p.target === 'team') state.teams[p.team_id] = p.token;
  else if (p.target === 'feed') state.feed_token = p.token;
  else state.scanner_token = p.token;
  state.used_tokens[p.token] = true;
  return {
    status: 200,
    body: { token: { team_id: p.team_id, day: p.day } },
    persist: true,
    record: true,
    advanceDay: p.day
  };
}

function validateReleases(body) {
  if (!validDay(body)) return fail('bad day');
  if (!checkNoExtra(body, ['package','version','day'])) return fail('unknown field');
  if (typeof body.package !== 'string' || !NAME_RE.test(body.package)) return fail('bad package');
  if (parseVersion(body.version) === null) return fail('bad version');
  return { parsed: { day: body.day, package: body.package, version: body.version } };
}

function applyReleases(state, p) {
  if (state.releases[p.package] && state.releases[p.package][p.version] !== undefined) {
    return { status: 409, body: err('already_released', 'already released'), persist: true, record: true };
  }
  if (!state.releases[p.package]) state.releases[p.package] = {};
  state.releases[p.package][p.version] = p.day;
  return {
    status: 201,
    body: { release: { package: p.package, version: p.version, day: p.day } },
    persist: true,
    record: true,
    advanceDay: p.day
  };
}

function validateAdvisories(body) {
  if (!validDay(body)) return fail('bad day');
  if (!checkNoExtra(body, ['advisory_id','package','ranges','severity','likelihood','day'])) return fail('unknown field');
  if (typeof body.advisory_id !== 'string' || !ID_RE.test(body.advisory_id)) return fail('bad advisory_id');
  if (typeof body.package !== 'string' || !NAME_RE.test(body.package)) return fail('bad package');
  if (!Array.isArray(body.ranges) || body.ranges.length < 1 || body.ranges.length > 10) {
    return fail('bad ranges');
  }
  const ranges = [];
  for (const r of body.ranges) {
    if (typeof r !== 'object' || r === null || Array.isArray(r) || !checkNoExtra(r, ['introduced', 'fixed'])) {
      return fail('bad range');
    }
    if (r.introduced !== null && parseVersion(r.introduced) === null) return fail('bad introduced');
    if (r.fixed !== null && parseVersion(r.fixed) === null) return fail('bad fixed');
    if (r.introduced !== null && r.fixed !== null) {
      if (cmpVersion(parseVersion(r.introduced), parseVersion(r.fixed)) >= 0) {
        return fail('introduced must be older than fixed');
      }
    }
    ranges.push({
      introduced: r.introduced,
      fixed: r.fixed,
      introducedV: r.introduced === null ? null : parseVersion(r.introduced),
      fixedV: r.fixed === null ? null : parseVersion(r.fixed)
    });
  }
  if (!isInt(body.severity) || body.severity < 0 || body.severity > 100) return fail('bad severity');
  if (!isInt(body.likelihood) || body.likelihood < 0 || body.likelihood > 1000) return fail('bad likelihood');
  return {
    parsed: {
      day: body.day,
      advisory_id: body.advisory_id,
      package: body.package,
      ranges,
      severity: body.severity,
      likelihood: body.likelihood
    }
  };
}

function applyAdvisories(state, p) {
  if (state.advisories[p.advisory_id]) {
    return { status: 409, body: err('already_exists', 'advisory exists'), persist: true, record: true };
  }
  const adv = {
    advisory_id: p.advisory_id,
    package: p.package,
    ranges: p.ranges,
    severity: p.severity,
    likelihood: p.likelihood,
    published_day: p.day,
    exploited_day: null
  };
  state.advisories[p.advisory_id] = adv;
  onAdvisoryPublished(state, adv, p.day);
  return {
    status: 201,
    body: { advisory: advisoryView(adv) },
    persist: true,
    record: true,
    advanceDay: p.day
  };
}

function validateExploited(body) {
  if (!validDay(body)) return fail('bad day');
  if (!checkNoExtra(body, ['day'])) return fail('unknown field');
  return { parsed: { day: body.day } };
}

function applyExploited(state, advisoryId, p) {
  const adv = state.advisories[advisoryId];
  if (adv.exploited_day !== null) {
    return { status: 409, body: err('already_exploited', 'already exploited'), persist: true, record: true };
  }
  adv.exploited_day = p.day;
  return {
    status: 200,
    body: { advisory: advisoryView(adv) },
    persist: true,
    record: true,
    advanceDay: p.day
  };
}

function validateScan(body) {
  if (!validDay(body)) return fail('bad day');
  if (!checkNoExtra(body, ['day','packages'])) return fail('unknown field');
  if (!Array.isArray(body.packages)) return fail('bad packages');
  const newPackages = {};
  for (const item of body.packages) {
    if (typeof item !== 'object' || item === null || Array.isArray(item) ||
        !checkNoExtra(item, ['package', 'version'])) {
      return fail('bad package entry');
    }
    if (typeof item.package !== 'string' || !NAME_RE.test(item.package)) return fail('bad package');
    if (parseVersion(item.version) === null) return fail('bad version');
    if (item.package in newPackages) return fail('duplicate package');
    newPackages[item.package] = item.version;
  }
  return { parsed: { day: body.day, packages: newPackages } };
}

function applyScan(state, dep, p) {
  for (const pkg of Object.keys(p.packages)) {
    if (!state.releases[pkg] || state.releases[pkg][p.packages[pkg]] === undefined) {
      return { status: 409, body: err('unknown_release', 'not released'), persist: true, record: true };
    }
  }
  onScan(state, dep, p.packages, p.day);
  return {
    status: 200,
    body: { deployment: deploymentView(dep) },
    persist: true,
    record: true,
    advanceDay: p.day
  };
}

function validateChanges(body) {
  if (!validDay(body)) return fail('bad day');
  if (!checkNoExtra(body, ['day', 'criticality', 'windows'])) return fail('unknown field');
  const hasCrit = 'criticality' in body;
  const hasWin = 'windows' in body;
  if (!hasCrit && !hasWin) return fail('need criticality or windows');
  if (hasCrit && (!isInt(body.criticality) || body.criticality < 1 || body.criticality > 5)) {
    return fail('bad criticality');
  }
  if (hasWin && !validWindows(body.windows)) return fail('bad windows');
  return {
    parsed: {
      day: body.day,
      criticality: hasCrit ? body.criticality : null,
      windows: hasWin ? body.windows.slice() : null
    }
  };
}

function applyChanges(state, dep, p) {
  if (p.criticality !== null) dep.criticality = p.criticality;
  if (p.windows !== null) dep.windows = p.windows;
  dep.changes.push({ day: p.day, criticality: dep.criticality, windows: dep.windows });
  return {
    status: 200,
    body: { deployment: deploymentView(dep) },
    persist: true,
    record: true,
    advanceDay: p.day
  };
}

function validatePlans(body) {
  if (!validDay(body)) return fail('bad day');
  if (!checkNoExtra(body, ['day','slots'])) return fail('unknown field');
  if (!isInt(body.slots) || body.slots < 0 || body.slots > 1000) return fail('bad slots');
  return { parsed: { day: body.day, slots: body.slots } };
}

function applyPlans(state, p) {
  if (state.plans[p.day]) {
    return { status: 409, body: err('already_planned', 'already planned'), persist: true, record: true };
  }
  const upgrades = computePlan(state, p.day, p.slots);
  state.plans[p.day] = { slots: p.slots, upgrades: upgrades };
  return {
    status: 201,
    body: { plan: { day: p.day, slots: p.slots, upgrades: upgrades } },
    persist: true,
    record: true,
    advanceDay: p.day
  };
}

// ---------- exposures listing ----------

function handleExposures(state, caller, query) {
  let limit = 100;
  if (query.limit !== undefined) {
    if (!/^[0-9]+$/.test(query.limit)) return fail('bad limit');
    limit = parseInt(query.limit, 10);
    if (limit < 1 || limit > 500) return fail('bad limit');
  }
  let afterDep = null;
  let afterAdv = null;
  if (query.after !== undefined) {
    const m = /^([^/]+)\/([^/]*)$/.exec(query.after);
    if (!m || !ID_RE.test(m[1]) || !ID_RE.test(m[2])) return fail('bad after');
    afterDep = m[1];
    afterAdv = m[2];
  }
  let depFilter = null;
  if (query.deployment_id !== undefined) {
    if (typeof query.deployment_id !== 'string' || !ID_RE.test(query.deployment_id)) {
      return fail('bad deployment_id');
    }
    const dep = state.deployments[query.deployment_id];
    if (!dep) return { status: 404, body: err('not_found', 'unknown deployment') };
    if (caller.kind === 'team' && dep.team_id !== caller.team_id) {
      return { status: 404, body: err('not_found', 'unknown deployment') };
    }
    depFilter = query.deployment_id;
  }
  let items = [];
  for (const e of state.exposures) {
    if (e.closed_day !== null) continue;
    if (depFilter !== null && e.deployment_id !== depFilter) continue;
    if (caller.kind === 'team' && state.deployments[e.deployment_id].team_id !== caller.team_id) continue;
    items.push(e);
  }
  items.sort((a, b) => {
    if (a.deployment_id !== b.deployment_id) return a.deployment_id < b.deployment_id ? -1 : 1;
    return a.advisory_id < b.advisory_id ? -1 : 1;
  });
  if (afterDep !== null) {
    items = items.filter((e) => {
      if (e.deployment_id !== afterDep) return e.deployment_id > afterDep;
      return e.advisory_id > afterAdv;
    });
  }
  const page = items.slice(0, limit);
  return {
    status: 200,
    body: {
      exposures: page.map((e) => exposureView(state, e)),
      has_more: items.length > limit
    }
  };
}

function handleSummary(state) {
  const d = state.highest_day;
  let open = 0;
  let overdue = 0;
  let exploitedOpen = 0;
  let risk = 0;
  for (const e of state.exposures) {
    if (e.closed_day !== null) continue;
    const dep = state.deployments[e.deployment_id];
    const adv = state.advisories[e.advisory_id];
    open += 1;
    const isOver = d > e.fix_by;
    const isExp = adv.exploited_day !== null;
    if (isOver) overdue += 1;
    if (isExp) exploitedOpen += 1;
    risk += dep.criticality * adv.severity * (isExp && adv.exploited_day <= d ? 10 : 1) * (isOver ? 5 : 1);
  }
  return {
    status: 200,
    body: { day: d, open_exposures: open, overdue: overdue, exploited_open: exploitedOpen, risk: risk }
  };
}

module.exports = {
  FMT,
  err,
  fail,
  freshState,
  callerOf,
  stableStringify,
  doReset,
  doImport,
  validateTokens,
  applyTokens,
  validateReleases,
  applyReleases,
  validateAdvisories,
  applyAdvisories,
  validateExploited,
  applyExploited,
  validateScan,
  applyScan,
  validateChanges,
  applyChanges,
  validatePlans,
  applyPlans,
  handleExposures,
  handleSummary,
  deploymentView,
  advisoryView
};
