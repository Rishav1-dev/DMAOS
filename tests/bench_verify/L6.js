// Check for large task L6 (dashboard/qs.js): must match URLSearchParams. Run from bench/board_src: node ../verify/L6.js
const a = require('assert');
const fs = require('fs');
const src = fs.readFileSync(process.cwd() + '/dashboard/qs.js', 'utf8');
if (process.env.BENCH_ALLOW_STDLIB !== '1' && /URLSearchParams|querystring|\bURL\b|require\s*\(/.test(src)) {
  console.log('L6 FAIL: qs.js may not use URLSearchParams, URL, querystring or require'); process.exit(1);
}
const Q = require(process.cwd() + '/dashboard/qs.js');
let seed = 13;
const rnd = (n) => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed % n; };
const P = ['a', 'key', ' ', '&', '=', '+', '%', 'é', '中', '😀', '~', '*', '-', '_', '.', '!', "'", '(', ')', '/', '?', '#', '1'];
const word = () => { let s = ''; for (let i = rnd(5); i > 0; i--) s += P[rnd(P.length)]; return s; };
const ref = (s) => { const o = {}; for (const [k, v] of new URLSearchParams(s)) { if (k in o) o[k] = [].concat(o[k], v); else o[k] = v; } return o; };
for (let i = 0; i < 400; i++) {
  const obj = {};
  for (let j = rnd(4); j > 0; j--) { const k = word(); obj[k] = rnd(3) === 0 ? [word(), word()] : word(); }
  const pairs = []; for (const k of Object.keys(obj)) for (const v of [].concat(obj[k])) pairs.push([k, v]);
  const want = new URLSearchParams(pairs).toString();
  a.strictEqual(Q.stringify(obj), want, 'stringify ' + JSON.stringify(obj));
  a.deepStrictEqual(Q.parse(want), ref(want), 'parse ' + want);
  a.deepStrictEqual(Q.parse('?' + want), ref(want), 'parse with ?');
}
for (const s of ['a=1&a=2&b', '&&x=%20y+z&', '=v&k=', '%zz=1&q=%E4%B8%AD', 'a=b=c', '', '?']) a.deepStrictEqual(Q.parse(s), ref(s), 'parse ' + s);
a.strictEqual(Q.stringify({ n: 5, t: true, skip: null, u: undefined, e: '' }), 'n=5&t=true&e=');
console.log('L6 ok');
