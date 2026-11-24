// Check for benchmark task T9 (dashboard/csv.js). Run from bench/board_src: node ../verify/T9.js
const a = require('assert');
const C = require(process.cwd() + '/dashboard/csv.js');
const p = C.parseCSV;

a.deepStrictEqual(p('a,b,c\n1,2,3\n'), [['a', 'b', 'c'], ['1', '2', '3']], 'basic, trailing newline adds no row');
a.deepStrictEqual(p('a,b\r\n1,2'), [['a', 'b'], ['1', '2']], 'CRLF');
a.deepStrictEqual(p('"x, y",z\n"he said ""hi""",2'), [['x, y', 'z'], ['he said "hi"', '2']], 'quotes');
a.deepStrictEqual(p('"multi\nline",ok'), [['multi\nline', 'ok']], 'newline inside quotes');
a.deepStrictEqual(p('a,,c\n,\n'), [['a', '', 'c'], ['', '']], 'empty fields');
a.deepStrictEqual(p(''), [], 'empty input');
a.deepStrictEqual(p('a;b;"c;d"', { sep: ';' }), [['a', 'b', 'c;d']], 'other separator');
a.deepStrictEqual(p('a,b"c'), [['a', 'b"c']], 'a quote inside an unquoted field is literal');
a.deepStrictEqual(p('"",x'), [['', 'x']], 'empty quoted field');
a.throws(() => p('a,"b'), Error, 'unterminated quote');
a.throws(() => p('"a"b,c'), Error, 'text after a closing quote');

const t = C.toCSV;
a.strictEqual(t([['a', 'b,c'], ['say "x"', ' pad'], ['l1\nl2', '']]), 'a,"b,c"\r\n"say ""x"""," pad"\r\n"l1\nl2",');
a.strictEqual(t([]), '');
a.strictEqual(t([[1, null, undefined, true]]), '1,,,true', 'numbers, null, undefined and booleans');
const rows = [['id', 'note'], ['1', 'a, "b"\r\nc'], ['2', ''], ['3', 'end ']];
a.deepStrictEqual(p(t(rows)), rows, 'round trip');

const o = C.toObjects;
a.deepStrictEqual(o('name,age\nann,3\nbo,4\n'), [{ name: 'ann', age: '3' }, { name: 'bo', age: '4' }]);
a.deepStrictEqual(o('a,b\n1\n1,2,3'), [{ a: '1', b: '' }, { a: '1', b: '2' }], 'missing cells are empty, extra ignored');
a.deepStrictEqual(o(''), []);
a.deepStrictEqual(o('h1,h2\n'), []);
console.log('T9 ok');
