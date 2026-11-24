// Check for warm-benchmark task W3 (dashboard/natsort.js). Run from bench/board_src: node ../verify/W3.js
const a = require('assert');
const { naturalCompare: c, sortBy } = require(process.cwd() + '/dashboard/natsort.js');
const s = (xs) => xs.slice().sort(c);
a.deepStrictEqual(s(['T10', 'T2', 't1', 'T1']), ['T1', 't1', 'T2', 'T10']);
a.deepStrictEqual(s(['file10.txt', 'file2.txt', 'file1.txt']), ['file1.txt', 'file2.txt', 'file10.txt']);
a.deepStrictEqual(s(['a01', 'a1', 'a001']), ['a1', 'a01', 'a001'], 'equal numbers: shorter digits first');
a.deepStrictEqual(s(['x2y10', 'x2y9', 'x10y1']), ['x2y9', 'x2y10', 'x10y1']);
a.deepStrictEqual(s(['a', '', '1']), ['', '1', 'a'], 'empty first, digits before letters');
a.strictEqual(c('abc', 'abc'), 0);
a.ok(c('B', 'a') > 0, 'case-insensitive first');
const items = [{ id: 'T10' }, { id: 'T2' }, { id: 'T2', n: 2 }];
a.deepStrictEqual(sortBy(items, 'id'), [{ id: 'T2' }, { id: 'T2', n: 2 }, { id: 'T10' }], 'stable');
a.deepStrictEqual(items[0], { id: 'T10' }, 'the input is not changed');
a.deepStrictEqual(sortBy(['b10', 'b9']), ['b9', 'b10'], 'no key: the items themselves');
console.log('W3 ok');
