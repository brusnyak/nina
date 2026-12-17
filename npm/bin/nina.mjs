#!/usr/bin/env node
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const NPM_PKG_ROOT = path.resolve(__dirname, '..');
const REPO_ROOT = path.resolve(NPM_PKG_ROOT, '..');
const BUNDLED_PKG_DIR = path.join(NPM_PKG_ROOT, 'nina_pkg');
const REPO_PKG_DIR = path.join(REPO_ROOT, 'nina_pkg');
const NINA_HOME = process.env.NINA_HOME || path.join(os.homedir(), '.nina');
const VENV_DIR = path.join(NINA_HOME, 'venv');
const IS_WIN = process.platform === 'win32';
const VENV_PY = IS_WIN
  ? path.join(VENV_DIR, 'Scripts', 'python.exe')
  : path.join(VENV_DIR, 'bin', 'python3');

function resolvePackageSource() {
  if (fs.existsSync(path.join(BUNDLED_PKG_DIR, 'nina', '__init__.py'))) {
    return { pkgDir: BUNDLED_PKG_DIR, isEditableRepo: false };
  }
  if (fs.existsSync(path.join(REPO_PKG_DIR, 'nina', '__init__.py'))) {
    return { pkgDir: REPO_PKG_DIR, isEditableRepo: true };
  }
  return { pkgDir: null, isEditableRepo: false };
}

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

function hasInstalledDeps(pyBin) {
  const res = spawnSync(pyBin, ['-c', 'import nina, prompt_toolkit, rich'], {
    stdio: 'ignore',
    shell: false,
  });
  return res.status === 0;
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
    const pkgJson = JSON.parse(fs.readFileSync(path.join(NPM_PKG_ROOT, 'package.json'), 'utf8'));
    return String(pkgJson.version || '').trim();
  } catch {
    return '';
  }
}

function ensureBootstrap(sysPy) {
  fs.mkdirSync(NINA_HOME, { recursive: true });
  const { pkgDir, isEditableRepo } = resolvePackageSource();
  const expectedVer = localPackageVersion();
  const currentVer = fs.existsSync(VENV_PY) ? installedVersion(VENV_PY) : '';
  const needsSync = Boolean(pkgDir && expectedVer && currentVer && currentVer !== expectedVer);
  const needsTuiDeps = fs.existsSync(VENV_PY) && !hasInstalledDeps(VENV_PY);

  if (!fs.existsSync(VENV_PY) || !hasInstalledNina(VENV_PY) || needsSync || needsTuiDeps) {
    if (!fs.existsSync(VENV_PY)) {
      const mk = spawnSync(sysPy, ['-m', 'venv', VENV_DIR], {
        stdio: pkgDir ? 'pipe' : 'inherit',
        shell: false,
      });
      if (mk.status !== 0) {
        try {
          fs.rmSync(VENV_DIR, { recursive: true, force: true });
        } catch {
          // Ignore cleanup failure
        }
        if (pkgDir) {
          return { python: sysPy, fallbackPath: pkgDir, isEditableRepo };
        }
        process.stderr.write('Failed to create Python virtual environment (~/.nina/venv). Ensure python3-venv is installed.\n');
        process.exit(1);
      }
    }

    const spec = pkgDir
      ? `${pkgDir}[tui]`
      : process.env.NINA_INSTALL_SPEC || 'nina-agent[tui]';
    const pipArgs = isEditableRepo
      ? ['-m', 'pip', 'install', '--quiet', '--disable-pip-version-check', '-e', spec]
      : ['-m', 'pip', 'install', '--upgrade', '--quiet', '--disable-pip-version-check', spec];

    let pipInstall = spawnSync(VENV_PY, pipArgs, {
      stdio: pkgDir ? 'pipe' : 'inherit',
      shell: false,
    });
    if (pipInstall.status !== 0 && pkgDir) {
      // Offline fallback: install core package without extra wheels if TUI wheels cannot be fetched
      const plainArgs = isEditableRepo
        ? ['-m', 'pip', 'install', '--quiet', '--no-deps', '--disable-pip-version-check', '-e', pkgDir]
        : ['-m', 'pip', 'install', '--upgrade', '--quiet', '--no-deps', '--disable-pip-version-check', pkgDir];
      pipInstall = spawnSync(VENV_PY, plainArgs, { stdio: 'pipe', shell: false });
    }
    if (pipInstall.status !== 0) {
      if (pkgDir) {
        return { python: sysPy, fallbackPath: pkgDir, isEditableRepo };
      }
      process.stderr.write('Failed to install Nina into ~/.nina/venv.\n');
      process.exit(1);
    }
  }

  return { python: VENV_PY, fallbackPath: null, isEditableRepo };
}

function main() {
  const args = process.argv.slice(2);
  const sysPy = findSystemPython();
  if (!sysPy) {
    process.stderr.write('Nina requires Python 3.11+ on PATH. Install Python 3.11+ and retry.\n');
    process.exit(1);
  }

  const { python, fallbackPath, isEditableRepo } = ensureBootstrap(sysPy);
  const env = {
    ...process.env,
    NINA_NPM_PACKAGE_VERSION: localPackageVersion(),
  };
  if (!isEditableRepo && !env.NINA_INSTALL_METHOD) {
    env.NINA_INSTALL_METHOD = 'npm';
  }
  if (fallbackPath) {
    env.PYTHONPATH = env.PYTHONPATH
      ? `${fallbackPath}${path.delimiter}${env.PYTHONPATH}`
      : fallbackPath;
  }

  const run = spawnSync(python, ['-m', 'nina.cli', ...args], {
    stdio: 'inherit',
    env,
    shell: false,
  });
  process.exit(run.status ?? 1);
}

main();
