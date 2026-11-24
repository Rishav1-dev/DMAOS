// Check for warm-benchmark task W4 (dashboard/color.js). Run from bench/board_src: node ../verify/W4.js
const a = require('assert');
const C = require(process.cwd() + '/dashboard/color.js');
a.deepStrictEqual(C.parseHex('#1e90ff'), { r: 30, g: 144, b: 255 });
a.deepStrictEqual(C.parseHex('FFF'), { r: 255, g: 255, b: 255 });
for (const bad of ['#12345', 'zzzzzz', '#ggg', '', '#1234567']) a.throws(() => C.parseHex(bad), Error, bad);
a.strictEqual(C.toHex({ r: 30, g: 144, b: 255 }), '#1e90ff');
a.strictEqual(C.toHex({ r: 300, g: -5, b: 127.6 }), '#ff0080', 'clamped and rounded');
a.strictEqual(C.contrast('#000000', '#ffffff'), 21);
a.strictEqual(C.contrast('#ffffff', '#000000'), 21);
a.strictEqual(C.contrast('#777777', '#ffffff'), 4.48);
a.strictEqual(C.contrast('#1e90ff', '#1e90ff'), 1);
a.strictEqual(C.textColor('#ffff00'), '#000000');
a.strictEqual(C.textColor('#000080'), '#ffffff');
a.strictEqual(C.textColor('#777777'), '#000000');
a.strictEqual(C.mix('#000000', '#ffffff', 0.5), '#808080');
a.strictEqual(C.mix('#000000', '#ffffff', 0), '#000000');
a.throws(() => C.mix('#000', '#fff', 1.5), Error);
console.log('W4 ok');
