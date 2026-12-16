'use strict';

const NAME_RE = /^[a-z0-9][a-z0-9-]{0,63}$/;
const ID_RE = /^[A-Za-z0-9_.:-]{1,64}$/;
const ECOSYSTEMS = ['plain', 'wren', 'heron', 'crane'];
const NUMBER_RE = /^(0|[1-9][0-9]{0,8})$/;

function isNumber(s) { return typeof s === 'string' && NUMBER_RE.test(s); }
function ecosystemOf(value) { return value === undefined ? 'plain' : value; }
function validEcosystem(value) { return ECOSYSTEMS.includes(value); }

function parsePlain(s) {
  if (typeof s !== 'string') return null;
  const m = /^(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})$/.exec(s);
  return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : null;
}

function parseWren(s) {
  if (typeof s !== 'string') return null;
  const m = /^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$/.exec(s);
  if (!m || !isNumber(m[1]) || !isNumber(m[2]) || !isNumber(m[3])) return null;
  const pre = m[4] === undefined ? null : m[4].split('.');
  if (pre && pre.some(x => /^\d+$/.test(x) && !isNumber(x))) return null;
  return { core: [Number(m[1]), Number(m[2]), Number(m[3])], pre, build: m[5] };
}

function parseHeron(s) {
  if (typeof s !== 'string') return null;
  const m = /^(?:(\d+)!)?([0-9]+(?:\.[0-9]+)*)(?:(a|b|rc)(\d+)|(?:\.(post|dev))(\d+))?$/.exec(s);
  if (!m) return null;
  const epoch = m[1] === undefined ? 0 : Number(m[1]);
  if (m[1] !== undefined && !isNumber(m[1])) return null;
  const releaseText = m[2].split('.');
  if (releaseText.length > 5 || releaseText.some(x => !isNumber(x))) return null;
  const release = releaseText.map(Number);
  let suffix = null;
  if (m[3]) {
    if (!isNumber(m[4])) return null;
    suffix = { kind: m[3], number: Number(m[4]) };
  } else if (m[5]) {
    if (!isNumber(m[6])) return null;
    suffix = { kind: '.' + m[5], number: Number(m[6]) };
  }
  return { epoch, release, suffix };
}

function parseCrane(s) {
  if (typeof s !== 'string') return null;
  const m = /^(?:(\d+):)?([0-9][0-9A-Za-z.+~]*)(?:-([0-9A-Za-z.+~]+))?$/.exec(s);
  if (!m) return null;
  const epoch = m[1] === undefined ? 0 : Number(m[1]);
  if (m[1] !== undefined && !isNumber(m[1])) return null;
  for (const part of [m[2], m[3]]) {
    if (part !== undefined && /[0-9]{10}/.test(part)) return null;
  }
  return { epoch, upstream: m[2], revision: m[3] === undefined ? '0' : m[3] };
}

function parseVersion(s, ecosystem) {
  ecosystem = ecosystemOf(ecosystem);
  if (ecosystem === 'plain') return parsePlain(s);
  if (ecosystem === 'wren') return parseWren(s);
  if (ecosystem === 'heron') return parseHeron(s);
  if (ecosystem === 'crane') return parseCrane(s);
  return null;
}

function compareNumberLists(a, b) {
  for (let i = 0; i < Math.max(a.length, b.length); i++) {
    const x = a[i] || 0, y = b[i] || 0;
    if (x !== y) return x < y ? -1 : 1;
  }
  return 0;
}

function cmpPlain(a, b) { return compareNumberLists(a, b); }

function cmpWren(a, b) {
  let c = compareNumberLists(a.core, b.core);
  if (c) return c;
  if (a.pre === null || b.pre === null) {
    if (a.pre === null && b.pre === null) return 0;
    return a.pre === null ? 1 : -1;
  }
  for (let i = 0; i < Math.max(a.pre.length, b.pre.length); i++) {
    if (i >= a.pre.length) return -1;
    if (i >= b.pre.length) return 1;
    const x = a.pre[i], y = b.pre[i], xn = /^\d+$/.test(x), yn = /^\d+$/.test(y);
    if (xn && yn) {
      c = Number(x) < Number(y) ? -1 : Number(x) > Number(y) ? 1 : 0;
    } else if (xn !== yn) {
      c = xn ? 1 : -1;
    } else {
      c = x < y ? -1 : x > y ? 1 : 0;
    }
    if (c) return c;
  }
  return 0;
}

const HERON_SUFFIX_ORDER = { '.dev': 0, a: 1, b: 2, rc: 3, none: 4, '.post': 5 };

function cmpHeron(a, b) {
  if (a.epoch !== b.epoch) return a.epoch < b.epoch ? -1 : 1;
  let c = compareNumberLists(a.release, b.release);
  if (c) return c;
  const ak = a.suffix ? a.suffix.kind : 'none', bk = b.suffix ? b.suffix.kind : 'none';
  if (ak !== bk) return HERON_SUFFIX_ORDER[ak] < HERON_SUFFIX_ORDER[bk] ? -1 : 1;
  if (a.suffix && a.suffix.number !== b.suffix.number) return a.suffix.number < b.suffix.number ? -1 : 1;
  return 0;
}

function craneRun(part, index, digit) {
  let end = index;
  while (end < part.length && /\d/.test(part[end]) === digit) end++;
  return { text: part.slice(index, end), end };
}

function cmpCraneNonDigit(a, b) {
  const limit = Math.min(a.length, b.length);
  for (let i = 0; i < limit; i++) {
    if (a[i] === b[i]) continue;
    const rank = ch => ch === '~' ? 0 : ch === '+' ? 4 : ch === '.' ? 3 : 2;
    const ra = rank(a[i]), rb = rank(b[i]);
    if (ra !== rb) return ra < rb ? -1 : 1;
    return a[i] < b[i] ? -1 : 1;
  }
  if (a.length === b.length) return 0;
  if (a.length < b.length) return b[limit] === '~' ? 1 : -1;
  return a[limit] === '~' ? -1 : 1;
}

function cmpCranePart(a, b) {
  let i = 0, j = 0, position = 0;
  while (i < a.length || j < b.length) {
    const digit = position % 2 === 1;
    const x = craneRun(a, i, digit), y = craneRun(b, j, digit);
    let comparison;
    if (digit) {
      const xv = x.text === '' ? 0 : Number(x.text);
      const yv = y.text === '' ? 0 : Number(y.text);
      comparison = xv === yv ? 0 : xv < yv ? -1 : 1;
    } else {
      comparison = cmpCraneNonDigit(x.text, y.text);
    }
    if (comparison !== 0) return comparison;
    i = x.end;
    j = y.end;
    position++;
  }
  return 0;
}

function cmpCrane(a, b) {
  if (a.epoch !== b.epoch) return a.epoch < b.epoch ? -1 : 1;
  let c = cmpCranePart(a.upstream, b.upstream);
  if (c) return c;
  return cmpCranePart(a.revision, b.revision);
}

function cmpVersion(a, b, ecosystem) {
  ecosystem = ecosystemOf(ecosystem);
  if (ecosystem === 'plain') return cmpPlain(a, b);
  if (ecosystem === 'wren') return cmpWren(a, b);
  if (ecosystem === 'heron') return cmpHeron(a, b);
  return cmpCrane(a, b);
}

function versionInRange(range, v, ecosystem) {
  if (range.introduced !== null && cmpVersion(v, range.introduced, ecosystem) < 0) return false;
  if (range.fixed !== null && cmpVersion(v, range.fixed, ecosystem) >= 0) return false;
  return true;
}

module.exports = { parseVersion, cmpVersion, versionInRange, NAME_RE, ID_RE, ECOSYSTEMS, validEcosystem, ecosystemOf };
