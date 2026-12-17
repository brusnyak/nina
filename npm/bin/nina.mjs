#!/usr/bin/env node
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, '..', '..');
const LOCAL_PKG_DIR = path.join(REPO_ROOT, 'nina_pkg');
const NINA_HOME = process.env.NINA_HOME || path.join(os.homedir(), '.nina');
const VENV_DIR = path.join(NINA_HOME, 'venv');
const IS_WIN = process.platform === 'win32';
const VENV_PY = IS_WIN
  ? path.join(VENV_DIR, 'Scripts', 'python.exe')
  : path.join(VENV_DIR, 'bin', 'python3');

function findSystemPython() {
  const candidates = IS_WIN ? ['python', 'python3'] : ['python3', 'python'];
  for (const cmd of candidates) {
    const res = spawnSync(
      cmd,
      ['-c', 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'],
      { stdio: 'ignore', shell: false }
    );
    if (res.status === 0) return cmd;
  }
  return null;
}

function hasInstalledNina(pyBin) {
  const res = spawnSync(pyBin, ['-c', 'import nina'], { stdio: 'ignore', shell: false });
  return res.status === 0;
}

function installedVersion(pyBin) {
  const res = spawnSync(pyBin, ['-c', 'import nina; print(getattr(nina, "__version__", ""))'], {
    encoding: 'utf8',
    shell: false,
  });
  return res.status === 0 ? (res.stdout || '').trim() : '';
}

function localPackageVersion() {
  try {
    const pkgJson = JSON.parse(fs.readFileSync(path.join(REPO_ROOT, 'npm', 'package.json'), 'utf8'));
    return String(pkgJson.version || '').trim();
  } catch {
    return '';
  }
}

function ensureBootstrap(sysPy) {
  fs.mkdirSync(NINA_HOME, { recursive: true });
  const hasLocal = fs.existsSync(LOCAL_PKG_DIR);
  const expectedVer = localPackageVersion();
  const currentVer = fs.existsSync(VENV_PY) ? installedVersion(VENV_PY) : '';
  const needsSync = hasLocal && expectedVer && currentVer && currentVer !== expectedVer;

  if (!fs.existsSync(VENV_PY) || !hasInstalledNina(VENV_PY) || needsSync) {
    if (!fs.existsSync(VENV_PY)) {
      const mk = spawnSync(sysPy, ['-m', 'venv', VENV_DIR], {
        stdio: hasLocal ? 'pipe' : 'inherit',
        shell: false,
      });
      if (mk.status !== 0) {
        try {
          fs.rmSync(VENV_DIR, { recursive: true, force: true });
        } catch {
          // Ignore cleanup failure
        }
        if (hasLocal) {
          return { python: sysPy, useLocalPythonPath: true };
        }
        process.stderr.write('Failed to create Python virtual environment (~/.nina/venv). Ensure python3-venv or uv is installed.\n');
        process.exit(1);
      }
    }

    const pipArgs = hasLocal
      ? ['-m', 'pip', 'install', '--quiet', '--disable-pip-version-check', '-e', LOCAL_PKG_DIR]
      : ['-m', 'pip', 'install', '--quiet', '--disable-pip-version-check', process.env.NINA_INSTALL_SPEC || 'nina-agent'];

    const pipInstall = spawnSync(VENV_PY, pipArgs, {
      stdio: hasLocal ? 'pipe' : 'inherit',
      shell: false,
    });
    if (pipInstall.status !== 0) {
      if (hasLocal) {
        return { python: sysPy, useLocalPythonPath: true };
      }
      process.stderr.write('Failed to install Nina into ~/.nina/venv.\n');
      process.exit(1);
    }
  }

  return { python: VENV_PY, useLocalPythonPath: false };
}

function main() {
  const args = process.argv.slice(2);
  const sysPy = findSystemPython();
  if (!sysPy) {
    process.stderr.write('Nina requires Python 3.11+ on PATH. Install Python 3.11+ and retry.\n');
    process.exit(1);
  }

  const { python, useLocalPythonPath } = ensureBootstrap(sysPy);
  const env = { ...process.env };
  if (useLocalPythonPath) {
    env.PYTHONPATH = env.PYTHONPATH
      ? `${LOCAL_PKG_DIR}${path.delimiter}${env.PYTHONPATH}`
      : LOCAL_PKG_DIR;
  }

  const run = spawnSync(python, ['-m', 'nina.cli', ...args], {
    stdio: 'inherit',
    env,
    shell: false,
  });
  process.exit(run.status ?? 1);
}

main();
