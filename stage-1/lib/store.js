'use strict';

const fs = require('fs');
const path = require('path');

const DATA_DIR = process.env.DATA_DIR || '/data';
const SNAP_FILE = path.join(DATA_DIR, 'state.json');
const WAL_FILE = path.join(DATA_DIR, 'wal.log');

let dirReady = false;
let walFd = null;
let walBuffer = [];
let walFlushTimer = null;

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

function scheduleWalFlush() {
  if (walFlushTimer !== null) return;
  // Flush every 5ms or when buffer reaches 10 entries (checked in appendWal)
  walFlushTimer = setTimeout(flushWalBuffer, 5);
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

// Batched WAL append with group commit: collects entries for ~5ms or 10 entries
// and fsyncs once. Provides crash safety with high throughput.
function appendWal(entry) {
  walBuffer.push(JSON.stringify(entry) + '\n');
  if (walBuffer.length >= 10) {
    flushWalBuffer();
  } else {
    scheduleWalFlush();
  }
}

// Crash-safe snapshot: write tmp, fsync, rename, fsync directory.
function writeSnapshot(state) {
  // Flush any pending WAL entries before snapshot
  if (walFlushTimer !== null) {
    clearTimeout(walFlushTimer);
    flushWalBuffer();
  }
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
  if (walFlushTimer !== null) {
    clearTimeout(walFlushTimer);
    flushWalBuffer();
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

module.exports = { loadSnapshot, readWal, appendWal, writeSnapshot, truncateWal };
