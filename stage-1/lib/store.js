'use strict';

const fs = require('fs');
const path = require('path');

const DATA_DIR = process.env.DATA_DIR || '/data';
const SNAP_FILE = path.join(DATA_DIR, 'state.json');
const WAL_FILE = path.join(DATA_DIR, 'wal.log');

let dirReady = false;
let walFd = null;

function ensureDir() {
  if (dirReady) return;
  fs.mkdirSync(DATA_DIR, { recursive: true });
  dirReady = true;
}

function ensureWalFd() {
  if (walFd !== null) return;
  ensureDir();
  walFd = fs.openSync(WAL_FILE, 'a');
}

function fsyncDir() {
  try {
    const dfd = fs.openSync(DATA_DIR, 'r');
    try { fs.fsyncSync(dfd); } finally { fs.closeSync(dfd); }
  } catch (e) {
    // directory fsync unsupported: best effort
  }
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

// One append + fsync per mutating request: cost is O(request), not O(state).
// Keeps WAL file descriptor open for performance; fsync ensures durability.
function appendWal(entry) {
  ensureWalFd();
  fs.writeSync(walFd, JSON.stringify(entry) + '\n');
  fs.fsyncSync(walFd);
}

// Crash-safe snapshot: write tmp, fsync, rename, fsync directory.
function writeSnapshot(state) {
  ensureDir();
  const tmp = SNAP_FILE + '.tmp';
  const fd = fs.openSync(tmp, 'w');
  try {
    fs.writeSync(fd, JSON.stringify(state));
    fs.fsyncSync(fd);
  } finally {
    fs.closeSync(fd);
  }
  fs.renameSync(tmp, SNAP_FILE);
  fsyncDir();
}

function truncateWal() {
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

module.exports = { loadSnapshot, readWal, appendWal, writeSnapshot, truncateWal };
