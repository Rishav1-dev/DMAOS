# Large benchmark tasks

Six large tasks, each a real reimplementation that is checked against the reference library on hundreds of random inputs. Same rules as `BENCHMARK_TASKS.md`: one file each, no task needs another, `File` paths are relative to `/workspace/oportunity-finder/`, the Verify command prints `L<N> ok`, and the check scripts must not be edited. Standard library only.

**Each check rejects a file that contains the banned words below anywhere, comments and docstrings included.** You may use the real library freely in your own test commands to compare behaviour; just not inside the file.

## L1: A JSON encoder and decoder
File: bench/board_src/board_json.py (new file)
Change: Write `dumps(obj)` and `loads(text)` without the json module.
- `dumps` must return exactly what Python's `json.dumps(obj)` returns with default settings, for None, bools, ints, floats (`repr` form), strings (ASCII-escaped like json: `\"`, `\\`, `\n`, `\uXXXX`, surrogate pairs above U+FFFF), lists and dicts with string keys.
- `loads` must return what `json.loads` returns for any valid JSON (whitespace allowed around tokens), including the right int versus float type. Invalid JSON raises `ValueError`: trailing commas, extra data, leading zeros, a bare `-`, raw control characters inside strings, single quotes, bad escapes and so on.
- **Banned words in the file:** json, ast, eval, exec, compile, pickle, marshal, importlib, `__import__`.
Verify: `sh /workspace/oportunity-finder/bench/verify/L1.sh`

## L2: An arithmetic expression evaluator
File: bench/board_src/board_expr.py (new file)
Change: Write `evaluate(expr, names=None)`, returning exactly what Python would compute for the expression.
- **Syntax:** int and decimal literals, names looked up in `names`, `+ - * / // % **`, unary `+` and `-`, parentheses, and the functions `abs(x)`, `round(x)` or `round(x, n)`, `min(a, b, ...)` and `max(a, b, ...)` (at least two arguments each).
- **Python's precedence and associativity:** `**` is right-associative and binds tighter than a unary minus on its left (`-2 ** 2` is -4), but `2 ** -1` works.
- **Results:** must match Python exactly, int versus float type included. Division or modulo by zero raises `ZeroDivisionError`.
- **Errors:** a syntax error, an unknown name, a wrong number of function arguments or any other character raises `ValueError`.
- **Banned words in the file:** eval, exec, compile, ast, importlib, `__import__`.
Verify: `sh /workspace/oportunity-finder/bench/verify/L2.sh`

## L3: Base64, URL-safe Base64 and Base32 codecs
File: bench/board_src/board_codec.py (new file)
Change: Write `b64encode`, `b64decode`, `b64url_encode`, `b64url_decode`, `b32encode` and `b32decode`. Encoders take bytes and return str; decoders take str and return bytes.
- **Encoders:** output must equal Python's `base64.b64encode`, `urlsafe_b64encode` and `b32encode` (decoded to str, with padding).
- **Decoders are strict:**
  - The length must be a multiple of 4 (Base32: 8), and only the alphabet's characters are allowed.
  - For Base64, `=` may appear only at the end, at most twice. For URL-safe Base64, `-` and `_` replace `+` and `/`, and `+` or `/` are errors. For Base32, only upper-case letters `A`–`Z` and digits `2`–`7` are allowed, with `=` padding at the end.
  - Anything else raises `ValueError`.
- **Banned words in the file:** base64, binascii, codecs, importlib, `__import__`.
Verify: `sh /workspace/oportunity-finder/bench/verify/L3.sh`

## L4: Unified diffs: make and apply
File: bench/board_src/board_patch.py (new file)
Change: Write `make_patch(a, b)` and `apply_patch(a, patch)`. `a` and `b` are lists of lines (strings without newlines), and a patch is a unified-diff string whose lines are joined by `\n`.
- **`make_patch`:** writes a `--- a` / `+++ b` header and hunks `@@ -start,count +start,count @@` with 3 lines of context, like `difflib.unified_diff(a, b, "a", "b", lineterm="")`. It must be minimal: no more added plus removed lines than difflib produces (a longest-common-subsequence diff is). No change gives `""`.
- **`apply_patch`:** applies a patch made by `make_patch` or by difflib, including counts left out (`@@ -3 +3 @@`) and zero-length ranges, and returns the new list.
- **Strict:** context and removed lines must match the base exactly at the stated positions, or it raises `ValueError`.
- **Banned words in the file:** difflib, subprocess, importlib, `__import__`.
Verify: `sh /workspace/oportunity-finder/bench/verify/L4.sh`

## L5: Shell-style splitting and quoting
File: bench/board_src/board_shlex.py (new file)
Change: Write `split(s)`, `quote(s)` and `join(words)`. They must behave exactly like Python's `shlex.split(s)` (POSIX mode, no comments), `shlex.quote` and `shlex.join`.
- `split` must get every case right: whitespace (spaces, tabs, newlines), single quotes, double quotes, backslash escapes outside and inside double quotes, and adjacent quoted parts joined into one word.
- An unterminated quote or a trailing backslash raises `ValueError`.
- **Banned words in the file:** shlex (as a word; the file name is fine), subprocess, importlib, `__import__`.
Verify: `sh /workspace/oportunity-finder/bench/verify/L5.sh`

## L6: Query strings for the dashboard
File: bench/board_src/dashboard/qs.js (new file)
Change: Write `parse(qs)` and `stringify(obj)`, exported with `module.exports`.
- **`stringify`:** one `key=value` pair per value, keys in insertion order, arrays giving several pairs. `null` and `undefined` values are skipped, and other values use `String()`. The result must equal `new URLSearchParams(pairs).toString()`: form encoding, so space becomes `+`, only letters, digits and `* - . _` are kept, and everything else is percent-encoded as upper-case UTF-8.
- **`parse`:** ignores one leading `?`, splits on `&` (empty pieces are skipped) and splits each pair on its first `=` (a missing value is `''`). It decodes like URLSearchParams: `+` is a space, and invalid `%` sequences are kept as they are. A repeated key gives an array of its values in order.
- **Banned in the file:** URLSearchParams, URL, querystring, require(.
Verify: `sh /workspace/oportunity-finder/bench/verify/L6.sh`
