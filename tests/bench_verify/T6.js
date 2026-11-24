// Check for benchmark task T6 (dashboard/timeline.js). Run from bench/board_src: node ../verify/T6.js
const a = require('assert');
const { buildTimeline } = require(process.cwd() + '/dashboard/timeline.js');

const events = [
  { ts: 100, actor: 'A1', kind: 'claim', task: 'T1' },
  { ts: 400, actor: 'A1', kind: 'submit', task: 'T1' },
  { ts: 150, actor: 'A2', kind: 'claim', task: 'T2' },
  { ts: 50, actor: 'owner', kind: 'add', task: 'T1' },
  { ts: 420, actor: 'A2', kind: 'test', task: 'T1' },
  { ts: 500, actor: 'A2', kind: 'fail', task: 'T1' },
  { ts: 450, actor: 'A1', kind: 'claim', task: 'T3' },
  { ts: 520, actor: 'A1', kind: 'msg', task: '' },
  { ts: 600, actor: 'A2', kind: 'done', task: 'T2' },
  { ts: 610, actor: 'A1', kind: 'release', task: 'T9' },
  { ts: 650, actor: 'A3', kind: 'claim', task: 'T4' },
  { ts: 650, actor: 'A3', kind: 'release', task: 'T4' },
];
const seg = (task, kind, start, end, open) => ({ task, kind, start, end, seconds: end - start, open });
a.deepStrictEqual(buildTimeline(events, 700), { lanes: [
  { agent: 'A1', busy: 550, segments: [seg('T1', 'work', 100, 400, false), seg('T3', 'work', 450, 700, true)] },
  { agent: 'A2', busy: 530, segments: [seg('T2', 'work', 150, 600, false), seg('T1', 'test', 420, 500, false)] },
  { agent: 'A3', busy: 0, segments: [seg('T4', 'work', 650, 650, false)] },
] });
a.deepStrictEqual(buildTimeline([], 10), { lanes: [] }, 'no events');
const pass = buildTimeline([{ ts: 1, actor: 'B', kind: 'test', task: 'T1' }, { ts: 9, actor: 'B', kind: 'pass', task: 'T1' }], 20);
a.deepStrictEqual(pass.lanes[0].segments, [seg('T1', 'test', 1, 9, false)], 'pass closes a test');
a.strictEqual(events[0].ts, 100, 'the input is not changed');
a.strictEqual(events.length, 12, 'the input is not changed');
console.log('T6 ok');
