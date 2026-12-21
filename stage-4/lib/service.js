'use strict';

const crypto = require('crypto');
const { parseVersion: parseVersionUncached, cmpVersion, versionInRange, NAME_RE, ID_RE, validEcosystem, ecosystemOf } = require('./versions');

const parsedVersions = new Map();
function parseVersion(text, ecosystem) {
  if (typeof text !== 'string') return parseVersionUncached(text, ecosystem);
  const key = ecosystemOf(ecosystem) + '|' + text;
  if (parsedVersions.has(key)) return parsedVersions.get(key);
  const parsed = parseVersionUncached(text, ecosystem);
  if (parsedVersions.size >= 10000) parsedVersions.clear();
  parsedVersions.set(key, parsed);
  return parsed;
}

const FMT = 'exposure-stage4-v1';
const STAGE3_FMT = 'exposure-stage3-v1';
const STAGE2_FMT = 'exposure-stage2-v1';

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
    acceptances: [],
    used_tokens: {},
    idempotency: {},
    applied_seq: 0,
    pkgIndex: {},
    releaseRequires: {},
    history: [],
    initial: null,
    as_of_min: 0,
    known_min: 0,
    scan_min: 0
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

function fixByFor(exp, adv) {
  return exp.opened_day + tier(adv.severity);
}

function acceptedUntil(state, exp, day) {
  let until = null;
  for (const a of state.acceptances || []) {
    if (a.deployment_id === exp.deployment_id && a.advisory_id === exp.advisory_id &&
        a.from <= day && day <= a.until && (until === null || a.until > until)) {
      until = a.until;
    }
  }
  return until;
}

function weightOf(state, exp, dep, adv, d) {
  if (acceptedUntil(state, exp, d) !== null) return 0;
  const exploited = adv.exploited_day !== null && adv.exploited_day <= d;
  const overdue = d > fixByFor(exp, adv);
  return dep.criticality * adv.severity * (exploited ? 10 : 1) * (overdue ? 5 : 1);
}

function exposureView(state, exp, asOf) {
  const adv = state.advisories[exp.advisory_id];
  const dep = state.deployments[exp.deployment_id];
  const day = asOf === undefined ? state.highest_day : asOf;
  const via = dep ? topLevelAndVia(state, dep).viaFor({ ecosystem: exp.ecosystem, package: exp.package }) : [];
  const accepted = acceptedUntil(state, exp, day);
  const fixBy = fixByFor(exp, adv);
  return {
    deployment_id: exp.deployment_id,
    advisory_id: exp.advisory_id,
    ecosystem: exp.ecosystem,
    package: exp.package,
    version: exp.version,
    opened_day: exp.opened_day,
    fix_by: fixBy,
    exploited: adv.exploited_day !== null && adv.exploited_day <= day,
    overdue: accepted === null && day > fixBy,
    accepted_until: accepted,
    via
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
    exploited_day: adv.exploited_day,
    amended_day: adv.amended_day === undefined ? null : adv.amended_day,
    withdrawn_day: adv.withdrawn_day === undefined ? null : adv.withdrawn_day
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

function handleDeployment(state, caller, depId, asOfValue) {
  const check = validateAsOf(state, asOfValue);
  if (check.fail) return check;
  const st = check.value === undefined ? state : historicalState(state, check.value, undefined, depId);
  const dep = st.deployments[depId];
  if (!dep) return { status: 404, body: err('not_found', 'unknown deployment') };
  if (caller.kind === 'team' && dep.team_id !== caller.team_id) return { status: 404, body: err('not_found', 'unknown deployment') };
  return { status: 200, body: { deployment: deploymentView(dep) } };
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
  if (adv.withdrawn_day !== undefined && adv.withdrawn_day !== null) return null;
  const entry = packages.find((p) => p.ecosystem === adv.ecosystem && p.package === adv.package);
  if (!entry) return null;
  const pv = parseVersion(entry.version, adv.ecosystem);
  for (const r of adv.ranges) {
    if (inRangeParsed(r, pv, adv.ecosystem)) return entry.version;
  }
  return null;
}

function releaseKey(ecosystem, pkg, version) {
  return ecosystem + '|' + pkg + '|' + version;
}

function requiresOf(state, ecosystem, pkg, version) {
  return releasedRequirement(state, ecosystem, pkg, version);
}

function releasedRequirement(state, ecosystem, pkg, version) {
  let releasedVersion = version;
  const releases = state.releases[ecosystem] && state.releases[ecosystem][pkg];
  if (releases && !releases[version]) {
    const pv = parseVersion(version, ecosystem);
    const original = Object.keys(releases).find(v => cmpVersion(parseVersion(v, ecosystem), pv, ecosystem) === 0);
    if (original !== undefined) releasedVersion = original;
  }
  const all = state.releaseRequires[releaseKey(ecosystem, pkg, releasedVersion)];
  if (!all) return [];
  return all.map(req => ({ package: req.package, range: { introduced: req.range.introduced, fixed: req.range.fixed } }));
}

function requirementHolds(req, packages, ecosystem) {
  const entry = packages.find(p => p.ecosystem === ecosystem && p.package === req.package);
  if (!entry) return false;
  const pv = parseVersion(entry.version, ecosystem);
  if (req.range.introduced !== null && cmpVersion(pv, parseVersion(req.range.introduced, ecosystem), ecosystem) < 0) return false;
  if (req.range.fixed !== null && cmpVersion(pv, parseVersion(req.range.fixed, ecosystem), ecosystem) >= 0) return false;
  return true;
}

function packageOrder(a, b) {
  return a.ecosystem === b.ecosystem ? (a.package < b.package ? -1 : a.package > b.package ? 1 : 0) : (a.ecosystem < b.ecosystem ? -1 : 1);
}

function topLevelAndVia(state, dep) {
  const packages = dep.packages.slice().sort(packageOrder);
  const byKey = new Map(packages.map(p => [p.ecosystem + '|' + p.package, p]));
  const requiredBy = new Set();
  const edges = new Map();
  for (const p of packages) {
    const reqs = releasedRequirement(state, p.ecosystem, p.package, p.version);
    edges.set(p.ecosystem + '|' + p.package, reqs);
    for (const req of reqs) {
      const key = p.ecosystem + '|' + req.package;
      if (byKey.has(key)) requiredBy.add(key);
    }
  }
  const tops = packages.filter(p => !requiredBy.has(p.ecosystem + '|' + p.package));
  const viaFor = (target) => {
    const out = [];
    for (const top of tops) {
      const seen = new Set([top.ecosystem + '|' + top.package]);
      const queue = [top.ecosystem + '|' + top.package];
      let reached = top.ecosystem === target.ecosystem && top.package === target.package;
      while (queue.length) {
        const cur = queue.shift();
        const owner = byKey.get(cur);
        if (!owner) continue;
        for (const req of edges.get(cur) || []) {
          const key = owner.ecosystem + '|' + req.package;
          if (!byKey.has(key) || seen.has(key)) continue;
          seen.add(key);
          queue.push(key);
          if (req.package === target.package && owner.ecosystem === target.ecosystem) reached = true;
        }
      }
      if (reached) out.push(top.package);
    }
    return out;
  };
  return { topLevel: tops.map(p => p.package), viaFor };
}

// Events that change what runs (or what is published) update the exposure set.
function onScan(state, dep, newPackages, day) {
  const oldPackages = dep.packages;
  dep.packages = newPackages;
  dep.last_scan_day = dep.last_scan_day === null ? day : Math.max(dep.last_scan_day, day);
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

function orderedHistory(state, known) {
  let events = (state.history || []).slice();
  if (known !== undefined) {
    const cutoff = events.findIndex(e => e.day > known);
    if (cutoff !== -1) events = events.slice(0, cutoff);
  }
  return events.map((event, index) => ({ event, index })).sort((a, b) =>
    a.event.day - b.event.day || a.index - b.index
  ).map(x => x.event);
}

function applyHistoricalEvent(state, event) {
  if (event.name === 'tokens') applyTokens(state, event.parsed);
  else if (event.name === 'releases') applyReleases(state, event.parsed);
  else if (event.name === 'advisories') applyAdvisories(state, event.parsed);
  else if (event.name === 'amendments') applyAmendment(state, event.advId, event.parsed);
  else if (event.name === 'withdrawal') applyWithdrawal(state, event.advId, event.parsed);
  else if (event.name === 'exploited') applyExploited(state, event.advId, event.parsed);
  else if (event.name === 'acceptances') {
    if (event.status === 201) {
      const p = event.parsed;
      state.acceptances.push({ deployment_id: p.deployment_id, advisory_id: p.advisory_id, from: p.from, until: p.until });
    } else if (event.status === undefined) {
      applyAcceptance(state, event.parsed);
    }
  }
  else if (event.name === 'scans') {
    // History contains refused writes too. Replay only accepted scans, and do
    // not reapply release chronology: a late scan can precede its release's day.
    if (event.status === undefined || event.status === 200) {
      applyScan(state, state.deployments[event.depId], event.parsed, true);
    }
  }
  else if (event.name === 'changes') applyChanges(state, state.deployments[event.depId], event.parsed);
  else if (event.name === 'plans') applyPlans(state, event.parsed);
  else if (event.name === 'yanks') applyYanks(state, event.parsed);
  else if (event.name === 'freezes') applyFreezes(state, event.parsed);
  if (event.parsed && event.parsed.day > state.highest_day) state.highest_day = event.parsed.day;
}

const historicalCache = new WeakMap();

function historicalState(state, asOf, known, onlyDeployment) {
  if (!state.initial) return state;
  let cache = historicalCache.get(state);
  if (!cache) {
    cache = new Map();
    historicalCache.set(state, cache);
  }
  const cacheKey = state.history.length + '|' + asOf + '|' + known + '|' + onlyDeployment;
  if (cache.has(cacheKey)) return cache.get(cacheKey);
  const st = JSON.parse(JSON.stringify(state.initial));
  st.fmt = FMT;
  if (onlyDeployment !== undefined) {
    st.deployments = { [onlyDeployment]: st.deployments[onlyDeployment] };
  }
  st.acceptances = [];
  st.exposureIndex = {};
  st.releaseRequires = {};
  st.history = [];
  st.initial = null;
  st.as_of_min = 0;
  st.known_min = 0;
  st.scan_min = 0;
  const events = orderedHistory(state, known);
  for (const event of events) {
    const effectiveDay = event.name === 'exploited' && event.parsed.since !== undefined ? event.parsed.since : event.day;
    if (effectiveDay <= asOf && !['plans', 'yanks', 'freezes'].includes(event.name) &&
        (onlyDeployment === undefined || !['scans', 'changes'].includes(event.name) || event.depId === onlyDeployment)) {
      applyHistoricalEvent(st, event);
    }
  }
  st.highest_day = asOf;
  if (cache.size >= 256) cache.delete(cache.keys().next().value);
  cache.set(cacheKey, st);
  return st;
}

function recalculateCurrent(state) {
  if (!state.initial) return;
  const last = state.history && state.history[state.history.length - 1];
  if (last && last.name === 'scans' && last.status === 200 && last.day < state.highest_day &&
      state.deployments[last.depId]) {
    // A late scan changes only its deployment. Replaying every scan and every
    // advisory against the whole fleet made each late scan increasingly slow.
    const current = historicalState(state, state.highest_day, undefined, last.depId);
    state.deployments[last.depId] = JSON.parse(JSON.stringify(current.deployments[last.depId]));
    const replacement = current.exposures.map(e => JSON.parse(JSON.stringify(e)));
    state.exposures = state.exposures.filter(e => e.deployment_id !== last.depId).concat(replacement);
    state.exposureIndex = {};
    for (let i = 0; i < state.exposures.length; i++) {
      const exp = state.exposures[i];
      if (exp.closed_day !== null) continue;
      if (!state.exposureIndex[exp.deployment_id]) state.exposureIndex[exp.deployment_id] = {};
      state.exposureIndex[exp.deployment_id][exp.advisory_id] = i;
    }
    return;
  }
  const current = historicalState(state, state.highest_day);
  for (const key of ['teams', 'deployments', 'releases', 'advisories',
    'exposures', 'acceptances', 'used_tokens', 'pkgIndex', 'releaseRequires']) {
    state[key] = JSON.parse(JSON.stringify(current[key]));
  }
  state.exposureIndex = JSON.parse(JSON.stringify(current.exposureIndex));
}

function validateAsOf(state, value) {
  if (value === undefined) return { value: undefined };
  if (typeof value !== 'string' || !/^(0|[1-9][0-9]*)$/.test(value)) return fail('bad as_of');
  const day = parseInt(value, 10);
  if (day > state.highest_day || day < (state.as_of_min || 0)) return fail('bad as_of');
  return { value: day };
}

function validateKnown(state, asOf, value) {
  if (value === undefined) return { value: undefined };
  if (asOf === undefined || typeof value !== 'string' || !/^(0|[1-9][0-9]*)$/.test(value)) return fail('bad known');
  const day = parseInt(value, 10);
  if (day < asOf || day > state.highest_day || day < (state.known_min || 0)) return fail('bad known');
  return { value: day };
}

// ---------- plan selection ----------

function slotKeyFor(up, ecosystem) {
  return ecosystem === 'plain' ? 'plain|' + up.deployment_id + '|' + ecosystem + '|' + up.package : 'shared|' + ecosystem + '|' + up.package + '|' + up.version;
}

function compatibleUpgrades(state, dep, upgrades) {
  const depUpgrades = upgrades.filter(u => u.deployment_id === dep.deployment_id);
  const upgraded = new Set(depUpgrades.map(u => u.ecosystem + '|' + u.package));
  const packages = dep.packages.map(p => {
    const u = depUpgrades.find(x => x.ecosystem === p.ecosystem && x.package === p.package);
    return u ? { ecosystem: p.ecosystem, package: p.package, version: u.version } : p;
  });
  for (const p of packages) {
    const ownerUp = upgraded.has(p.ecosystem + '|' + p.package);
    const reqs = releasedRequirement(state, p.ecosystem, p.package, p.version);
    for (const req of reqs) {
      const targetUp = upgraded.has(p.ecosystem + '|' + req.package);
      if ((ownerUp || targetUp) && !requirementHolds(req, packages, p.ecosystem)) return false;
    }
  }
  return true;
}

function planSlotKeys(upgrades) {
  return new Set(upgrades.map(u => slotKeyFor(u, u.ecosystem)));
}

function findClosingBundle(state, dep, exp, current, slots, cache) {
  const adv = state.advisories[exp.advisory_id];
  const running = dep.packages.find(p => p.ecosystem === adv.ecosystem && p.package === adv.package);
  if (!running) return null;
  const planned = current.filter(u => u.deployment_id === dep.deployment_id);
  const bundleKey = dep.deployment_id + '|' + exp.advisory_id + '|' + stableStringify(planned);
  if (cache && cache.bundles.has(bundleKey)) {
    const cached = cache.bundles.get(bundleKey);
    if (!cached || planSlotKeys(current.concat(cached)).size <= slots) return cached;
  }
  const choicesByPackage = new Map();
  function addChoice(p) {
    const key = p.ecosystem + '|' + p.package;
    if (choicesByPackage.has(key) || planned.some(u => u.ecosystem === p.ecosystem && u.package === p.package)) return;
    const packageKey = key + '|' + p.version;
    let versions = cache && cache.versions.get(packageKey);
    if (!versions) {
      versions = [];
      const releases = state.releases[p.ecosystem] && state.releases[p.ecosystem][p.package];
      if (releases) {
        const pv = parseVersion(p.version, p.ecosystem);
        const yanks = state.yanks[key] || [];
        for (const text of Object.keys(releases)) {
          const vv = parseVersion(text, p.ecosystem);
          if (!vv || cmpVersion(vv, pv, p.ecosystem) <= 0) continue;
          if (yanks.some(y => cmpVersion(vv, y.v, p.ecosystem) === 0)) continue;
          versions.push(text);
        }
        versions.sort((a, b) => cmpVersion(parseVersion(a, p.ecosystem), parseVersion(b, p.ecosystem), p.ecosystem));
      }
      if (cache) cache.versions.set(packageKey, versions);
    }
    if (versions.length) choicesByPackage.set(key, { ecosystem: p.ecosystem, package: p.package, versions });
  }
  const directPackage = dep.packages.find(p => p.ecosystem === adv.ecosystem && p.package === adv.package);
  if (directPackage) addChoice(directPackage);
  const directChoice = choicesByPackage.get(adv.ecosystem + '|' + adv.package);
  if (directChoice) {
    const planDay = cache && cache.day !== undefined ? cache.day : state.highest_day;
    const packageKey = dep.deployment_id + '|' + adv.ecosystem + '|' + adv.package;
    const packageExposures = cache && cache.exposuresByPackage ?
      (cache.exposuresByPackage.get(packageKey) || []) :
      state.exposures.filter(other => other.deployment_id === dep.deployment_id && other.ecosystem === adv.ecosystem && other.package === adv.package);
    const weightedExposures = [];
    for (const other of packageExposures) {
      if (other.closed_day !== null || acceptedUntil(state, other, planDay) !== null) continue;
      const otherAdv = state.advisories[other.advisory_id];
      const exploited = otherAdv.exploited_day !== null && otherAdv.exploited_day <= planDay;
      const overdue = planDay > fixByFor(other, otherAdv);
      weightedExposures.push({ adv: otherAdv, weight: dep.criticality * otherAdv.severity * (exploited ? 10 : 1) * (overdue ? 5 : 1) });
    }
    let bestDirect = null;
    let bestValue = -1;
    for (const version of directChoice.versions) {
      const vv = parseVersion(version, adv.ecosystem);
      if (adv.ranges.some(r => inRangeParsed(r, vv, adv.ecosystem))) continue;
      const direct = [{ deployment_id: dep.deployment_id, ecosystem: adv.ecosystem, package: adv.package, version }];
      if (planSlotKeys(current.concat(direct)).size > slots || !compatibleUpgrades(state, dep, planned.concat(direct))) continue;
      // Among otherwise equivalent one-upgrade fixes, close the greatest
      // current risk on this package rather than blindly taking the oldest.
      let value = 0;
      for (const other of weightedExposures) {
        if (!other.adv.ranges.some(r => inRangeParsed(r, vv, adv.ecosystem))) value += other.weight;
      }
      if (value > bestValue) {
        bestValue = value;
        bestDirect = direct;
      }
    }
    if (bestDirect) {
      if (cache) cache.bundles.set(bundleKey, bestDirect);
      return bestDirect;
    }
  }
  for (const p of dep.packages) addChoice(p);
  const plannedPackages = new Set(planned.map(u => u.ecosystem + '|' + u.package));
  const seenStates = new Set();
  let remaining = cache ? Math.min(64, cache.work) : 64;
  const initialWork = remaining;
  let best = null;

  // Upgrade only packages that close the exposure or repair a requirement
  // broken by an upgrade. Considering every stationary package made this walk
  // exponential in the deployment size without finding any smaller bundle.
  function walk(selected) {
    if (remaining-- <= 0 || (best && selected.length >= best.length)) return;
    if (planSlotKeys(current.concat(selected)).size > slots) return;
    const stateKey = stableStringify(selected.slice().sort((a, b) =>
      packageOrder(a, b) || (a.version < b.version ? -1 : a.version > b.version ? 1 : 0)));
    if (seenStates.has(stateKey)) return;
    seenStates.add(stateKey);
    const upgrades = planned.concat(selected);
    const upgraded = new Set(upgrades.map(u => u.ecosystem + '|' + u.package));
    const resultPackages = dep.packages.map(p => {
      const u = upgrades.find(x => x.ecosystem === p.ecosystem && x.package === p.package);
      return u ? { ecosystem: p.ecosystem, package: p.package, version: u.version } : p;
    });
    const target = resultPackages.find(p => p.ecosystem === adv.ecosystem && p.package === adv.package);
    if (!target) return;
    const tv = parseVersion(target.version, adv.ecosystem);
    const targetKey = adv.ecosystem + '|' + adv.package;
    if (adv.ranges.some(r => inRangeParsed(r, tv, adv.ecosystem))) {
      const choice = choicesByPackage.get(targetKey);
      if (!choice) return;
      for (const version of choice.versions) {
        const vv = parseVersion(version, adv.ecosystem);
        if (adv.ranges.some(r => inRangeParsed(r, vv, adv.ecosystem))) continue;
        walk(selected.filter(u => u.ecosystem + '|' + u.package !== targetKey).concat({
          deployment_id: dep.deployment_id, ecosystem: adv.ecosystem, package: adv.package, version
        }));
      }
      return;
    }
    for (const p of resultPackages) {
      const ownerKey = p.ecosystem + '|' + p.package;
      const ownerUp = upgraded.has(ownerKey);
      const reqs = releasedRequirement(state, p.ecosystem, p.package, p.version);
      for (const req of reqs) {
        const reqKey = p.ecosystem + '|' + req.package;
        if ((!ownerUp && !upgraded.has(reqKey)) || requirementHolds(req, resultPackages, p.ecosystem)) continue;
        for (const key of [ownerKey, reqKey]) {
          if (plannedPackages.has(key)) continue;
          const choice = choicesByPackage.get(key);
          if (!choice) continue;
          for (const version of choice.versions) {
            // A required-package upgrade outside the broken range cannot repair
            // this requirement. Prune it before spending the bounded walk's
            // budget; the owner-upgrade branch still explores changing the
            // requirement itself when that is the smaller compatible bundle.
            if (key === reqKey && !requirementHolds(req, [{ ecosystem: p.ecosystem, package: req.package, version }], p.ecosystem)) continue;
            walk(selected.filter(u => u.ecosystem + '|' + u.package !== key).concat({
              deployment_id: dep.deployment_id, ecosystem: choice.ecosystem, package: choice.package, version
            }));
          }
        }
        return;
      }
    }
    best = selected.slice();
  }
  walk([]);
  if (cache) {
    cache.work = Math.max(0, cache.work - (initialWork - Math.max(remaining, 0)));
    cache.bundles.set(bundleKey, best);
  }
  return best;
}

function computePlan(state, day, slots) {
  const cache = { versions: new Map(), bundles: new Map(), work: 2048, day, exposuresByPackage: new Map() };
  const candidates = [];
  const openExposures = [];
  for (const depId of Object.keys(state.exposureIndex)) {
    for (const advisoryId of Object.keys(state.exposureIndex[depId])) {
      const exp = state.exposures[state.exposureIndex[depId][advisoryId]];
      if (exp && exp.closed_day === null) openExposures.push(exp);
    }
  }
  for (const exp of openExposures) {
    const packageKey = exp.deployment_id + '|' + exp.ecosystem + '|' + exp.package;
    if (!cache.exposuresByPackage.has(packageKey)) cache.exposuresByPackage.set(packageKey, []);
    cache.exposuresByPackage.get(packageKey).push(exp);
    const dep = state.deployments[exp.deployment_id];
    if (!dep || !dep.windows.includes(((day % 7) + 7) % 7)) continue;
    if ((state.freezes[exp.deployment_id] || []).some(f => f.from <= day && day <= f.until)) continue;
    if (acceptedUntil(state, exp, day) !== null) continue;
    const adv = state.advisories[exp.advisory_id];
    const running = dep.packages.find(p => p.ecosystem === adv.ecosystem && p.package === adv.package);
    if (!running) continue;
    const releases = state.releases[adv.ecosystem] && state.releases[adv.ecosystem][adv.package];
    if (!releases) continue;
    const versionKey = adv.ecosystem + '|' + adv.package + '|' + running.version;
    let versions = cache.versions.get(versionKey);
    if (!versions) {
      versions = [];
      const runningVersion = parseVersion(running.version, adv.ecosystem);
      const yanks = state.yanks[adv.ecosystem + '|' + adv.package] || [];
      for (const text of Object.keys(releases)) {
        const pv = parseVersion(text, adv.ecosystem);
        if (!pv || cmpVersion(pv, runningVersion, adv.ecosystem) <= 0) continue;
        if (yanks.some(y => cmpVersion(pv, y.v, adv.ecosystem) === 0)) continue;
        versions.push(text);
      }
      versions.sort((a, b) => cmpVersion(parseVersion(a, adv.ecosystem), parseVersion(b, adv.ecosystem), adv.ecosystem));
      cache.versions.set(versionKey, versions);
    }
    const options = versions.filter(text => {
      const pv = parseVersion(text, adv.ecosystem);
      return !adv.ranges.some(r => inRangeParsed(r, pv, adv.ecosystem));
    });
    if (options.length) candidates.push({ exp, dep, adv, weight: weightOf(state, exp, dep, adv, day) });
  }
  candidates.sort((a, b) => b.weight - a.weight || (a.exp.deployment_id < b.exp.deployment_id ? -1 : a.exp.deployment_id > b.exp.deployment_id ? 1 : 0) || (a.exp.advisory_id < b.exp.advisory_id ? -1 : a.exp.advisory_id > b.exp.advisory_id ? 1 : 0));
  const packageCandidates = [];
  const candidatePackages = new Set();
  for (const candidate of candidates) {
    const key = candidate.exp.deployment_id + '|' + candidate.exp.ecosystem + '|' + candidate.exp.package;
    if (candidatePackages.has(key)) continue;
    candidatePackages.add(key);
    packageCandidates.push(candidate);
  }
  const upgrades = [];
  const seen = new Set();
  let progress = true;
  while (progress && (planSlotKeys(upgrades).size < slots || upgrades.some(u => u.ecosystem !== 'plain'))) {
    progress = false;
    for (const c of packageCandidates) {
      const key = c.exp.deployment_id + '|' + c.exp.ecosystem + '|' + c.exp.package;
      if (seen.has(key)) continue;
      const bundle = findClosingBundle(state, c.dep, c.exp, upgrades, slots, cache);
      if (!bundle) continue;
      let added = false;
      for (const u of bundle) {
        const k = u.deployment_id + '|' + u.ecosystem + '|' + u.package;
        if (!seen.has(k)) { upgrades.push(u); seen.add(k); added = true; }
      }
      if (!added) { seen.add(key); continue; }
      progress = true;
      break;
    }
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
  st.initial = JSON.parse(JSON.stringify(st));
  st.initial.history = [];
  st.initial.initial = null;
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
  if (!isMap(body) || body.fmt !== STAGE2_FMT) return null;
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
  st.as_of_min = st.highest_day;
  return st;
}

function validateStage3Document(body) {
  if (!isMap(body) || (body.fmt !== FMT && body.fmt !== STAGE3_FMT)) return false;
  for (const k of ['applied_seq','highest_day','feed_token','scanner_token','ops_token']) {
    if (!(k in body)) return false;
  }
  for (const k of ['teams','deployments','advisories','plans','used_tokens','idempotency','pkgIndex','releaseRequires']) {
    if (!isMap(body[k])) return false;
  }
  if (!Array.isArray(body.history)) return false;
  if (!Array.isArray(body.releases)) return false;
  if (!Array.isArray(body.exposures)) return false;
  if (!isInt(body.highest_day) || body.highest_day < 0) return false;
  return true;
}

function validExportHash(body) {
  if (typeof body.exportHash !== 'string' || !/^[0-9a-f]{64}$/.test(body.exportHash)) return false;
  const expected = Buffer.from(body.exportHash, 'hex');
  const computed = Buffer.from(computeExportHash(body), 'hex');
  return crypto.timingSafeEqual(expected, computed);
}

function doImport(body) {
  if (isMap(body) && body.fmt === 'exposure-stage1-v1' && !validExportHash(body)) {
    return fail('export integrity check failed');
  }
  const stage1 = convertStage1Document(body);
  if (stage1) return { status: 204, body: null, replaceState: stage1, replacePersist: true };
  const stage2 = convertStage2Document(body);
  if (stage2) {
    if (!validExportHash(body)) return fail('export integrity check failed');
    return { status: 204, body: null, replaceState: stage2, replacePersist: true };
  }
  if (!validateStage3Document(body)) return fail('not a service document');
  if (!body.exportHash) return fail('missing export integrity hash');
  const computedHash = computeExportHash(body);
  if (computedHash !== body.exportHash) return fail('export integrity check failed');
  const copy = JSON.parse(JSON.stringify(body));
  const importedStage3 = body.fmt === STAGE3_FMT;
  copy.applied_seq = 0;
  copy.fmt = FMT;
  copy.acceptances = copy.acceptances || [];
  copy.as_of_min = copy.as_of_min || 0;
  copy.known_min = importedStage3 ? copy.highest_day : (copy.known_min || 0);
  copy.scan_min = importedStage3 ? copy.highest_day : (copy.scan_min || 0);
  const releaseMap = {};
  copy.releaseRequires = copy.releaseRequires || {};
  for (const rel of copy.releases) {
    if (!isMap(rel) || !validEcosystem(rel.ecosystem) || typeof rel.package !== 'string' || !NAME_RE.test(rel.package) || typeof rel.version !== 'string' || parseVersion(rel.version, rel.ecosystem) === null || !isInt(rel.day)) return fail('bad release in document');
    if (!releaseMap[rel.ecosystem]) releaseMap[rel.ecosystem] = {};
    if (!releaseMap[rel.ecosystem][rel.package]) releaseMap[rel.ecosystem][rel.package] = {};
    releaseMap[rel.ecosystem][rel.package][rel.version] = rel.day;
    const reqs = Array.isArray(rel.requires) ? rel.requires : [];
    copy.releaseRequires[releaseKey(rel.ecosystem, rel.package, rel.version)] = reqs;
  }
  copy.releases = releaseMap;
  copy.initial = copy.initial || null;
  for (const pkg of Object.keys(copy.pkgIndex)) {
    if (Array.isArray(copy.pkgIndex[pkg])) copy.pkgIndex[pkg] = new Set(copy.pkgIndex[pkg]);
  }
  copy.exposureIndex = {};
  for (let i = 0; i < copy.exposures.length; i++) {
    const exp = copy.exposures[i];
    if (exp.closed_day === null) {
      if (!copy.exposureIndex[exp.deployment_id]) copy.exposureIndex[exp.deployment_id] = {};
      copy.exposureIndex[exp.deployment_id][exp.advisory_id] = i;
    }
  }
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
  if (!checkNoExtra(body, ['ecosystem','package','version','day','requires'])) return fail('unknown field');
  const ecosystem = ecosystemOf(body.ecosystem);
  if (!validEcosystem(ecosystem)) return fail('bad ecosystem');
  if (typeof body.package !== 'string' || !NAME_RE.test(body.package)) return fail('bad package');
  if (typeof body.version !== 'string' || body.version.length > 64 || parseVersion(body.version, ecosystem) === null) return fail('bad version');
  const requires = [];
  if (body.requires !== undefined) {
    if (!Array.isArray(body.requires) || body.requires.length > 10) return fail('bad requires');
    const seen = new Set();
    for (const r of body.requires) {
      if (!isMap(r) || !exactKeys(r, ['package','range'])) return fail('bad requirement');
      if (typeof r.package !== 'string' || !NAME_RE.test(r.package) || r.package === body.package) return fail('bad requirement package');
      if (seen.has(r.package)) return fail('duplicate requirement package');
      seen.add(r.package);
      if (!isMap(r.range) || !exactKeys(r.range, ['introduced','fixed'])) return fail('bad requirement range');
      if (r.range.introduced !== null && (typeof r.range.introduced !== 'string' || r.range.introduced.length > 64 || parseVersion(r.range.introduced, ecosystem) === null)) return fail('bad requirement introduced');
      if (r.range.fixed !== null && (typeof r.range.fixed !== 'string' || r.range.fixed.length > 64 || parseVersion(r.range.fixed, ecosystem) === null)) return fail('bad requirement fixed');
      if (r.range.introduced !== null && r.range.fixed !== null && cmpVersion(parseVersion(r.range.introduced, ecosystem), parseVersion(r.range.fixed, ecosystem), ecosystem) >= 0) return fail('bad requirement range');
      requires.push({ package: r.package, range: { introduced: r.range.introduced, fixed: r.range.fixed } });
    }
  }
  return { parsed: { day: body.day, ecosystem, package: body.package, version: body.version, requires } };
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
  state.releaseRequires[releaseKey(p.ecosystem, p.package, p.version)] = p.requires.map(r => ({ package: r.package, range: r.range }));
  return {
    status: 201,
    body: { release: { ecosystem: p.ecosystem, package: p.package, version: p.version, day: p.day, requires: requiresOf(state, p.ecosystem, p.package, p.version) } },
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

function amendmentRanges(body, ecosystem) {
  if (!Array.isArray(body.ranges) || body.ranges.length < 1 || body.ranges.length > 10) return null;
  const ranges = [];
  for (const r of body.ranges) {
    if (!isMap(r) || !checkNoExtra(r, ['introduced', 'fixed'])) return null;
    if (r.introduced !== null && (typeof r.introduced !== 'string' || r.introduced.length > 64 || parseVersion(r.introduced, ecosystem) === null)) return null;
    if (r.fixed !== null && (typeof r.fixed !== 'string' || r.fixed.length > 64 || parseVersion(r.fixed, ecosystem) === null)) return null;
    if (r.introduced !== null && r.fixed !== null && cmpVersion(parseVersion(r.introduced, ecosystem), parseVersion(r.fixed, ecosystem), ecosystem) >= 0) return null;
    ranges.push({ introduced: r.introduced, fixed: r.fixed, introducedV: r.introduced === null ? null : parseVersion(r.introduced, ecosystem), fixedV: r.fixed === null ? null : parseVersion(r.fixed, ecosystem) });
  }
  return ranges;
}

function validateAmendment(body, ecosystem) {
  if (!isMap(body) || !validDay(body) || !checkNoExtra(body, ['day', 'ranges', 'severity'])) return fail('bad amendment');
  if (!('ranges' in body) && !('severity' in body)) return fail('need ranges or severity');
  if ('severity' in body && (!isInt(body.severity) || body.severity < 0 || body.severity > 100)) return fail('bad severity');
  const ranges = 'ranges' in body ? amendmentRanges(body, ecosystem) : null;
  if ('ranges' in body && ranges === null) return fail('bad ranges');
  return { parsed: { day: body.day, ranges, severity: 'severity' in body ? body.severity : null } };
}

function applyAmendment(state, advisoryId, p) {
  const adv = state.advisories[advisoryId];
  if (adv.withdrawn_day !== undefined && adv.withdrawn_day !== null) return { status: 409, body: err('withdrawn', 'advisory withdrawn'), persist: true, record: true };
  if (p.ranges !== null) adv.ranges = p.ranges;
  if (p.severity !== null) adv.severity = p.severity;
  adv.amended_day = p.day;
  for (const depId of Object.keys(state.deployments)) {
    const dep = state.deployments[depId];
    const open = findOpenExposure(state, depId, advisoryId);
    const hold = holdsForAdvisory(adv, dep.packages);
    if (open) {
      if (hold === null) open.closed_day = p.day;
      else open.version = hold;
    } else if (hold !== null) {
      openExposure(state, depId, advisoryId, adv.package, hold, p.day);
    }
  }
  return { status: 200, body: { advisory: advisoryView(adv) }, persist: true, record: true, advanceDay: p.day };
}

function validateWithdrawal(body) {
  if (!isMap(body) || !validDay(body) || !checkNoExtra(body, ['day'])) return fail('bad withdrawal');
  return { parsed: { day: body.day } };
}

function applyWithdrawal(state, advisoryId, p) {
  const adv = state.advisories[advisoryId];
  if (adv.withdrawn_day !== undefined && adv.withdrawn_day !== null) return { status: 409, body: err('withdrawn', 'advisory withdrawn'), persist: true, record: true };
  adv.withdrawn_day = p.day;
  for (const exp of state.exposures) {
    if (exp.advisory_id === advisoryId && exp.closed_day === null) exp.closed_day = p.day;
  }
  return { status: 200, body: { advisory: advisoryView(adv) }, persist: true, record: true, advanceDay: p.day };
}

function validateExploited(body) {
  if (!isMap(body) || !validDay(body) || !checkNoExtra(body, ['day', 'since'])) return fail('bad exploited flag');
  if ('since' in body && (!isInt(body.since) || body.since < 0 || body.since > body.day)) return fail('bad since');
  return { parsed: { day: body.day, since: 'since' in body ? body.since : body.day } };
}

function applyExploited(state, advisoryId, p) {
  const adv = state.advisories[advisoryId];
  if (adv.withdrawn_day !== undefined && adv.withdrawn_day !== null) return { status: 409, body: err('withdrawn', 'advisory withdrawn'), persist: true, record: true };
  if (adv.exploited_day !== null) return { status: 409, body: err('already_exploited', 'already exploited'), persist: true, record: true };
  const since = p.since === undefined ? p.day : p.since;
  if (since < adv.published_day) return { status: 409, body: err('before_publication', 'exploited before publication'), persist: true, record: true };
  adv.exploited_day = since;
  return { status: 200, body: { advisory: advisoryView(adv) }, persist: true, record: true, advanceDay: p.day };
}

function validateAcceptance(body) {
  if (!isMap(body) || !validDay(body) || !checkNoExtra(body, ['deployment_id', 'advisory_id', 'until', 'day'])) return fail('bad acceptance');
  if (typeof body.deployment_id !== 'string' || !ID_RE.test(body.deployment_id) || typeof body.advisory_id !== 'string' || !ID_RE.test(body.advisory_id)) return fail('bad acceptance ids');
  if (!isInt(body.until) || body.until < body.day) return fail('bad until');
  return { parsed: { deployment_id: body.deployment_id, advisory_id: body.advisory_id, from: body.day, until: body.until, day: body.day } };
}

function applyAcceptance(state, p) {
  if (!state.deployments[p.deployment_id]) return { status: 404, body: err('not_found', 'unknown deployment'), persist: true, record: true };
  if (!findOpenExposure(state, p.deployment_id, p.advisory_id)) {
    return { status: 409, body: err('not_exposed', 'deployment is not exposed'), persist: true, record: true };
  }
  const acceptance = { deployment_id: p.deployment_id, advisory_id: p.advisory_id, from: p.from, until: p.until };
  if (!state.acceptances) state.acceptances = [];
  state.acceptances.push(acceptance);
  return { status: 201, body: { acceptance }, persist: true, record: true, advanceDay: p.day };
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

function applyScan(state, dep, p, replayAccepted) {
  for (const pkg of p.packages) {
    const releases = state.releases[pkg.ecosystem] && state.releases[pkg.ecosystem][pkg.package];
    const found = releases && Object.keys(releases).some(v => cmpVersion(parseVersion(v, pkg.ecosystem), parseVersion(pkg.version, pkg.ecosystem), pkg.ecosystem) === 0);
    if (!found && !replayAccepted) return { status: 409, body: err('unknown_release', 'not released'), persist: true, record: true };
  }
  onScan(state, dep, p.packages, p.day);
  return { status: 200, body: { deployment: deploymentView(dep) }, persist: true, record: true, advanceDay: p.day, recalculate: p.day < state.highest_day };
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
  const asOfCheck = validateAsOf(state, query.as_of);
  if (asOfCheck.fail) return asOfCheck;
  const knownCheck = validateKnown(state, asOfCheck.value, query.known);
  if (knownCheck.fail) return knownCheck;
  const viewState = asOfCheck.value === undefined ? state : historicalState(state, asOfCheck.value, knownCheck.value);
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
  for (const e of viewState.exposures) {
    if (e.closed_day !== null) continue;
    if (depFilter !== null && e.deployment_id !== depFilter) continue;
    if (ecosystemFilter !== null && e.ecosystem !== ecosystemFilter) continue;
    if (caller.kind === 'team' && viewState.deployments[e.deployment_id].team_id !== caller.team_id) continue;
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
      exposures: page.map((e) => exposureView(viewState, e, asOfCheck.value)),
      has_more: items.length > limit
    }
  };
}

function handleSummary(state, query) {
  const check = validateAsOf(state, query.as_of);
  if (check.fail) return check;
  const knownCheck = validateKnown(state, check.value, query.known);
  if (knownCheck.fail) return knownCheck;
  const d = check.value === undefined ? state.highest_day : check.value;
  const st = check.value === undefined ? state : historicalState(state, check.value, knownCheck.value);
  let open = 0;
  let overdue = 0;
  let exploitedOpen = 0;
  let risk = 0;
  for (const e of st.exposures) {
    if (e.closed_day !== null) continue;
    const dep = st.deployments[e.deployment_id];
    const adv = st.advisories[e.advisory_id];
    const accepted = acceptedUntil(st, e, d) !== null;
    open += 1;
    const isOver = !accepted && d > fixByFor(e, adv);
    const isExp = adv.exploited_day !== null && adv.exploited_day <= d;
    if (isOver) overdue += 1;
    if (isExp) exploitedOpen += 1;
    risk += weightOf(st, e, dep, adv, d);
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
  const releaseRows = [];
  for (const eco of Object.keys(exported.releases || {})) {
    for (const pkg of Object.keys(exported.releases[eco] || {})) {
      for (const version of Object.keys(exported.releases[eco][pkg] || {})) {
        releaseRows.push({ ecosystem: eco, package: pkg, version, day: exported.releases[eco][pkg][version], requires: requiresOf(state, eco, pkg, version) });
      }
    }
  }
  exported.releases = releaseRows;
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
  validateAmendment,
  applyAmendment,
  validateWithdrawal,
  applyWithdrawal,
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
  validateAcceptance,
  applyAcceptance,
  handleExposures,
  handleSummary,
  handleDeployment,
  deploymentView,
  advisoryView,
  topLevelAndVia,
  findClosingBundle,
  compatibleUpgrades,
  recalculateCurrent,
  historicalState,
  serializeStateForExport
};
