// Tests for the VS Code owner guard (vscode/dmaos-owner-guard): which files warn, the texts, the package.
//   node DMAOS-staging/DMAOS/tests/test_guard_ext.js
'use strict';
const assert = require('assert');
const path = require('path');
const fs = require('fs');
const EXT = path.join(__dirname, '..', 'vscode', 'dmaos-owner-guard');
let n = 0;
function check(name, fn) { fn(); n++; }

const g = require(path.join(EXT, 'guard.js'));
const task = (id, state, extra) => Object.assign({ id: id, title: id, state: state, owner: null, reviewer: null,
  files: [], needs_open: [] }, extra || {});
const S = { tasks: [
  task('TA1', 'IN PROGRESS', { owner: 'A1', files: ['src/auth/a.py'] }),
  task('TA2', 'IN PROGRESS', { owner: 'owner', files: ['src/auth/mine.py'] }),
  task('TA3', 'IN REVIEW', { owner: 'A2', files: ['src/auth/r.py'] }),
  task('TA4', 'TESTING', { owner: 'A2', reviewer: 'A1', files: ['src/auth/t.py'] }),
  task('TA5', 'PASSED', { owner: 'A2', files: ['src/auth/p.py'] }),
  task('TA6', 'WAITING', { files: ['src/auth/w.py'], needs_open: ['TA1', 'TA3'] }),
  task('TA7', 'DONE', { owner: 'A1', files: ['src/auth/d.py'] }),
  task('TA8', 'READY', { files: ['src/auth/ready.py'] }),
  task('TA9', 'INCOMPLETE', { files: ['src/auth/quiet.py'] }),
  task('TB1', 'IN PROGRESS', { owner: 'A2', files: ['src/cart/'] })
] };
const none = new Set();

check('normPath', () => {
  assert.strictEqual(g.normPath('.\\src\\a.py'), 'src/a.py');
  assert.strictEqual(g.normPath('./src/a.py'), 'src/a.py');
  assert.strictEqual(g.normPath('src/cart/'), 'src/cart');
});
check('claimed by an agent warns, with the takeover command', () => {
  const r = g.fileStatus(S, 'src/auth/a.py', none);
  assert.strictEqual(r.protect, true);
  assert.strictEqual(r.task, 'TA1');
  assert.strictEqual(r.message, "src/auth/a.py belongs to TA1, claimed by A1. Editing it now may clash with A1's work.");
  assert.strictEqual(r.claimCmd, 'board claim TA1 --force --owner');
});
check("the owner's own task does not warn", () => assert.strictEqual(g.fileStatus(S, 'src/auth/mine.py', none).protect, false));
check('in review, testing and passed warn, without a claim command', () => {
  ['src/auth/r.py', 'src/auth/t.py', 'src/auth/p.py'].forEach((p) => {
    const r = g.fileStatus(S, p, none);
    assert.strictEqual(r.protect, true, p);
    assert.ok(/, which is being reviewed\. Editing it now changes what the reviewer is checking\.$/.test(r.message), r.message);
    assert.strictEqual(r.claimCmd, undefined);
  });
});
check('waiting warns and names what it waits for', () => {
  const r = g.fileStatus(S, 'src/auth/w.py', none);
  assert.strictEqual(r.message, 'src/auth/w.py belongs to TA6, which is waiting for TA1, TA3. Editing it now may clash with the work it waits for.');
});
check('done, ready, incomplete and unknown files do not warn', () => {
  ['src/auth/d.py', 'src/auth/ready.py', 'src/auth/quiet.py', 'README.md'].forEach((p) =>
    assert.strictEqual(g.fileStatus(S, p, none).protect, false, p));
});
check('a folder in a task protects the files under it', () => {
  assert.strictEqual(g.fileStatus(S, 'src/cart/model.py', none).task, 'TB1');
  assert.strictEqual(g.fileStatus(S, 'src/cartoon.py', none).protect, false);
});
check('Windows-style and ./ paths match', () => {
  assert.strictEqual(g.fileStatus(S, '.\\src\\auth\\a.py', none).task, 'TA1');
});
check('an accepted file no longer warns, another file still does', () => {
  const acc = new Set(['src/auth/a.py']);
  assert.strictEqual(g.fileStatus(S, 'src/auth/a.py', acc).protect, false);
  assert.strictEqual(g.fileStatus(S, 'src/auth/r.py', acc).protect, true);
});
check('no board data: no warning, no exception', () => {
  assert.strictEqual(g.fileStatus(null, 'src/auth/a.py', none).protect, false);
  assert.strictEqual(g.fileStatus({}, 'src/auth/a.py', none).protect, false);
  assert.strictEqual(g.fileStatus({ tasks: 'garbage' }, 'src/auth/a.py', none).protect, false);
});
check('status bar text', () => {
  assert.strictEqual(g.statusText(null), 'Board: not reachable (no warnings)');
  assert.strictEqual(g.statusText({ tasks: [] }), 'Board: live');
  assert.strictEqual(g.statusText(S), 'Board: you hold TA2');
});

check('a file this extension locked is unlocked once it needs no warning', () => {
  assert.strictEqual(g.nextAction({ protect: true }, false), 'lock');
  assert.strictEqual(g.nextAction({ protect: true }, true), 'lock');
  assert.strictEqual(g.nextAction({ protect: false }, true), 'unlock');
  assert.strictEqual(g.nextAction({ protect: false }, false), 'none');
});

// ---- the package
const cp = require('child_process');
check('package.json: identity, engine, runs in the container, starts by itself', () => {
  const p = JSON.parse(fs.readFileSync(path.join(EXT, 'package.json'), 'utf8'));
  assert.strictEqual(p.name, 'dmaos-owner-guard');
  assert.strictEqual(p.publisher, 'dmaos');
  assert.strictEqual(p.engines.vscode, '^1.79.0');
  assert.deepStrictEqual(p.extensionKind, ['workspace']);
  assert.deepStrictEqual(p.activationEvents, ['onStartupFinished']);
  assert.strictEqual(p.main, './extension.js');
  const props = p.contributes.configuration.properties;
  assert.deepStrictEqual(Object.keys(props), ['dmaosGuard.port']);
  assert.strictEqual(props['dmaosGuard.port'].default, 4747);
});
check('no setting can hold a credential', () => {
  assert.ok(!/password|credential|token|secret|owner_id/i.test(fs.readFileSync(path.join(EXT, 'package.json'), 'utf8')));
});
check('extension.js only ever reads from the board (GET /api/state)', () => {
  const src = fs.readFileSync(path.join(EXT, 'extension.js'), 'utf8');
  assert.ok(/http\.get\(/.test(src));
  assert.ok(!/http\.request|method\s*:|POST|PUT|DELETE/.test(src));
  assert.ok(/\/api\/state/.test(src));
  cp.execFileSync(process.execPath, ['--check', path.join(EXT, 'extension.js')]);
});
check('the .vsix is built with its manifest and files', () => {
  const out = cp.execFileSync('python3', [path.join(__dirname, '..', 'vscode', 'build_vsix.py')]).toString();
  const vsix = out.trim().split('\n').pop();
  const names = cp.execFileSync('python3', ['-c', 'import sys, zipfile; print("\\n".join(zipfile.ZipFile(sys.argv[1]).namelist()))', vsix]).toString();
  ['[Content_Types].xml', 'extension.vsixmanifest', 'extension/package.json', 'extension/extension.js', 'extension/guard.js',
    'extension/README.md'].forEach((f) => assert.ok(names.split('\n').indexOf(f) >= 0, f + ' missing in ' + names));
  const man = cp.execFileSync('python3', ['-c', 'import sys, zipfile; print(zipfile.ZipFile(sys.argv[1]).read("extension.vsixmanifest").decode())', vsix]).toString();
  assert.ok(/Id="dmaos-owner-guard"/.test(man) && /Microsoft\.VisualStudio\.Code\.Manifest/.test(man) && /Version="0\.1\.0"/.test(man));
});

console.log(n + ' checks passed');
