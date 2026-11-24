// Tests for the dashboard's pure functions.   node DMAOS-staging/DMAOS/tests/test_lib.js
const assert = require('assert');
const L = require('../dashboard/lib.js');
let n = 0;
function t(name, fn) { fn(); n++; console.log('PASS  ' + name); }

t('esc blocks markup injection', () => {
  assert.strictEqual(L.esc('<img src=x onerror="a">&\''), '&lt;img src=x onerror=&quot;a&quot;&gt;&amp;&#39;');
});
t('avatar is deterministic and differs per name', () => {
  assert.strictEqual(L.avatarSVG('A1'), L.avatarSVG('A1'));
  assert.notStrictEqual(L.avatarSVG('A1'), L.avatarSVG('A2'));
  assert.notStrictEqual(L.avatarSVG('A1.1'), L.avatarSVG('A1.2'));
});
t('avatar is a well-formed svg with a status dot and a safe label', () => {
  const s = L.avatarSVG('<b>x</b>', { size: 40, status: 'working', x: 3, y: 4 });
  assert.ok(s.startsWith('<svg') && s.endsWith('</svg>'));
  assert.ok(s.includes('#3ddc97') && s.includes('x="3"'));
  assert.ok(!s.includes('<b>'));
  assert.strictEqual((s.match(/<svg/g) || []).length, 1);
});
t('every avatar variant renders (many names)', () => {
  for (let i = 0; i < 200; i++) assert.ok(L.avatarSVG('agent-' + i).includes('<rect'));
});
t('graph layout puts a task right of what it needs', () => {
  const g = L.layoutGraph([{ id: 'T1', needs: [] }, { id: 'T2', needs: [] }, { id: 'T3', needs: ['T1', 'T2'] }, { id: 'T4', needs: ['T3'] }]);
  const x = {}; g.nodes.forEach(n => { x[n.t.id] = n.x; });
  assert.ok(x.T3 > x.T1 && x.T3 > x.T2 && x.T4 > x.T3);
  assert.strictEqual(g.edges.length, 3);
});
t('graph layout survives a cycle and a missing dependency', () => {
  const g = L.layoutGraph([{ id: 'T1', needs: ['T2'] }, { id: 'T2', needs: ['T1'] }, { id: 'T3', needs: ['T9'] }]);
  assert.strictEqual(g.nodes.length, 3);
});
t('graph layout of no tasks is empty, not an error', () => {
  assert.strictEqual(L.layoutGraph([]).nodes.length, 0);
});
t('diff parser numbers lines and keeps "---" content lines after a hunk', () => {
  const d = '--- a/x.sql\n+++ b/x.sql\n@@ -1,3 +1,3 @@\n keep\n--- old comment\n+-- new comment\n tail\n';
  const p = L.parseDiff(d);
  assert.deepStrictEqual(p.map(l => l.type), ['meta', 'meta', 'hunk', 'ctx', 'del', 'add', 'ctx']);
  assert.strictEqual(p[4].text, '-- old comment');
  assert.strictEqual(p[4].oldNo, 2);
  assert.strictEqual(p[5].newNo, 2);
  assert.strictEqual(p[6].oldNo, 3);
});
t('diff parser handles empty input', () => {
  assert.deepStrictEqual(L.parseDiff(''), []);
});
t('ago and fmtDur', () => {
  assert.strictEqual(L.ago(5), 'just now');
  assert.strictEqual(L.ago(125), '2m ago');
  assert.strictEqual(L.ago(7300), '2h ago');
  assert.strictEqual(L.ago(null), '-');
  assert.strictEqual(L.fmtDur(75), '1m 15s');
  assert.strictEqual(L.fmtDur(9), '9s');
});
t('clock applies the timezone offset', () => {
  assert.strictEqual(L.clock(1700000000, 330), '03:43');
  assert.strictEqual(L.clock(null, 330), '-');
});
console.log('\n' + n + ' checks passed');
