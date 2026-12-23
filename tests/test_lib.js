// Tests for the dashboard's pure functions.   node tests/test_lib.js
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
const ev = (id, kind, text, task) => ({ id, kind, text: text || ('e' + id), task: task || 'T1', ts: 0, actor: 'A1' });
t('notices: first load is silent', () => {
  assert.deepStrictEqual(L.notices([ev(5, 'done', 'x')], null, 'p'), { lastId: 5, items: [] });
  assert.deepStrictEqual(L.notices([], null, 'p'), { lastId: 0, items: [] });
});
t('notices: the audit question is a popup of its own, also in a burst', () => {
  const r = L.notices([ev(6, 'done', 'a'), ev(7, 'done', 'b'), ev(8, 'push_pushed', 'c'), ev(9, 'all_done', 'ALL MODULES COMPLETED.'), ev(10, 'push_pushed', 'd')], 5, 'p');
  assert.strictEqual(r.items.length, 2);
  assert.strictEqual(r.items[0].body, '4 updates on the board');
  assert.ok(r.items[1].body.startsWith('ALL MODULES COMPLETED. Yes: board audit start --owner'));
});
const found = (id, state, title) => ({ id: id, state: state, title: title || 'T' + id, severity: 'high' });
t('audit panel: nothing, the question, waiting, results', () => {
  assert.strictEqual(L.auditPanel(null), '');
  assert.ok(L.auditPanel({ ask: 'PROCEED?', yes: 'board audit start --owner', no: 'n' }).includes('board audit start --owner'));
  assert.ok(L.auditPanel({ n: 1, auditors: 0, files: 3, unread: 3, up: 'docker compose --profile audit up' }).includes('Waiting for auditors: <code>docker compose'));
  const p = L.auditPanel({ n: 2, auditors: 3, sent: 2, files: 14, unread: 5, findings: [found(1, 'waits for you', '<img src=x>'), found(2, 'changed (R1)')] });
  assert.ok(p.includes('2 of 3 auditors have sent their report. 1 of 2 findings wait') && p.includes('9 of 14 files are reviewed, <b>5 not reviewed</b>') && !p.includes('<img'));
});
t('audit popups: new findings and proven fixes, never the first look', () => {
  const a = { n: 1, findings: [found(1, 'waits for you')] };
  assert.deepStrictEqual(L.auditNotices(null, a, 'p'), []);
  assert.deepStrictEqual(L.auditNotices(a, a, 'p'), []);
  assert.strictEqual(L.auditNotices(a, { n: 1, findings: [found(1, 'waits for you'), found(2, 'waits for you')] }, 'p')[0].body, 'Audit: high finding: T2 - waits for you');
  assert.deepStrictEqual(L.auditNotices(a, { n: 1, findings: [found(1, 'being fixed (R1)')] }, 'p'), []);
  assert.strictEqual(L.auditNotices(a, { n: 2, findings: [found(1, 'changed (R1)')] }, 'p')[0].body, 'Audit: T1 - changed (R1)');
  assert.strictEqual(L.auditNotices(a, { n: 1, findings: [2, 3, 4, 5].map(i => found(i, 'waits for you')) }, 'p').length, 1);
});
t('notices: only new important events, oldest first', () => {
  const r = L.notices([ev(8, 'pass', 'P'), ev(7, 'done', 'A1 FINISHED T1'), ev(6, 'msg', 'hi'), ev(5, 'done', 'old')], 5, 'p');
  assert.strictEqual(r.lastId, 8);
  assert.strictEqual(r.items.length, 1);
  assert.strictEqual(r.items[0].title, 'DMAOS · p');
  assert.strictEqual(r.items[0].body, 'A1 FINISHED T1');
  assert.strictEqual(r.items[0].tag, 'dmaos-7');
  const two = L.notices([ev(9, 'fail', 'F'), ev(8, 'done', 'D')], 7, 'p');
  assert.deepStrictEqual(two.items.map(i => i.body), ['D', 'F']);
});
t('notices: held push names the owner command', () => {
  const r = L.notices([ev(3, 'push_held', 'the push of B waits for the owner: sensitive path', 'TB1')], 2, 'p');
  assert.ok(r.items[0].body.endsWith('board push approve B --owner'), r.items[0].body);
  const g = L.notices([ev(3, 'push_gated', 'odd text', 'TB1')], 2, 'p');
  assert.ok(g.items[0].body.endsWith('board push approve TB1 --owner'), g.items[0].body);
});
t('notices: a review that needs one more agent session', () => {
  const r = L.notices([ev(3, 'reviewer_wanted', 'nobody came to review A: open one more agent window', 'TA1')], 2, 'p');
  assert.strictEqual(r.items.length, 1);
  assert.ok(/open one more agent window/.test(r.items[0].body));
});
t('notices: plan submitted', () => {
  const r = L.notices([ev(3, 'plan_submitted', 'x')], 2, 'p');
  assert.strictEqual(r.items[0].body, 'Plan waiting for you: board plan show --owner, then approve the version it shows');
});
t('notices: pushes, reopened tasks and switches notify', () => {
  const r = L.notices([ev(5, 'project_resumed'), ev(4, 'project_paused'), ev(3, 'incomplete')], 2, 'p');
  assert.strictEqual(r.items.length, 3);
  assert.deepStrictEqual(r.items.map(i => i.body), ['e3', 'Project paused: the owner switched projects', 'Project resumed']);
  assert.strictEqual(L.notices([ev(3, 'push_pushed', 'the board pushed A (298a4c7)')], 2, 'p').items[0].body,
    'the board pushed A (298a4c7)');
});
t('notices: a proposed task names the approve command', () => {
  const r = L.notices([ev(3, 'add', 'A1 proposed TA2 "Goodbye"', 'TA2')], 2, 'p');
  assert.strictEqual(r.items[0].body, 'A1 proposed TA2 "Goodbye" - board approve TA2 --owner');
  assert.strictEqual(L.notices([ev(3, 'add', 'owner added TA3 "x"', 'TA3')], 2, 'p').items.length, 0);
});
t('notices: a new or returning agent pops up', () => {
  assert.strictEqual(L.notices([ev(3, 'agent_joined', 'A3 joined (claude), a new agent')], 2, 'p').items[0].body,
    'A3 joined (claude), a new agent');
  assert.strictEqual(L.notices([ev(3, 'agent_joined', 'A2 came back (claude) and continues its claimed work')], 2, 'p')
    .items.length, 1);
});
t('notices: more than 3 become one', () => {
  const r = L.notices([ev(6, 'done'), ev(5, 'done'), ev(4, 'done'), ev(3, 'done'), ev(2, 'done')], 1, 'p');
  assert.deepStrictEqual(r.items, [{ title: 'DMAOS · p', body: '5 updates on the board', tag: 'dmaos-burst' }]);
  assert.strictEqual(L.notices([ev(4, 'done'), ev(3, 'done'), ev(2, 'done')], 1, 'p').items.length, 3);
});
t('notices: resets when ids go backwards', () => {
  assert.deepStrictEqual(L.notices([ev(3, 'done'), ev(2, 'done')], 50, 'p'), { lastId: 3, items: [] });
});
t('notices: body is plain text', () => {
  assert.strictEqual(L.notices([ev(3, 'done', 'a & <b>')], 2, 'p').items[0].body, 'a & <b>');
});
t('notices: no project, title is DMAOS', () => {
  assert.strictEqual(L.notices([ev(3, 'done')], 2, undefined).items[0].title, 'DMAOS');
});
t('lockScreen: empty while the board is not locked', () => {
  assert.strictEqual(L.lockScreen(null), '');
  assert.strictEqual(L.lockScreen({ locked: false, reason: 'x' }), '');
});
t('lockScreen: no agent is blamed when none is known', () => {
  const h = L.lockScreen({ locked: true, reason: 'x', agent: null, unlock: 'u' });
  assert.ok(h.includes('Break-in detected') && !h.includes('Agent breached'));
  const c = L.lockScreen({ locked: true, reason: 'x', unlock: 'do this     (on your PC)' });
  assert.ok(c.includes('<code>do this</code>') && c.includes('(on your PC)'), 'only the command is in the box to copy');
});
t('lockScreen: facts and the unlock command, escaped', () => {
  const h = L.lockScreen({ locked: true, ts: '2026-12-22 22:00:00', reason: 'a <b>program', role: 'agent1', uid: 2001, pid: 7, ppid: 6, agent: 'agent1', socket: 'the processes', cmd: '', unlock: 'board meltdown clear --owner' });
  for (const x of ['Agent breached: agent1', 'The board is locked. Please unlock it with this command:', 'a &lt;b&gt;program', 'agent1 (uid 2001)', '7, started by 6', 'board meltdown clear --owner']) assert.ok(h.includes(x), x);
  assert.ok(!h.includes('<b>') && !h.includes('Command'));
});
t('stopped: silent while the board writes, else when it was last seen and what to do', () => {
  assert.strictEqual(L.stopped({ tz_minutes: 0 }), '');                      // the board's own page (no container of its own)
  assert.strictEqual(L.stopped({ board: { alive: true, seen: 5 } }), '');
  assert.match(L.stopped({ tz_minutes: 0, board: { alive: false, seen: 50400 } }), /stopped.*14:00.*docker compose restart dmaos/);
  assert.match(L.stopped({ board: { alive: false, seen: null } }), /docker compose run --rm setup/);
});

console.log('\n' + n + ' checks passed');
