import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const BIN_PATH = path.resolve(__dirname, '..', 'bin', 'nina.mjs');

test('nina launcher prints CLI help cleanly', () => {
  const tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), 'nina-npm-test-'));
  try {
    const res = spawnSync(process.execPath, [BIN_PATH, '--help'], {
      env: { ...process.env, NINA_HOME: tmpHome },
      encoding: 'utf8',
      shell: false,
    });
    assert.equal(res.status, 0);
    assert.match(res.stdout, /Nina Standalone Autonomous Agent CLI/);
    assert.match(res.stdout, /doctor/);
    assert.match(res.stdout, /daemon/);
  } finally {
    fs.rmSync(tmpHome, { recursive: true, force: true });
  }
});

test('nina launcher runs offline repo checks cleanly', () => {
  const tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), 'nina-npm-checks-'));
  try {
    const res = spawnSync(process.execPath, [BIN_PATH, 'test'], {
      env: { ...process.env, NINA_HOME: tmpHome },
      encoding: 'utf8',
      shell: false,
    });
    assert.equal(res.status, 0);
    assert.match(res.stdout, /All requested checks passed/);
  } finally {
    fs.rmSync(tmpHome, { recursive: true, force: true });
  }
});
