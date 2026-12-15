'use strict';

const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const DATA_DIR = process.env.DATA_DIR || '/data';
const SNAP_FILE = path.join(DATA_DIR, 'state.json');
const WAL_FILE = path.join(DATA_DIR, 'wal.log');
const HMAC_SECRET_FILE = path.join(DATA_DIR, '.hmac_secret');
let hmacSecret = null;

let dirReady = false;
let walFd = null;
let walBuffer = [];
let walFlushTimer = null;

// Group commit: array of {entry, resolve, reject} waiting for fsync
let groupCommitQueue = [];
let groupCommitScheduled = false;

function ensureDir() {
  if (dirReady) return;
  fs.mkdirSync(DATA_DIR, { recursive: true });
  dirReady = true;
}

function fsyncDir() {
  try {
    const dfd = fs.openSync(DATA_DIR, 'r');
    try { fs.fsyncSync(dfd); } finally { fs.closeSync(dfd); }
  } catch (e) {}
}

function getHmacSecret() {
  if (hmacSecret !== null) return hmacSecret;
  ensureDir();
  try {
    hmacSecret = fs.readFileSync(HMAC_SECRET_FILE);
  } catch (e) {
    hmacSecret = crypto.randomBytes(32);
    const fd = fs.openSync(HMAC_SECRET_FILE, 'wx', 0o600);
    try {
      fs.writeSync(fd, hmacSecret);
      fs.fsyncSync(fd);
    } finally {
      fs.closeSync(fd);
    }
    fsyncDir();
  }
  if (hmacSecret.length === 0) throw new Error('invalid HMAC secret');
  return hmacSecret;
}

function hmacHex(payload) {
  return crypto.createHmac('sha256', getHmacSecret()).update(payload).digest('hex');
}

function verifyHmacHex(payload, expected) {
  if (typeof expected !== 'string' || !/^[0-9a-f]{64}$/.test(expected)) return false;
  const actual = Buffer.from(hmacHex(payload), 'hex');
  const wanted = Buffer.from(expected, 'hex');
  return actual.length === wanted.length && crypto.timingSafeEqual(actual, wanted);
}

function ensureWalFd() {
  if (walFd !== null) return;
  ensureDir();
  walFd = fs.openSync(WAL_FILE, 'a');
}

function flushWalBuffer() {
  if (walBuffer.length === 0) return;
  ensureWalFd();
  const data = walBuffer.join('');
  walBuffer = [];
  if (walFlushTimer !== null) {
    clearTimeout(walFlushTimer);
    walFlushTimer = null;
  }
  fs.writeSync(walFd, data);
  fs.fsyncSync(walFd);
}

// Group commit: flush all queued entries and resolve their promises
function flushGroupCommit() {
  if (groupCommitQueue.length === 0) {
    groupCommitScheduled = false;
    return;
  }
  ensureWalFd();
  const batch = groupCommitQueue.splice(0);
  const data = batch.map(({entry}) => JSON.stringify(entry) + '\n').join('');
  try {
    fs.writeSync(walFd, data);
    fs.fsyncSync(walFd);
    fsyncDir();
    for (const {resolve} of batch) resolve();
  } catch (err) {
    for (const {reject} of batch) reject(err);
  }
  groupCommitScheduled = false;
}

// Schedule group commit flush
function scheduleGroupCommitFlush() {
  if (groupCommitScheduled) return;
  groupCommitScheduled = true;
  // Use a timer to allow batching of concurrent requests
  // 2ms allows larger batches while still meeting sub-second deadlines
  setTimeout(flushGroupCommit, 2);
}

// Synchronous append with group commit: returns promise that resolves after fsync
function appendWalSync(entry) {
  return new Promise((resolve, reject) => {
    groupCommitQueue.push({entry, resolve, reject});
    // If batch is large enough, flush immediately (synchronously)
    if (groupCommitQueue.length >= 100) {
      flushGroupCommit();
    } else {
      scheduleGroupCommitFlush();
    }
  });
}

// Crash-safe snapshot: write tmp, fsync, rename, fsync directory.
function writeSnapshot(state) {
  // Flush any pending group commits before snapshot
  if (groupCommitQueue.length > 0) {
    flushGroupCommit();
  }
  ensureDir();
  const tmp = SNAP_FILE + '.tmp';
  const fd = fs.openSync(tmp, 'w');
  try {
    // Convert Sets to arrays for JSON serialization
    function cloneWithSets(obj) {
      if (obj === null || typeof obj !== 'object') return obj;
      if (obj instanceof Set) return Array.from(obj);
      if (Array.isArray(obj)) return obj.map(cloneWithSets);
      const cloned = {};
      for (const k of Object.keys(obj)) {
        cloned[k] = cloneWithSets(obj[k]);
      }
      return cloned;
    }
    const serializable = cloneWithSets(state);
    fs.writeSync(fd, JSON.stringify(serializable));
    fs.fsyncSync(fd);
  } finally {
    fs.closeSync(fd);
  }
  fs.renameSync(tmp, SNAP_FILE);
  fsyncDir();
}

function loadSnapshot() {
  try {
    return JSON.parse(fs.readFileSync(SNAP_FILE, 'utf8'));
  } catch (e) {
    return null;
  }
}

// Reads the write-ahead log. A torn tail line (crash mid-write) ends replay.
function readWal() {
  let raw = '';
  try {
    raw = fs.readFileSync(WAL_FILE, 'utf8');
  } catch (e) {
    return [];
  }
  const entries = [];
  for (const line of raw.split('\n')) {
    if (line === '') continue;
    try {
      entries.push(JSON.parse(line));
    } catch (e) {
      break;
    }
  }
  return entries;
}

function truncateWal() {
  // Flush any pending group commits before truncate
  if (groupCommitQueue.length > 0) {
    flushGroupCommit();
  }
  ensureDir();
  if (walFd !== null) {
    fs.closeSync(walFd);
    walFd = null;
  }
  const fd = fs.openSync(WAL_FILE, 'w');
  try {
    fs.fsyncSync(fd);
  } finally {
    fs.closeSync(fd);
  }
  fsyncDir();
  // Reopen for subsequent appends
  walFd = fs.openSync(WAL_FILE, 'a');
}

module.exports = { loadSnapshot, readWal, appendWalSync, writeSnapshot, truncateWal, hmacHex, verifyHmacHex };
