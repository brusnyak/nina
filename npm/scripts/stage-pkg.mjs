#!/usr/bin/env node
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const npmRoot = path.resolve(__dirname, '..');
const srcPkg = path.resolve(npmRoot, '..', 'nina_pkg');
const destPkg = path.join(npmRoot, 'nina_pkg');

if (!fs.existsSync(path.join(srcPkg, 'nina', '__init__.py'))) {
  if (fs.existsSync(path.join(destPkg, 'nina', '__init__.py'))) {
    process.exit(0);
  }
  console.error('Could not locate ../nina_pkg to bundle into npm package.');
  process.exit(1);
}

fs.rmSync(destPkg, { recursive: true, force: true });

const SKIP_DIRS = new Set(['__pycache__', '.pytest_cache', 'build', 'dist', 'tests']);
function copyTree(src, dst) {
  fs.mkdirSync(dst, { recursive: true });
  for (const entry of fs.readdirSync(src, { withFileTypes: true })) {
    if (SKIP_DIRS.has(entry.name) || entry.name.endsWith('.egg-info')) continue;
    if (entry.name.endsWith('.pyc') || entry.name.endsWith('.pyo') || entry.name === 'vault.db') continue;
    const from = path.join(src, entry.name);
    const to = path.join(dst, entry.name);
    if (entry.isDirectory()) {
      copyTree(from, to);
    } else if (entry.isFile()) {
      fs.copyFileSync(from, to);
    }
  }
}

copyTree(srcPkg, destPkg);
console.log(`Staged nina_pkg -> ${destPkg}`);
