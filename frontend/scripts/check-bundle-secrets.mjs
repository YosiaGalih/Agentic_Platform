#!/usr/bin/env node
/**
 * Build-output secret check (docs/phase-0/DESIGN.md §9).
 *
 * 1. CI builds the frontend with canary values in server-side secret variables
 *    (e.g. OIDC_CLIENT_SECRET=canary-...) and passes the same values here via
 *    BUNDLE_CANARIES (comma-separated). If any canary appears anywhere in the
 *    build output (.next/static, .next/server, .next/standalone, ...), the check fails.
 * 2. Any NEXT_PUBLIC_* reference in src/ or next.config.* fails the check unless
 *    it is in ALLOWED_PUBLIC_ENV (empty in Phase 0): such variables are inlined
 *    into the browser bundle.
 *
 * Canary values are never printed, only their position in the list.
 * Exit codes: 0 = clean, 1 = violation found, 2 = usage error.
 */
import { existsSync } from 'node:fs';
import { lstat, readdir, readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const NEXT_DIR = path.join(ROOT, '.next');
const SRC_DIR = path.join(ROOT, 'src');
const CONFIG_FILES = ['next.config.ts', 'next.config.mjs', 'next.config.js'];

/** NEXT_PUBLIC_* variables that may be referenced. Phase 0: none. */
const ALLOWED_PUBLIC_ENV = new Set([]);
/** Build caches are not shipped (the image copies only standalone + static output). */
const SKIPPED_NEXT_DIRS = new Set([path.join(NEXT_DIR, 'cache')]);
const MIN_CANARY_LENGTH = 8;
const SOURCE_EXTENSIONS = new Set(['.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs', '.mts', '.cts']);

function relative(file) {
  return path.relative(ROOT, file) || '.';
}

async function* walk(dir, skip = new Set()) {
  let entries;
  try {
    entries = await readdir(dir, { withFileTypes: true });
  } catch (error) {
    if (error && error.code === 'ENOENT') {
      return;
    }
    throw error;
  }
  for (const entry of entries) {
    const full = path.join(dir, entry.name);
    if (skip.has(full)) {
      continue;
    }
    // Never follow symlinks: they could point outside the build output.
    const info = await lstat(full);
    if (info.isSymbolicLink()) {
      continue;
    }
    if (info.isDirectory()) {
      yield* walk(full, skip);
    } else if (info.isFile()) {
      yield full;
    }
  }
}

function canaryVariants(canary) {
  const variants = new Set([canary, encodeURIComponent(canary), Buffer.from(canary, 'utf8').toString('base64')]);
  return [...variants].map((value) => Buffer.from(value, 'utf8'));
}

async function scanBuildOutput(canaries) {
  const findings = [];
  const patterns = canaries.map((canary, index) => ({ index: index + 1, variants: canaryVariants(canary) }));
  let scanned = 0;
  for await (const file of walk(NEXT_DIR, SKIPPED_NEXT_DIRS)) {
    scanned += 1;
    const content = await readFile(file);
    for (const pattern of patterns) {
      if (pattern.variants.some((variant) => content.includes(variant))) {
        findings.push(`canary #${pattern.index} found in ${relative(file)}`);
      }
    }
  }
  return { findings, scanned };
}

async function scanPublicEnvReferences() {
  const findings = [];
  const files = [];
  for await (const file of walk(SRC_DIR)) {
    if (SOURCE_EXTENSIONS.has(path.extname(file))) {
      files.push(file);
    }
  }
  for (const name of CONFIG_FILES) {
    const file = path.join(ROOT, name);
    if (existsSync(file)) {
      files.push(file);
    }
  }
  for (const file of files) {
    const text = await readFile(file, 'utf8');
    for (const match of text.matchAll(/NEXT_PUBLIC_[A-Za-z0-9_]+/g)) {
      if (!ALLOWED_PUBLIC_ENV.has(match[0])) {
        const line = text.slice(0, match.index).split('\n').length;
        findings.push(`${match[0]} referenced in ${relative(file)}:${line} (not in the allowlist)`);
      }
    }
  }
  return { findings, scanned: files.length };
}

async function main() {
  const canaries = (process.env.BUNDLE_CANARIES ?? '')
    .split(',')
    .map((value) => value.trim())
    .filter(Boolean);
  if (canaries.length === 0) {
    console.error('check-bundle-secrets: BUNDLE_CANARIES is empty. Build with canary secret values and pass them here.');
    return 2;
  }
  const tooShort = canaries.findIndex((value) => value.length < MIN_CANARY_LENGTH);
  if (tooShort !== -1) {
    console.error(`check-bundle-secrets: canary #${tooShort + 1} is shorter than ${MIN_CANARY_LENGTH} characters.`);
    return 2;
  }
  for (const required of ['static', 'server']) {
    if (!existsSync(path.join(NEXT_DIR, required))) {
      console.error(`check-bundle-secrets: .next/${required} is missing. Run "npm run build" first.`);
      return 2;
    }
  }

  const bundle = await scanBuildOutput(canaries);
  const publicEnv = await scanPublicEnvReferences();
  const findings = [...bundle.findings, ...publicEnv.findings];

  console.log(
    `check-bundle-secrets: scanned ${bundle.scanned} build files for ${canaries.length} canary value(s) ` +
      `and ${publicEnv.scanned} source files for NEXT_PUBLIC_* references.`,
  );
  if (findings.length > 0) {
    for (const finding of findings) {
      console.error(`  FAIL ${finding}`);
    }
    console.error(`check-bundle-secrets: ${findings.length} violation(s).`);
    return 1;
  }
  console.log('check-bundle-secrets: OK');
  return 0;
}

main().then(
  (code) => {
    process.exitCode = code;
  },
  (error) => {
    console.error(`check-bundle-secrets: unexpected error: ${error instanceof Error ? error.message : String(error)}`);
    process.exitCode = 2;
  },
);
