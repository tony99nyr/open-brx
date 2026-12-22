import { readFileSync, readdirSync, writeFileSync, existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const app = path.join(repo, 'app');

function packagePath(packages, from, name) {
  let dir = from;
  while (true) {
    const candidate = path.posix.join(dir, 'node_modules', name);
    if (packages[candidate]) return candidate;
    if (!dir) return null;
    dir = path.posix.dirname(dir);
    if (dir === '.') dir = '';
  }
}

export function productionPackages(lock, excluded = []) {
  const packages = lock.packages;
  const found = new Set();
  const visit = (from, name) => {
    if (excluded.includes(name)) return;
    const key = packagePath(packages, from, name);
    if (!key || found.has(key)) return;
    const item = packages[key];
    if (item.link || String(item.resolved || '').startsWith('file:')) return;
    if (!item.license) throw new Error(`${key} has no licence id`);
    found.add(key);
    for (const child of Object.keys({ ...item.dependencies, ...item.optionalDependencies }).sort()) visit(key, child);
  };
  for (const name of Object.keys(packages[''].dependencies || {}).sort()) visit('', name);
  return [...found].sort().map(key => ({ key, ...packages[key] }));
}

function licenceFile(dir) {
  if (!existsSync(dir)) return null;
  const name = readdirSync(dir).sort().find(n => /^licen[sc]e(?:[.\-_].*)?$/i.test(n));
  return name ? path.join(dir, name) : null;
}

export function npmNotices(root, excluded = []) {
  const lock = JSON.parse(readFileSync(path.join(root, 'package-lock.json'), 'utf8'));
  return productionPackages(lock, excluded).map(({ key, version, license }) => {
    const dir = path.join(root, key);
    const file = licenceFile(dir);
    const pkgFile = path.join(dir, 'package.json');
    const pkg = existsSync(pkgFile) ? JSON.parse(readFileSync(pkgFile, 'utf8')) : {};
    const name = pkg.name || key.split('node_modules/').pop();
    const repository = typeof pkg.repository === 'string' ? pkg.repository : pkg.repository?.url;
    return `${name} ${version}\nLicence: ${license}\n${file ? readFileSync(file, 'utf8').trim() : `Licence file unavailable. Repository: ${repository || 'not stated in package metadata'}`}`;
  }).join('\n\n');
}

// The licence of each native library that the plugin builds name. Checked on 2026-12-22 against each library's
// published POM (Maven Central, Google Maven) or its repository. A library that no row names fails the build.
const IONIC_MIT = 'Copyright (c) 2025 Ionic. The MIT terms are those of the Open BRX licence at the top of this file.';
const NATIVE = [
  [/^androidx\./, 'Apache-2.0', 'Copyright The Android Open Source Project'],
  [/^com\.squareup\.okhttp3:okhttp/, 'Apache-2.0', 'Copyright Square, Inc.'],
  [/^org\.jetbrains\.kotlin:/, 'Apache-2.0', 'Copyright JetBrains s.r.o. and Kotlin Programming Language contributors'],
  [/^org\.jmdns:jmdns/, 'Apache-2.0', 'Copyright the JmDNS authors'],
  [/^org\.apache\.cordova:framework/, 'Apache-2.0', 'Copyright The Apache Software Foundation'],
  [/^(io\.ionic\.libs:ionfilesystem-android|IONFilesystemLib$|https:\/\/github\.com\/ionic-team\/ion-ios-filesystem)/, 'MIT', IONIC_MIT],
  [/^(com\.capacitorjs:core|https:\/\/github\.com\/ionic-team\/capacitor-swift-pm)/, 'MIT', 'Capacitor: the licence text is under @capacitor/core above.'],
];

export function nativeNotice(ref) {
  const row = NATIVE.find(([re]) => re.test(ref));
  if (!row) throw new Error(`native library ${ref} has no row in NATIVE (app/scripts/gen-licences.mjs)`);
  return `${ref.replace(/:\$\w+$/, '')}\nLicence: ${row[1]}\n${row[2]}`;
}

function nativeNotices() {
  const roots = ['plugins/brx-beacon', 'plugins/brx-debug', 'plugins/brx-net', 'node_modules/@capacitor/android/capacitor',
    ...Object.keys(JSON.parse(readFileSync(path.join(app, 'package-lock.json'), 'utf8')).packages[''].dependencies)
      .filter(n => !n.startsWith('brx-') && n !== '@capacitor/cli').map(n => `node_modules/${n}`)];
  const refs = new Set();
  for (const root of roots) {
    for (const file of ['android/build.gradle', 'build.gradle', 'Package.swift', ...readdirSync(path.join(app, root)).filter(n => n.endsWith('.podspec'))]) {
      const full = path.join(app, root, file);
      if (!existsSync(full)) continue;
      const source = readFileSync(full, 'utf8');
      for (const match of source.matchAll(/(?:implementation|api)\s+["']([^"']+)["']|\.package\(url:\s*["']([^"']+)["']|s\.dependency\s+["']([^"']+)["']/g)) {
        const dep = match[1] || match[2] || match[3];
        if (!dep.startsWith('project:')) refs.add(dep);
      }
    }
  }
  const ios = path.join(app, 'node_modules/@capacitor/ios');
  return [...refs].sort().map(ref => {
    if (ref === 'Capacitor' || ref === 'CapacitorCordova') {
      const spec = readFileSync(path.join(ios, `${ref}.podspec`), 'utf8');
      const licence = spec.match(/s\.license\s*=\s*['"]([^'"]+)['"]/);
      const file = licenceFile(ios);
      if (licence && file) return `${ref}\nLicence: ${licence[1]}\n${readFileSync(file, 'utf8').trim()}`;
    }
    return nativeNotice(ref);
  }).join('\n\n') + `\n\nApache License, Version 2.0, for each native library marked Apache-2.0\n\n${readFileSync(path.join(app, 'node_modules/jsqr/LICENSE'), 'utf8').trim()}`;
}

export function generateLicences({ root, phone = false }) {
  const sections = [];
  if (phone) {
    sections.push(`Open BRX\nLicence: MIT\n${readFileSync(path.join(repo, 'LICENSE'), 'utf8').trim()}`);
  }
  sections.push(`Production npm packages\n\n${npmNotices(root, phone ? ['@capacitor/cli'] : [])}`);
  if (phone) {
    const notices = readFileSync(path.join(repo, 'THIRD_PARTY_NOTICES.md'), 'utf8');
    const ofl = notices.match(/## SIL Open Font License, Version 1\.1\s+```\s*([\s\S]*?)\s*```/);
    if (!ofl) throw new Error('OFL text missing from THIRD_PARTY_NOTICES.md');
    const fonts = readdirSync(path.join(root, 'www/fonts')).filter(n => /\.(ttf|woff2?)$/i.test(n)).sort();
    const fontCredit = notices.match(/\| Saira Condensed \|[^\n]*\| (Copyright[^\n]*?) \|/);
    sections.push(`Fonts in app/www/fonts\n${fonts.join('\n')}\n${fontCredit?.[1] || ''}\nLicence: OFL-1.1\n${ofl[1].trim()}`);
    sections.push(`Native libraries referenced by plugin builds\n\n${nativeNotices()}`);
  }
  return sections.join('\n\n' + '='.repeat(72) + '\n\n') + '\n';
}

export function writeLicences(root, output, phone = false) {
  writeFileSync(output, generateLicences({ root, phone }));
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const target = process.argv[2] === 'mc' ? path.join(repo, 'webapp/mc') : app;
  writeLicences(target, path.join(target, process.argv[2] === 'mc' ? 'dist/licences.txt' : 'www/licences.txt'), process.argv[2] !== 'mc');
}
