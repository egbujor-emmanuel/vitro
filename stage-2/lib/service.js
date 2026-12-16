'use strict';

const crypto = require('crypto');
const { parseVersion, cmpVersion, versionInRange, NAME_RE, ID_RE, validEcosystem, ecosystemOf } = require('./versions');

const FMT = 'exposure-stage2-v1';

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
    yanks: {},
    freezes: {},
    exposures: [],
    exposureIndex: {},  // deployment_id -> advisory_id -> exposure index in exposures array
    used_tokens: {},
    idempotency: {},
    applied_seq: 0,
    pkgIndex: {}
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
    ecosystem: exp.ecosystem,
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
    ecosystem: adv.ecosystem,
    package: adv.package,
    ranges: adv.ranges.map((r) => ({ introduced: r.introduced, fixed: r.fixed })),
    severity: adv.severity,
    likelihood: adv.likelihood,
    published_day: adv.published_day,
    exploited_day: adv.exploited_day
  };
}

function deploymentView(dep) {
  const packages = dep.packages.slice().sort((a, b) => a.ecosystem === b.ecosystem ? (a.package < b.package ? -1 : a.package > b.package ? 1 : 0) : (a.ecosystem < b.ecosystem ? -1 : 1)).map((p) => ({ ecosystem: p.ecosystem, package: p.package, version: p.version }));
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
  const depIndex = state.exposureIndex[depId];
  if (!depIndex) return null;
  const expIdx = depIndex[advId];
  if (expIdx === undefined) return null;
  const exp = state.exposures[expIdx];
  if (exp && exp.closed_day === null && exp.deployment_id === depId && exp.advisory_id === advId) {
    return exp;
  }
  return null;
}

function openExposure(state, depId, advId, pkg, version, day) {
  const adv = state.advisories[advId];
  const exp = {
    deployment_id: depId,
    advisory_id: advId,
    ecosystem: adv.ecosystem,
    package: pkg,
    version: version,
    opened_day: day,
    fix_by: day + tier(adv.severity),
    closed_day: null
  };
  const idx = state.exposures.length;
  state.exposures.push(exp);
  if (!state.exposureIndex[depId]) state.exposureIndex[depId] = {};
  state.exposureIndex[depId][advId] = idx;
}

function inRangeParsed(r, pv, ecosystem) {
  if (r.introducedV !== null && cmpVersion(pv, r.introducedV, ecosystem) < 0) return false;
  if (r.fixedV !== null && cmpVersion(pv, r.fixedV, ecosystem) >= 0) return false;
  return true;
}

function holdsForAdvisory(adv, packages) {
  const entry = packages.find((p) => p.ecosystem === adv.ecosystem && p.package === adv.package);
  if (!entry) return null;
  const pv = parseVersion(entry.version, adv.ecosystem);
  for (const r of adv.ranges) {
    if (inRangeParsed(r, pv, adv.ecosystem)) return entry.version;
  }
  return null;
}

// Events that change what runs (or what is published) update the exposure set.
function onScan(state, dep, newPackages, day) {
  const oldPackages = dep.packages;
  dep.packages = newPackages;
  dep.last_scan_day = day;
  // Use an array and deduplicate manually to avoid Set allocation
  const touchedAdvisoryIds = [];
  for (const pkg of oldPackages.concat(newPackages)) {
    const advIds = state.pkgIndex[pkg.ecosystem + '|' + pkg.package];
    if (advIds) for (const id of advIds) touchedAdvisoryIds.push(id);
  }
  // Deduplicate
  const seen = new Set();
  for (const advId of touchedAdvisoryIds) {
    if (seen.has(advId)) continue;
    seen.add(advId);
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
  const candidates = [];
  for (const exp of state.exposures) {
    if (exp.closed_day !== null) continue;
    const dep = state.deployments[exp.deployment_id];
    if (!dep || !dep.windows.includes(((day % 7) + 7) % 7)) continue;
    if ((state.freezes[exp.deployment_id] || []).some(f => f.from <= day && day <= f.until)) continue;
    const adv = state.advisories[exp.advisory_id];
    const running = dep.packages.find(p => p.ecosystem === adv.ecosystem && p.package === adv.package);
    if (!running) continue;
    const runningV = parseVersion(running.version, adv.ecosystem);
    const releases = state.releases[adv.ecosystem] && state.releases[adv.ecosystem][adv.package];
    if (!releases) continue;
    const options = [];
    for (const text of Object.keys(releases)) {
      const pv = parseVersion(text, adv.ecosystem);
      if (!pv || cmpVersion(pv, runningV, adv.ecosystem) <= 0) continue;
      const yanks = state.yanks[adv.ecosystem + '|' + adv.package] || [];
      if (yanks.some(y => cmpVersion(pv, y.v, adv.ecosystem) === 0)) continue;
      if (adv.ranges.some(r => inRangeParsed(r, pv, adv.ecosystem))) continue;
      options.push({ text, v: pv, day: releases[text] });
    }
    options.sort((a, b) => cmpVersion(a.v, b.v, adv.ecosystem));
    if (options.length === 0) continue;
    candidates.push({ exp, dep, adv, options, weight: weightOf(exp, dep, adv, day) });
  }
  candidates.sort((a, b) => b.weight - a.weight || (a.exp.deployment_id < b.exp.deployment_id ? -1 : a.exp.deployment_id > b.exp.deployment_id ? 1 : 0) || (a.exp.advisory_id < b.exp.advisory_id ? -1 : a.exp.advisory_id > b.exp.advisory_id ? 1 : 0));
  const upgrades = [];
  const seenDepPkg = new Set();
  const slotKeys = new Set();
  for (const c of candidates) {
    const dp = c.exp.deployment_id + '|' + c.exp.ecosystem + '|' + c.exp.package;
    if (seenDepPkg.has(dp)) continue;
    let chosen = null;
    let slot = null;
    for (const option of c.options) {
      const optionSlot = c.exp.ecosystem === 'plain' ? 'plain|' + dp : 'shared|' + c.exp.ecosystem + '|' + c.exp.package + '|' + option.text;
      if (slotKeys.has(optionSlot) || slotKeys.size < slots) {
        chosen = option;
        slot = optionSlot;
        break;
      }
    }
    if (!chosen) continue;
    slotKeys.add(slot);
    seenDepPkg.add(dp);
    upgrades.push({ deployment_id: c.exp.deployment_id, ecosystem: c.exp.ecosystem, package: c.exp.package, version: chosen.text });
  }
  upgrades.sort((a, b) => a.deployment_id < b.deployment_id ? -1 : a.deployment_id > b.deployment_id ? 1 : a.ecosystem < b.ecosystem ? -1 : a.ecosystem > b.ecosystem ? 1 : a.package < b.package ? -1 : a.package > b.package ? 1 : 0);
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
      packages: [],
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
  st.applied_seq = 0;
  return { status: 204, body: null, replaceState: st, replacePersist: true };
}

function exactKeys(obj, keys) {
  const ks = Object.keys(obj).sort();
  const want = keys.slice().sort();
  if (ks.length !== want.length) return false;
  return ks.every((k, i) => k === want[i]);
}

function isMap(x) {
  return typeof x === 'object' && x !== null && !Array.isArray(x);
}

function validImportWindows(w) {
  if (!Array.isArray(w) || w.length === 0) return false;
  const seen = new Set();
  for (const x of w) {
    if (!isInt(x) || x < 0 || x > 6) return false;
    if (seen.has(x)) return false;
    seen.add(x);
  }
  return true;
}

function importRange(r) {
  if (!isMap(r) || !exactKeys(r, ['introduced', 'fixed', 'introducedV', 'fixedV'])) return false;
  if (r.introduced !== null && parseVersion(r.introduced) === null) return false;
  if (r.fixed !== null && parseVersion(r.fixed) === null) return false;
  if (r.introduced !== null && r.fixed !== null) {
    if (cmpVersion(parseVersion(r.introduced), parseVersion(r.fixed)) >= 0) return false;
  }
  const iv = r.introduced === null ? null : parseVersion(r.introduced);
  const fv = r.fixed === null ? null : parseVersion(r.fixed);
  if (JSON.stringify(r.introducedV) !== JSON.stringify(iv)) return false;
  if (JSON.stringify(r.fixedV) !== JSON.stringify(fv)) return false;
  return true;
}

// Full nested validation: the document must look exactly like one this service
// produced (GET /_test/export). Anything else is 422 and state is untouched.
function validateServiceDocument(st) {
  if (!isMap(st)) return null;
  if (!exactKeys(st, ['fmt', 'applied_seq', 'highest_day', 'feed_token', 'scanner_token', 'ops_token',
    'teams', 'deployments', 'releases', 'advisories', 'plans', 'exposures', 'used_tokens', 'idempotency', 'pkgIndex', 'exportHash'])) {
    return null;
  }
  if (st.fmt !== FMT) return null;
  if (!isInt(st.applied_seq) || st.applied_seq < 0) return null;
  if (!isInt(st.highest_day) || st.highest_day < 0) return null;
  for (const k of ['feed_token', 'scanner_token', 'ops_token']) {
    if (!isNonEmptyStr(st[k])) return null;
  }
  if (!isMap(st.teams) || !isMap(st.deployments) || !isMap(st.releases) || !isMap(st.advisories) ||
      !isMap(st.plans) || !isMap(st.used_tokens) || !isMap(st.idempotency) || !isMap(st.pkgIndex)) {
    return null;
  }
  if (!Array.isArray(st.exposures)) return null;
  for (const tid of Object.keys(st.teams)) {
    if (!ID_RE.test(tid) || !isNonEmptyStr(st.teams[tid])) return null;
  }
  for (const depId of Object.keys(st.deployments)) {
    const d = st.deployments[depId];
    if (!isMap(d) || !exactKeys(d, ['deployment_id', 'team_id', 'criticality', 'windows', 'packages', 'last_scan_day', 'changes'])) return null;
    if (d.deployment_id !== depId || !ID_RE.test(depId)) return null;
    if (!(d.team_id in st.teams)) return null;
    if (!isInt(d.criticality) || d.criticality < 1 || d.criticality > 5) return null;
    if (!validImportWindows(d.windows)) return null;
    if (!isMap(d.packages)) return null;
    for (const p of Object.keys(d.packages)) {
      if (!NAME_RE.test(p) || parseVersion(d.packages[p]) === null) return null;
    }
    if (d.last_scan_day !== null && (!isInt(d.last_scan_day) || d.last_scan_day < 0)) return null;
    if (!Array.isArray(d.changes)) return null;
    for (const c of d.changes) {
      if (!isMap(c) || !exactKeys(c, ['day', 'criticality', 'windows'])) return null;
      if (!isInt(c.day) || c.day < 0) return null;
      if (!isInt(c.criticality) || c.criticality < 1 || c.criticality > 5) return null;
      if (!validImportWindows(c.windows)) return null;
    }
  }
  for (const pkg of Object.keys(st.releases)) {
    if (!NAME_RE.test(pkg) || !isMap(st.releases[pkg])) return null;
    for (const v of Object.keys(st.releases[pkg])) {
      if (parseVersion(v) === null || !isInt(st.releases[pkg][v]) || st.releases[pkg][v] < 0) return null;
    }
  }
  for (const advId of Object.keys(st.advisories)) {
    const a = st.advisories[advId];
    if (!isMap(a) || !exactKeys(a, ['advisory_id', 'package', 'ranges', 'severity', 'likelihood', 'published_day', 'exploited_day'])) return null;
    if (a.advisory_id !== advId || !ID_RE.test(advId)) return null;
    if (!NAME_RE.test(a.package)) return null;
    if (!Array.isArray(a.ranges) || a.ranges.length < 1 || a.ranges.length > 10) return null;
    for (const r of a.ranges) {
      if (!importRange(r)) return null;
    }
    if (!isInt(a.severity) || a.severity < 0 || a.severity > 100) return null;
    if (!isInt(a.likelihood) || a.likelihood < 0 || a.likelihood > 1000) return null;
    if (!isInt(a.published_day) || a.published_day < 0) return null;
    if (a.exploited_day !== null && (!isInt(a.exploited_day) || a.exploited_day < 0)) return null;
  }
  for (const dayKey of Object.keys(st.plans)) {
    const p = st.plans[dayKey];
    if (!/^(0|[1-9][0-9]*)$/.test(dayKey)) return null;
    if (!isMap(p) || !exactKeys(p, ['slots', 'upgrades'])) return null;
    if (!isInt(p.slots) || p.slots < 0 || p.slots > 1000) return null;
    if (!Array.isArray(p.upgrades)) return null;
    for (const u of p.upgrades) {
      if (!isMap(u) || !exactKeys(u, ['deployment_id', 'package', 'version'])) return null;
      if (!(u.deployment_id in st.deployments)) return null;
      if (!st.releases[u.package] || st.releases[u.package][u.version] === undefined) return null;
    }
  }
  for (const e of st.exposures) {
    if (!isMap(e) || !exactKeys(e, ['deployment_id', 'advisory_id', 'package', 'version', 'opened_day', 'fix_by', 'closed_day'])) return null;
    if (!(e.deployment_id in st.deployments)) return null;
    if (!(e.advisory_id in st.advisories)) return null;
    if (e.package !== st.advisories[e.advisory_id].package) return null;
    if (parseVersion(e.version) === null) return null;
    if (!isInt(e.opened_day) || e.opened_day < 0) return null;
    if (!isInt(e.fix_by) || e.fix_by < e.opened_day) return null;
    if (e.closed_day !== null && (!isInt(e.closed_day) || e.closed_day < e.opened_day)) return null;
  }
  for (const tok of Object.keys(st.used_tokens)) {
    if (!isNonEmptyStr(tok) || st.used_tokens[tok] !== true) return null;
  }
  for (const callerId of Object.keys(st.idempotency)) {
    if (!isNonEmptyStr(callerId) || !isMap(st.idempotency[callerId])) return null;
    for (const key of Object.keys(st.idempotency[callerId])) {
      const rec = st.idempotency[callerId][key];
      if (!isNonEmptyStr(key) || !isMap(rec) || !exactKeys(rec, ['path', 'bodyKey', 'status', 'body'])) return null;
      if (typeof rec.path !== 'string' || typeof rec.bodyKey !== 'string') return null;
      if (!isInt(rec.status)) return null;
    }
  }
  // Validate pkgIndex: object mapping package names to arrays of advisory IDs
  // Also verify it matches the canonical index derived from advisories
  const canonicalPkgIndex = {};
  for (const advId of Object.keys(st.advisories)) {
    const adv = st.advisories[advId];
    if (!canonicalPkgIndex[adv.package]) canonicalPkgIndex[adv.package] = [];
    canonicalPkgIndex[adv.package].push(advId);
  }
  // Sort for consistent comparison
  for (const pkg of Object.keys(canonicalPkgIndex)) {
    canonicalPkgIndex[pkg].sort();
  }
  const providedPkgIndex = st.pkgIndex;
  // Compare keys
  const canonicalKeys = Object.keys(canonicalPkgIndex).sort();
  const providedKeys = Object.keys(providedPkgIndex).sort();
  if (canonicalKeys.length !== providedKeys.length) return null;
  for (let i = 0; i < canonicalKeys.length; i++) {
    if (canonicalKeys[i] !== providedKeys[i]) return null;
  }
  // Compare values
  for (const pkg of canonicalKeys) {
    const canonicalAdvIds = canonicalPkgIndex[pkg].slice().sort();
    const providedAdvIds = providedPkgIndex[pkg].slice().sort();
    if (canonicalAdvIds.length !== providedAdvIds.length) return null;
    for (let j = 0; j < canonicalAdvIds.length; j++) {
      if (canonicalAdvIds[j] !== providedAdvIds[j]) return null;
    }
  }
  // Also verify each provided entry refers to existing advisory with matching package
  for (const pkg of Object.keys(providedPkgIndex)) {
    if (!NAME_RE.test(pkg)) return null;
    const advIds = providedPkgIndex[pkg];
    if (!Array.isArray(advIds)) return null;
    for (const advId of advIds) {
      if (typeof advId !== 'string' || !ID_RE.test(advId)) return null;
      if (!(advId in st.advisories)) return null;
      if (st.advisories[advId].package !== pkg) return null;
    }
  }
  return true;
}

function validateStage1ServiceDocument(st) {
  if (!isMap(st)) return false;
  if (!exactKeys(st, ['fmt', 'applied_seq', 'highest_day', 'feed_token', 'scanner_token', 'ops_token',
    'teams', 'deployments', 'releases', 'advisories', 'plans', 'exposures', 'used_tokens', 'idempotency', 'pkgIndex', 'exportHash'])) return false;
  if (st.fmt !== 'exposure-stage1-v1') return false;
  if (!isInt(st.applied_seq) || st.applied_seq < 0) return false;
  if (!isInt(st.highest_day) || st.highest_day < 0) return false;
  for (const k of ['feed_token', 'scanner_token', 'ops_token']) {
    if (!isNonEmptyStr(st[k])) return false;
  }
  if (!isMap(st.teams) || !isMap(st.deployments) || !isMap(st.releases) || !isMap(st.advisories) ||
      !isMap(st.plans) || !isMap(st.used_tokens) || !isMap(st.idempotency) || !isMap(st.pkgIndex) ||
      !Array.isArray(st.exposures)) return false;
  for (const tid of Object.keys(st.teams)) {
    if (!ID_RE.test(tid) || !isNonEmptyStr(st.teams[tid])) return false;
  }
  for (const depId of Object.keys(st.deployments)) {
    const d = st.deployments[depId];
    if (!isMap(d) || !exactKeys(d, ['deployment_id', 'team_id', 'criticality', 'windows', 'packages', 'last_scan_day', 'changes'])) return false;
    if (d.deployment_id !== depId || !ID_RE.test(depId) || !(d.team_id in st.teams)) return false;
    if (!isInt(d.criticality) || d.criticality < 1 || d.criticality > 5 || !validImportWindows(d.windows) || !isMap(d.packages)) return false;
    for (const p of Object.keys(d.packages)) {
      if (!NAME_RE.test(p) || parseVersion(d.packages[p], 'plain') === null) return false;
    }
    if (d.last_scan_day !== null && (!isInt(d.last_scan_day) || d.last_scan_day < 0)) return false;
    if (!Array.isArray(d.changes)) return false;
    for (const c of d.changes) {
      if (!isMap(c) || !exactKeys(c, ['day', 'criticality', 'windows'])) return false;
      if (!isInt(c.day) || c.day < 0 || !isInt(c.criticality) || c.criticality < 1 || c.criticality > 5 || !validImportWindows(c.windows)) return false;
    }
  }
  for (const pkg of Object.keys(st.releases)) {
    if (!NAME_RE.test(pkg) || !isMap(st.releases[pkg])) return false;
    for (const v of Object.keys(st.releases[pkg])) {
      if (parseVersion(v, 'plain') === null || !isInt(st.releases[pkg][v]) || st.releases[pkg][v] < 0) return false;
    }
  }
  for (const advId of Object.keys(st.advisories)) {
    const a = st.advisories[advId];
    if (!isMap(a) || !exactKeys(a, ['advisory_id', 'package', 'ranges', 'severity', 'likelihood', 'published_day', 'exploited_day'])) return false;
    if (a.advisory_id !== advId || !ID_RE.test(advId) || !NAME_RE.test(a.package)) return false;
    if (!Array.isArray(a.ranges) || a.ranges.length < 1 || a.ranges.length > 10) return false;
    for (const r of a.ranges) {
      if (!isMap(r) || !exactKeys(r, ['introduced', 'fixed', 'introducedV', 'fixedV'])) return false;
      if (r.introduced !== null && parseVersion(r.introduced, 'plain') === null) return false;
      if (r.fixed !== null && parseVersion(r.fixed, 'plain') === null) return false;
      if (r.introduced !== null && r.fixed !== null && cmpVersion(parseVersion(r.introduced, 'plain'), parseVersion(r.fixed, 'plain')) >= 0) return false;
      if (JSON.stringify(r.introducedV) !== JSON.stringify(r.introduced === null ? null : parseVersion(r.introduced, 'plain'))) return false;
      if (JSON.stringify(r.fixedV) !== JSON.stringify(r.fixed === null ? null : parseVersion(r.fixed, 'plain'))) return false;
    }
    if (!isInt(a.severity) || a.severity < 0 || a.severity > 100) return false;
    if (!isInt(a.likelihood) || a.likelihood < 0 || a.likelihood > 1000) return false;
    if (!isInt(a.published_day) || a.published_day < 0) return false;
    if (a.exploited_day !== null && (!isInt(a.exploited_day) || a.exploited_day < 0)) return false;
  }
  for (const dayKey of Object.keys(st.plans)) {
    const p = st.plans[dayKey];
    if (!/^(0|[1-9][0-9]*)$/.test(dayKey) || !isMap(p) || !exactKeys(p, ['slots', 'upgrades'])) return false;
    if (!isInt(p.slots) || p.slots < 0 || p.slots > 1000 || !Array.isArray(p.upgrades)) return false;
    for (const u of p.upgrades) {
      if (!isMap(u) || !exactKeys(u, ['deployment_id', 'package', 'version'])) return false;
      if (!(u.deployment_id in st.deployments) || !st.releases[u.package] || st.releases[u.package][u.version] === undefined) return false;
    }
  }
  for (const e of st.exposures) {
    if (!isMap(e) || !exactKeys(e, ['deployment_id', 'advisory_id', 'package', 'version', 'opened_day', 'fix_by', 'closed_day'])) return false;
    if (!(e.deployment_id in st.deployments) || !(e.advisory_id in st.advisories)) return false;
    if (e.package !== st.advisories[e.advisory_id].package || parseVersion(e.version, 'plain') === null) return false;
    if (!isInt(e.opened_day) || e.opened_day < 0 || !isInt(e.fix_by) || e.fix_by < e.opened_day) return false;
    if (e.closed_day !== null && (!isInt(e.closed_day) || e.closed_day < e.opened_day)) return false;
  }
  for (const tok of Object.keys(st.used_tokens)) {
    if (!isNonEmptyStr(tok) || st.used_tokens[tok] !== true) return false;
  }
  for (const callerId of Object.keys(st.idempotency)) {
    if (!isNonEmptyStr(callerId) || !isMap(st.idempotency[callerId])) return false;
    for (const key of Object.keys(st.idempotency[callerId])) {
      const rec = st.idempotency[callerId][key];
      if (!isNonEmptyStr(key) || !isMap(rec) || !exactKeys(rec, ['path', 'bodyKey', 'status', 'body'])) return false;
      if (typeof rec.path !== 'string' || typeof rec.bodyKey !== 'string' || !isInt(rec.status)) return false;
    }
  }
  const canonicalPkgIndex = {};
  for (const advId of Object.keys(st.advisories)) {
    const adv = st.advisories[advId];
    if (!canonicalPkgIndex[adv.package]) canonicalPkgIndex[adv.package] = [];
    canonicalPkgIndex[adv.package].push(advId);
  }
  const canonicalKeys = Object.keys(canonicalPkgIndex).sort();
  const providedKeys = Object.keys(st.pkgIndex).sort();
  if (canonicalKeys.length !== providedKeys.length) return false;
  for (let i = 0; i < canonicalKeys.length; i++) {
    if (canonicalKeys[i] !== providedKeys[i]) return false;
    const expected = canonicalPkgIndex[canonicalKeys[i]].slice().sort();
    const actual = st.pkgIndex[canonicalKeys[i]];
    if (!Array.isArray(actual) || actual.length !== expected.length) return false;
    const actualSorted = actual.slice().sort();
    if (new Set(actual).size !== actualSorted.length) return false;
    for (let j = 0; j < expected.length; j++) {
      if (actualSorted[j] !== expected[j]) return false;
    }
  }
  for (const pkg of Object.keys(st.pkgIndex)) {
    if (!NAME_RE.test(pkg) || !Array.isArray(st.pkgIndex[pkg])) return false;
    for (const advId of st.pkgIndex[pkg]) {
      if (!ID_RE.test(advId) || !(advId in st.advisories) || st.advisories[advId].package !== pkg) return false;
    }
  }
  return true;
}

function convertStage1Document(body) {
  if (!isMap(body) || body.fmt !== 'exposure-stage1-v1') return null;
  if (!isMap(body.teams) || !isMap(body.deployments) || !isMap(body.releases) || !isMap(body.advisories) || !isMap(body.plans) || !Array.isArray(body.exposures)) return null;
  if (!isInt(body.highest_day) || body.highest_day < 0) return null;
  if (!isNonEmptyStr(body.feed_token) || !isNonEmptyStr(body.scanner_token) || !isNonEmptyStr(body.ops_token)) return null;
  for (const tid of Object.keys(body.teams)) if (!ID_RE.test(tid) || !isNonEmptyStr(body.teams[tid])) return null;
  for (const did of Object.keys(body.deployments)) {
    const d = body.deployments[did];
    if (!isMap(d) || d.deployment_id !== did || !ID_RE.test(did) || !(d.team_id in body.teams) || !isMap(d.packages)) return null;
    for (const pkg of Object.keys(d.packages)) if (!NAME_RE.test(pkg) || parseVersion(d.packages[pkg], 'plain') === null) return null;
  }
  for (const pkg of Object.keys(body.releases)) {
    if (!NAME_RE.test(pkg) || !isMap(body.releases[pkg])) return null;
    for (const ver of Object.keys(body.releases[pkg])) if (parseVersion(ver, 'plain') === null || !isInt(body.releases[pkg][ver])) return null;
  }
  for (const aid of Object.keys(body.advisories)) {
    const a = body.advisories[aid];
    if (!isMap(a) || a.advisory_id !== aid || !ID_RE.test(aid) || !NAME_RE.test(a.package) || !Array.isArray(a.ranges)) return null;
    for (const r of a.ranges) {
      if (!isMap(r) || (r.introduced !== null && parseVersion(r.introduced, 'plain') === null) || (r.fixed !== null && parseVersion(r.fixed, 'plain') === null)) return null;
    }
  }
  for (const e of body.exposures) {
    if (!isMap(e) || !ID_RE.test(e.deployment_id) || !ID_RE.test(e.advisory_id) || !NAME_RE.test(e.package) || parseVersion(e.version, 'plain') === null) return null;
  }
  const st = freshState();
  st.highest_day = body.highest_day;
  st.feed_token = body.feed_token;
  st.scanner_token = body.scanner_token;
  st.ops_token = body.ops_token;
  st.teams = body.teams;
  st.used_tokens = body.used_tokens || {};
  st.idempotency = body.idempotency || {};
  st.applied_seq = 0;
  for (const pkg of Object.keys(body.releases)) {
    st.releases.plain = st.releases.plain || {};
    st.releases.plain[pkg] = body.releases[pkg];
  }
  for (const id of Object.keys(body.advisories)) {
    const a = body.advisories[id];
    st.advisories[id] = { ...a, ecosystem: 'plain' };
    const key = 'plain|' + a.package;
    if (!st.pkgIndex[key]) st.pkgIndex[key] = new Set();
    st.pkgIndex[key].add(id);
  }
  for (const id of Object.keys(body.deployments)) {
    const d = body.deployments[id];
    st.deployments[id] = { ...d, packages: Object.keys(d.packages || {}).map(pkg => ({ ecosystem: 'plain', package: pkg, version: d.packages[pkg] })) };
  }
  for (const p of Object.keys(body.plans)) {
    st.plans[p] = { slots: body.plans[p].slots, upgrades: body.plans[p].upgrades.map(u => ({ ecosystem: 'plain', ...u })) };
  }
  st.exposures = body.exposures.map(e => ({ ecosystem: 'plain', ...e }));
  st.exposureIndex = {};
  for (let i = 0; i < st.exposures.length; i++) {
    const e = st.exposures[i];
    if (e.closed_day === null) {
      if (!st.exposureIndex[e.deployment_id]) st.exposureIndex[e.deployment_id] = {};
      st.exposureIndex[e.deployment_id][e.advisory_id] = i;
    }
  }
  return st;
}

function convertStage2Document(body) {
  if (!isMap(body) || body.fmt !== FMT) return null;
  if (!isMap(body.teams) || !isMap(body.deployments) || !isMap(body.releases) || !isMap(body.advisories) || !isMap(body.plans) || !Array.isArray(body.exposures)) return null;
  const st = freshState();
  st.highest_day = body.highest_day;
  st.feed_token = body.feed_token;
  st.scanner_token = body.scanner_token;
  st.ops_token = body.ops_token;
  st.teams = body.teams;
  st.used_tokens = body.used_tokens || {};
  st.idempotency = body.idempotency || {};
  st.yanks = body.yanks || {};
  st.freezes = body.freezes || {};
  st.releases = body.releases;
  for (const id of Object.keys(body.advisories)) {
    const a = body.advisories[id];
    st.advisories[id] = { ...a };
    const key = a.ecosystem + '|' + a.package;
    if (!st.pkgIndex[key]) st.pkgIndex[key] = new Set();
    st.pkgIndex[key].add(id);
  }
  st.deployments = body.deployments;
  st.plans = body.plans;
  st.exposures = body.exposures;
  st.exposureIndex = {};
  for (let i = 0; i < st.exposures.length; i++) {
    const e = st.exposures[i];
    if (e.closed_day === null) {
      if (!st.exposureIndex[e.deployment_id]) st.exposureIndex[e.deployment_id] = {};
      st.exposureIndex[e.deployment_id][e.advisory_id] = i;
    }
  }
  return st;
}

function doImport(body) {
  if (isMap(body) && body.fmt === 'exposure-stage1-v1') {
    if (!validateStage1ServiceDocument(body)) return fail('not a service document');
    if (!body.exportHash) return fail('missing export integrity hash');
    const expected = Buffer.from(body.exportHash, 'hex');
    const computed = Buffer.from(computeExportHash(body), 'hex');
    if (expected.length !== computed.length || !crypto.timingSafeEqual(expected, computed)) return fail('export integrity check failed');
    const stage1 = convertStage1Document(body);
    if (!stage1) return fail('not a service document');
    return { status: 204, body: null, replaceState: stage1, replacePersist: true };
  }
  const stage2 = convertStage2Document(body);
  if (stage2) {
    if (!body.exportHash) return fail('missing export integrity hash');
    const expected = Buffer.from(body.exportHash, 'hex');
    const computed = Buffer.from(computeExportHash(body), 'hex');
    if (expected.length !== computed.length || !crypto.timingSafeEqual(expected, computed)) return fail('export integrity check failed');
    return { status: 204, body: null, replaceState: stage2, replacePersist: true };
  }
  if (!validateServiceDocument(body)) return fail('not a service document');
  // Verify export integrity hash
  if (!body.exportHash) return fail('missing export integrity hash');
  const computedHash = computeExportHash(body);
  if (computedHash !== body.exportHash) return fail('export integrity check failed');

  const copy = JSON.parse(JSON.stringify(body));
  copy.applied_seq = 0;
  // Rebuild pkgIndex Sets from the canonical array form
  if (copy.pkgIndex) {
    for (const pkg of Object.keys(copy.pkgIndex)) {
      if (Array.isArray(copy.pkgIndex[pkg])) {
        copy.pkgIndex[pkg] = new Set(copy.pkgIndex[pkg]);
      }
    }
  }
  // Rebuild exposureIndex from exposures array
  copy.exposureIndex = {};
  for (let i = 0; i < copy.exposures.length; i++) {
    const exp = copy.exposures[i];
    if (exp.closed_day === null) {
      if (!copy.exposureIndex[exp.deployment_id]) copy.exposureIndex[exp.deployment_id] = {};
      copy.exposureIndex[exp.deployment_id][exp.advisory_id] = i;
    }
  }
  // Remove the hash from the stored state (it's recomputed on export)
  delete copy.exportHash;
  return { status: 204, body: null, replaceState: copy, replacePersist: true };
}

// ---------- endpoint validators (body stage) ----------

function validateTokens(body) {
  if (!validDay(body)) return fail('bad day');
  if (!checkNoExtra(body, ['team_id','token','day','role'])) return fail('unknown field');
  if (!isNonEmptyStr(body.token)) return fail('bad token');
  let target = null;
  let teamId = null;
  if ('role' in body) {
    if (body.role === 'feed') target = 'feed';
    else if (body.role === 'scanner') target = 'scanner';
    else return fail('bad role');
    if ('team_id' in body) return fail('team_id not allowed with role');
  } else if ('team_id' in body) {
    if (typeof body.team_id !== 'string' || !ID_RE.test(body.team_id)) return fail('bad team_id');
    target = 'team';
    teamId = body.team_id;
  } else {
    return fail('need role or team_id');
  }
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
  if (!checkNoExtra(body, ['ecosystem','package','version','day'])) return fail('unknown field');
  const ecosystem = ecosystemOf(body.ecosystem);
  if (!validEcosystem(ecosystem)) return fail('bad ecosystem');
  if (typeof body.package !== 'string' || !NAME_RE.test(body.package)) return fail('bad package');
  if (typeof body.version !== 'string' || body.version.length > 64 || parseVersion(body.version, ecosystem) === null) return fail('bad version');
  return { parsed: { day: body.day, ecosystem, package: body.package, version: body.version } };
}

function applyReleases(state, p) {
  if (!state.releases[p.ecosystem]) state.releases[p.ecosystem] = {};
  const existing = state.releases[p.ecosystem][p.package];
  const pv = parseVersion(p.version, p.ecosystem);
  if (existing && Object.keys(existing).some(v => cmpVersion(parseVersion(v, p.ecosystem), pv, p.ecosystem) === 0)) {
    return { status: 409, body: err('already_released', 'already released'), persist: true, record: true };
  }
  if (!state.releases[p.ecosystem][p.package]) state.releases[p.ecosystem][p.package] = {};
  state.releases[p.ecosystem][p.package][p.version] = p.day;
  return {
    status: 201,
    body: { release: { ecosystem: p.ecosystem, package: p.package, version: p.version, day: p.day } },
    persist: true,
    record: true,
    advanceDay: p.day
  };
}

function validateAdvisories(body) {
  if (!validDay(body)) return fail('bad day');
  if (!checkNoExtra(body, ['advisory_id','ecosystem','package','ranges','severity','likelihood','day'])) return fail('unknown field');
  if (typeof body.advisory_id !== 'string' || !ID_RE.test(body.advisory_id)) return fail('bad advisory_id');
  const ecosystem = ecosystemOf(body.ecosystem);
  if (!validEcosystem(ecosystem)) return fail('bad ecosystem');
  if (typeof body.package !== 'string' || !NAME_RE.test(body.package)) return fail('bad package');
  if (!Array.isArray(body.ranges) || body.ranges.length < 1 || body.ranges.length > 10) return fail('bad ranges');
  const ranges = [];
  for (const r of body.ranges) {
    if (typeof r !== 'object' || r === null || Array.isArray(r) || !checkNoExtra(r, ['introduced', 'fixed'])) return fail('bad range');
    if (r.introduced !== null && (typeof r.introduced !== 'string' || r.introduced.length > 64 || parseVersion(r.introduced, ecosystem) === null)) return fail('bad introduced');
    if (r.fixed !== null && (typeof r.fixed !== 'string' || r.fixed.length > 64 || parseVersion(r.fixed, ecosystem) === null)) return fail('bad fixed');
    if (r.introduced !== null && r.fixed !== null && cmpVersion(parseVersion(r.introduced, ecosystem), parseVersion(r.fixed, ecosystem), ecosystem) >= 0) return fail('introduced must be older than fixed');
    ranges.push({ introduced: r.introduced, fixed: r.fixed, introducedV: r.introduced === null ? null : parseVersion(r.introduced, ecosystem), fixedV: r.fixed === null ? null : parseVersion(r.fixed, ecosystem) });
  }
  if (!isInt(body.severity) || body.severity < 0 || body.severity > 100) return fail('bad severity');
  if (!isInt(body.likelihood) || body.likelihood < 0 || body.likelihood > 1000) return fail('bad likelihood');
  return { parsed: { day: body.day, advisory_id: body.advisory_id, ecosystem, package: body.package, ranges, severity: body.severity, likelihood: body.likelihood } };
}

function applyAdvisories(state, p) {
  if (state.advisories[p.advisory_id]) {
    return { status: 409, body: err('already_exists', 'advisory exists'), persist: true, record: true };
  }
  const adv = {
    advisory_id: p.advisory_id,
    ecosystem: p.ecosystem,
    package: p.package,
    ranges: p.ranges,
    severity: p.severity,
    likelihood: p.likelihood,
    published_day: p.day,
    exploited_day: null
  };
  state.advisories[p.advisory_id] = adv;
  const indexKey = p.ecosystem + '|' + p.package;
  if (!state.pkgIndex[indexKey]) state.pkgIndex[indexKey] = new Set();
  state.pkgIndex[indexKey].add(p.advisory_id);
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
  const packages = [];
  const seen = new Set();
  for (const item of body.packages) {
    if (typeof item !== 'object' || item === null || Array.isArray(item) || !checkNoExtra(item, ['ecosystem','package','version'])) return fail('bad package entry');
    const ecosystem = ecosystemOf(item.ecosystem);
    if (!validEcosystem(ecosystem)) return fail('bad ecosystem');
    if (typeof item.package !== 'string' || !NAME_RE.test(item.package)) return fail('bad package');
    if (typeof item.version !== 'string' || item.version.length > 64 || parseVersion(item.version, ecosystem) === null) return fail('bad version');
    const key = ecosystem + '|' + item.package;
    if (seen.has(key)) return fail('duplicate package');
    seen.add(key);
    packages.push({ ecosystem, package: item.package, version: item.version });
  }
  return { parsed: { day: body.day, packages } };
}

function applyScan(state, dep, p) {
  for (const pkg of p.packages) {
    const releases = state.releases[pkg.ecosystem] && state.releases[pkg.ecosystem][pkg.package];
    const found = releases && Object.keys(releases).some(v => cmpVersion(parseVersion(v, pkg.ecosystem), parseVersion(pkg.version, pkg.ecosystem), pkg.ecosystem) === 0);
    if (!found) return { status: 409, body: err('unknown_release', 'not released'), persist: true, record: true };
  }
  onScan(state, dep, p.packages, p.day);
  return { status: 200, body: { deployment: deploymentView(dep) }, persist: true, record: true, advanceDay: p.day };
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

function validateYanks(body) {
  if (!validDay(body)) return fail('bad day');
  if (!checkNoExtra(body, ['ecosystem','package','version','day'])) return fail('unknown field');
  const ecosystem = ecosystemOf(body.ecosystem);
  if (!validEcosystem(ecosystem)) return fail('bad ecosystem');
  if (typeof body.package !== 'string' || !NAME_RE.test(body.package)) return fail('bad package');
  if (typeof body.version !== 'string' || body.version.length > 64 || parseVersion(body.version, ecosystem) === null) return fail('bad version');
  return { parsed: { day: body.day, ecosystem, package: body.package, version: body.version } };
}

function applyYanks(state, p) {
  const releases = state.releases[p.ecosystem] && state.releases[p.ecosystem][p.package];
  const pv = parseVersion(p.version, p.ecosystem);
  let original = null;
  if (releases) for (const text of Object.keys(releases)) if (cmpVersion(parseVersion(text, p.ecosystem), pv, p.ecosystem) === 0) { original = text; break; }
  if (!original) return { status: 409, body: err('unknown_release', 'not released'), persist: true, record: true };
  const key = p.ecosystem + '|' + p.package;
  if (!state.yanks[key]) state.yanks[key] = [];
  if (state.yanks[key].some(y => cmpVersion(y.v, pv, p.ecosystem) === 0)) return { status: 409, body: err('already_yanked', 'already yanked'), persist: true, record: true };
  state.yanks[key].push({ v: pv, version: original, day: p.day });
  return { status: 200, body: { yank: { ecosystem: p.ecosystem, package: p.package, version: original, day: p.day } }, persist: true, record: true, advanceDay: p.day };
}

function validateFreezes(body) {
  if (!validDay(body)) return fail('bad day');
  if (!checkNoExtra(body, ['deployment_id','from','until','day'])) return fail('unknown field');
  if (typeof body.deployment_id !== 'string' || !ID_RE.test(body.deployment_id)) return fail('bad deployment_id');
  if (!isInt(body.from) || body.from < body.day || !isInt(body.until) || body.until < body.from) return fail('bad freeze bounds');
  return { parsed: { day: body.day, deployment_id: body.deployment_id, from: body.from, until: body.until } };
}

function applyFreezes(state, p) {
  if (!state.deployments[p.deployment_id]) return { status: 404, body: err('not_found', 'unknown deployment'), persist: true, record: true };
  if (!state.freezes[p.deployment_id]) state.freezes[p.deployment_id] = [];
  state.freezes[p.deployment_id].push({ from: p.from, until: p.until, day: p.day });
  return { status: 201, body: { freeze: { deployment_id: p.deployment_id, from: p.from, until: p.until, day: p.day } }, persist: true, record: true, advanceDay: p.day };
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
  let ecosystemFilter = null;
  if (query.ecosystem !== undefined) {
    if (!validEcosystem(query.ecosystem)) return fail('bad ecosystem');
    ecosystemFilter = query.ecosystem;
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
    if (ecosystemFilter !== null && e.ecosystem !== ecosystemFilter) continue;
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

// Compute canonical hash of export document for integrity verification
function computeExportHash(st) {
  // Create canonical representation excluding runtime-only fields and hash itself
  function cloneForHash(obj) {
    if (obj === null || typeof obj !== 'object') return obj;
    if (obj instanceof Set) return Array.from(obj).sort();
    if (Array.isArray(obj)) return obj.map(cloneForHash);
    const cloned = {};
    for (const k of Object.keys(obj).sort()) {
      // Skip runtime-only indexes and the hash field itself
      if (k === 'exposureIndex' || k === 'exportHash') continue;
      cloned[k] = cloneForHash(obj[k]);
    }
    return cloned;
  }
  const canonical = cloneForHash(st);
  return crypto.createHash('sha256').update(JSON.stringify(canonical)).digest('hex');
}

function serializeStateForExport(state) {
  // Deep clone with Sets converted to arrays, excluding runtime-only fields
  function cloneWithSets(obj) {
    if (obj === null || typeof obj !== 'object') return obj;
    if (obj instanceof Set) return Array.from(obj);
    if (Array.isArray(obj)) return obj.map(cloneWithSets);
    const cloned = {};
    for (const k of Object.keys(obj)) {
      // Skip runtime-only indexes
      if (k === 'exposureIndex') continue;
      cloned[k] = cloneWithSets(obj[k]);
    }
    return cloned;
  }
  const exported = cloneWithSets(state);
  // Add integrity hash computed from the exported form
  exported.exportHash = computeExportHash(exported);
  return exported;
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
  validateYanks,
  applyYanks,
  validateFreezes,
  applyFreezes,
  handleExposures,
  handleSummary,
  deploymentView,
  advisoryView,
  serializeStateForExport
};
