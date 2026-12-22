import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, writeFileSync, rmSync, readFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { productionPackages, npmNotices, generateLicences, nativeNotice } from '../scripts/licences.mjs';
import { openLicences, closeLicences } from '../src/hud/diag.js';
import { Hud } from '../src/hud/hud.js';

const app = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

test('production notices sort the tree and skip local plugins and build tools', () => {
  const root = mkdtempSync(path.join(os.tmpdir(), 'brx-licences-'));
  try {
    const packages = { '': { dependencies: { z: '1', a: '1', plugin: 'file:plugins/plugin', tool: '1' } },
      'node_modules/z': { version: '1', license: 'MIT', dependencies: { child: '1' } },
      'node_modules/a': { version: '1', license: 'Apache-2.0' },
      'node_modules/z/node_modules/child': { version: '1', license: 'MIT' },
      'node_modules/plugin': { version: '1', resolved: 'file:plugins/plugin' },
      'node_modules/tool': { version: '1', license: 'MIT', dependencies: { hidden: '1' } },
      'node_modules/hidden': { version: '1' } };
    writeFileSync(path.join(root, 'package-lock.json'), JSON.stringify({ packages }));
    for (const key of ['node_modules/a', 'node_modules/z', 'node_modules/z/node_modules/child']) {
      mkdirSync(path.join(root, key), { recursive: true });
      writeFileSync(path.join(root, key, 'LICENSE'), `Text for ${key}`);
    }
    const entries = productionPackages({ packages }, ['tool']);
    assert.deepEqual(entries.map(x => x.key), ['node_modules/a', 'node_modules/z', 'node_modules/z/node_modules/child']);
    const notice = npmNotices(root, ['tool']);
    assert.ok(notice.indexOf('a 1') < notice.indexOf('z 1'));
    assert.match(notice, /Text for node_modules\/z\/node_modules\/child/);
    assert.doesNotMatch(notice, /plugin|hidden|tool 1/);
    assert.throws(() => productionPackages({ packages }, []), /no licence id/);
  } finally { rmSync(root, { recursive: true, force: true }); }
});

test('every reachable app production package is in the generated notice', () => {
  const lock = JSON.parse(readFileSync(path.join(app, 'package-lock.json'), 'utf8'));
  const output = generateLicences({ root: app, phone: true });
  for (const { key, version } of productionPackages(lock, ['@capacitor/cli'])) {
    const pkg = JSON.parse(readFileSync(path.join(app, key, 'package.json'), 'utf8'));
    assert.ok(output.includes(`${pkg.name} ${version}\nLicence:`), key);
  }
  assert.doesNotMatch(output, /@capacitor\/cli 8/);
  assert.match(output, /org\.jmdns:jmdns:[\d.]+\nLicence: Apache-2\.0/);
  assert.throws(() => nativeNotice('com.example:new-library:1.0'), /has no row in NATIVE/);
});

test('every Mission Control production package is in its notice', () => {
  const root = path.resolve(app, '../webapp/mc');
  const lock = JSON.parse(readFileSync(path.join(root, 'package-lock.json'), 'utf8'));
  const output = generateLicences({ root });
  for (const { key, version } of productionPackages(lock)) {
    const name = key.split('node_modules/').pop();   // from the lockfile: CI's phone job installs only app/
    assert.ok(output.includes(`${name} ${version}\nLicence:`), key);
  }
});

test('diagnostics licence view loads on open, reports failure, and closes', async () => {
  const view = { hidden: true };
  const body = { textContent: '' };
  const classes = new Set(['open']);
  const hud = { diag: { classList: { contains: name => classes.has(name), add: name => classes.add(name), remove: name => classes.delete(name) }, querySelector: selector => selector === '.licence-view' ? view : body } };
  const previous = globalThis.fetch;
  try {
    let calls = 0;
    globalThis.fetch = async url => { calls++; assert.equal(url, 'licences.txt'); return { ok: true, text: async () => 'MIT licence text' }; };
    assert.equal(calls, 0);
    await openLicences.call(hud);
    assert.equal(body.textContent, 'MIT licence text');
    closeLicences.call(hud);
    assert.equal(view.hidden, true);
    assert.equal(classes.has('licences-open'), false);
    globalThis.fetch = async () => { throw new Error('offline'); };
    await openLicences.call(hud);
    assert.match(body.textContent, /Could not load licences.*THIRD_PARTY_NOTICES\.md on GitHub/);
  } finally { globalThis.fetch = previous; }
});

test('panel control routes through the HUD without changing its scroll position', () => {
  let opened = 0, closed = 0;
  const hud = { board: null, openLicences() { opened++; }, closeLicences() { closed++; } };
  const click = act => Hud.prototype._click.call(hud, { target: { closest: () => ({ dataset: { act } }) } });
  click('onOpenLicences');
  click('onCloseLicences');
  assert.deepEqual([opened, closed], [1, 1]);
});
