#!/usr/bin/env node
// Lightweight bundle budget guard for the production build.
// Budgets are gzip sizes; update them intentionally when a dependency or
// feature justifies the growth, and record the reason in the PR.

import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import zlib from 'node:zlib';

const BUDGETS = {
  totalJavaScriptGzipBytes: 320 * 1024,
  totalCssGzipBytes: 20 * 1024,
  largestJavaScriptGzipBytes: 140 * 1024,
};

const distAssets = fileURLToPath(new URL('../dist/assets', import.meta.url));

if (!fs.existsSync(distAssets)) {
  throw new Error(`Missing build output at ${distAssets}. Run "npm run build" first.`);
}

const buildFiles = fs
  .readdirSync(distAssets, { recursive: true, withFileTypes: true })
  .filter((entry) => entry.isFile())
  .map((entry) => path.join(entry.parentPath, entry.name));

function gzipBytes(filePath) {
  return zlib.gzipSync(fs.readFileSync(filePath), { level: 9 }).length;
}

function formatKiB(bytes) {
  return `${(bytes / 1024).toFixed(1)} KiB`;
}

let totalJavaScript = 0;
let totalCss = 0;
const javascriptChunks = [];
const cssChunks = [];

for (const filePath of buildFiles) {
  const relativePath = path.relative(distAssets, filePath);
  if (filePath.endsWith('.js')) {
    const bytes = gzipBytes(filePath);
    totalJavaScript += bytes;
    javascriptChunks.push({ relativePath, bytes });
  } else if (filePath.endsWith('.css')) {
    const bytes = gzipBytes(filePath);
    totalCss += bytes;
    cssChunks.push({ relativePath, bytes });
  }
}

javascriptChunks.sort((a, b) => b.bytes - a.bytes);
cssChunks.sort((a, b) => b.bytes - a.bytes);

const largestJavaScript = javascriptChunks[0] ?? { relativePath: '(none)', bytes: 0 };
const checks = [
  {
    label: 'Total JavaScript',
    actual: totalJavaScript,
    budget: BUDGETS.totalJavaScriptGzipBytes,
  },
  {
    label: 'Total CSS',
    actual: totalCss,
    budget: BUDGETS.totalCssGzipBytes,
  },
  {
    label: `Largest JavaScript chunk (${largestJavaScript.relativePath})`,
    actual: largestJavaScript.bytes,
    budget: BUDGETS.largestJavaScriptGzipBytes,
  },
];

console.log('Bundle size budgets (gzip):');
console.log(`  JavaScript chunks: ${javascriptChunks.length}, CSS chunks: ${cssChunks.length}`);
console.log('  Largest JavaScript chunks:');
for (const chunk of javascriptChunks.slice(0, 5)) {
  console.log(`    ${formatKiB(chunk.bytes).padStart(9)}  ${chunk.relativePath}`);
}
console.log('  Largest CSS chunks:');
for (const chunk of cssChunks.slice(0, 5)) {
  console.log(`    ${formatKiB(chunk.bytes).padStart(9)}  ${chunk.relativePath}`);
}

let failed = false;
console.log('  Budget checks:');
for (const check of checks) {
  const exceeded = check.actual > check.budget;
  if (exceeded) failed = true;
  console.log(
    `    ${check.label}: ${formatKiB(check.actual)} / ${formatKiB(check.budget)}` +
      (exceeded ? ' EXCEEDED' : '')
  );
}

if (failed) {
  console.error('Bundle size budget exceeded. Reduce the bundle or update BUDGETS intentionally.');
  process.exit(1);
}

console.log('Bundle size budget passed.');
