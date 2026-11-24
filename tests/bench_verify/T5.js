// Check for benchmark task T5 (topoOrder in dashboard/lib.js). Run from bench/board_src: node ../verify/T5.js
const a = require('assert');
const L = require(process.cwd() + '/dashboard/lib.js');

a.strictEqual(typeof L.topoOrder, 'function', 'topoOrder must be exported');
const tasks = [
  { id: 'T10', needs: ['T2'] }, { id: 'T2', needs: [] }, { id: 'T1', needs: ['T9'] }, { id: 'T3', needs: ['T1', 'T2', 'T2'] },
  { id: 'T4', needs: ['T5'] }, { id: 'T5', needs: ['T4'] }, { id: 'T6', needs: ['T5'] }, { id: 'X' }, { id: 'T7', needs: ['T7'] },
];
const r = L.topoOrder(tasks);
a.deepStrictEqual(r.order, ['T1', 'T2', 'T3', 'T10', 'X'], 'order');
a.deepStrictEqual(r.blocked, ['T4', 'T5', 'T6', 'T7'], 'blocked');
a.deepStrictEqual(r.levels, { T1: 0, T2: 0, T3: 1, T10: 1, X: 0 }, 'levels');
a.deepStrictEqual(L.topoOrder([]), { order: [], blocked: [], levels: {} }, 'empty');
a.deepStrictEqual(L.topoOrder(undefined), { order: [], blocked: [], levels: {} }, 'missing');
const chain = L.topoOrder([{ id: 'T3', needs: ['T2'] }, { id: 'T2', needs: ['T1'] }, { id: 'T1', needs: [] }]);
a.deepStrictEqual(chain.levels, { T1: 0, T2: 1, T3: 2 }, 'chain levels');
a.deepStrictEqual(tasks[0], { id: 'T10', needs: ['T2'] }, 'the input is not changed');
console.log('T5 ok');
