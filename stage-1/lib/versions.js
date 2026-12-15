'use strict';

const VERSION_RE = /^(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})$/;
const NAME_RE = /^[a-z0-9][a-z0-9-]{0,63}$/;
const ID_RE = /^[A-Za-z0-9_.:-]{1,64}$/;

function parseVersion(s) {
  if (typeof s !== 'string') return null;
  const m = VERSION_RE.exec(s);
  if (!m) return null;
  return [Number(m[1]), Number(m[2]), Number(m[3])];
}

function cmpVersion(a, b) {
  for (let i = 0; i < 3; i++) {
    if (a[i] !== b[i]) return a[i] < b[i] ? -1 : 1;
  }
  return 0;
}

function versionInRange(range, v) {
  if (range.introduced !== null) {
    const c = cmpVersion(v, range.introduced);
    if (c < 0) return false;
  }
  if (range.fixed !== null) {
    if (cmpVersion(v, range.fixed) >= 0) return false;
  }
  return true;
}

module.exports = { parseVersion, cmpVersion, versionInRange, NAME_RE, ID_RE };
