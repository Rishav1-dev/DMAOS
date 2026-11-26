# Big benchmark tasks (G1 to G10)

Ten big tasks, each a faithful reimplementation of part of Python's standard library. Every check compares the code against the real module on hundreds of random inputs.

**Rules:**
- One file each, all in `bench/board_src/`, and no task needs another.
- The checks are in `bench/verify/G<N>.py`. You may read them; never edit them.
- **Only importing is banned.** The file may not `import` (or `from ... import`) the modules listed for its task, and may not use `eval`, `exec`, `__import__` or `importlib`. Any word, name or string is fine, including the names of the banned modules.
- Wherever the real module raises its own error type (zlib.error, re.error, struct.error, TokenError, IndentationError and so on), raise `ValueError`. Errors that are already ValueError or TypeError stay as they are.
- You may run the real module in your own test commands to compare behaviour.

## G1: DEFLATE decompression
File: bench/board_src/board_inflate.py (new file)
Change: Write `inflate(data)` (raw DEFLATE, as made by zlib with wbits -15) and `zlib_decompress(data)` (with the zlib header and the Adler-32 check).
- Both must give back exactly the original bytes, for stored, fixed-Huffman and dynamic-Huffman blocks at every level and strategy.
- A truncated stream, a bad header, a bad block or a wrong checksum raises `ValueError`.

Not importable: zlib, gzip, zipfile, bz2, lzma, shutil, tarfile.
Verify: `sh /workspace/oportunity-finder/bench/verify/G1.sh`

## G2: A regular-expression engine
File: bench/board_src/board_regex.py (new file)
Change: Write `search(pattern, text)`, which returns the `(start, end)` span of the leftmost match exactly as `re.search` finds it, or `None`; and `fullmatch(pattern, text)`, which returns `True` or `False`.
- Syntax: literals, `.`, classes (`[ab]`, `[^a]`, `[a-c]`), `\d`, `\w`, `\s`, escaped characters, groups `( )`, alternation `|`, anchors `^` and `$`.
- Quantifiers: `*`, `+`, `?`, `{m}`, `{m,n}` and `{m,}`, plus the lazy forms `*?`, `+?` and `??`.
- Use the same backtracking preferences as `re`, so the spans match.
- An invalid pattern raises `ValueError`.

Not importable: re, sre_compile, sre_parse, regex, fnmatch.
Verify: `sh /workspace/oportunity-finder/bench/verify/G2.sh`

## G3: A TOML parser
File: bench/board_src/board_toml.py (new file)
Change: Write `loads(text)`, which returns exactly what `tomllib.loads` returns (types included) for TOML without dates. Invalid documents raise `ValueError`. The parser must handle:
- **Keys:** bare, quoted and dotted keys.
- **Strings:** basic strings with escapes, literal strings, and multi-line strings of both kinds (including line-ending backslashes).
- **Numbers:** ints in decimal, hex, octal and binary with underscores; floats including exponents and `inf`.
- **Other values:** booleans, arrays (nested, multi-line, trailing commas) and inline tables.
- **Tables:** `[table]` and `[[array of tables]]` headers, and comments.
- **Errors:** duplicate and redefined keys, among others.

Not importable: tomllib, tomli, toml, configparser, json, ast.
Verify: `sh /workspace/oportunity-finder/bench/verify/G3.sh`

## G4: Binary packing
File: bench/board_src/board_struct.py (new file)
Change: Write `pack(fmt, *values)`, `unpack(fmt, data)` and `calcsize(fmt)`, matching `struct` exactly on this machine (x86_64 Linux).
- Byte orders: `@`, `=`, `<`, `>` and `!`. Native `@` includes alignment.
- Codes: `x c b B ? h H i I q Q f d s`, with counts such as `3h` and `10s`.
- Whatever `struct` rejects raises `ValueError`.

Not importable: struct, ctypes, array, numpy, pickle, marshal.
Verify: `sh /workspace/oportunity-finder/bench/verify/G4.sh`

## G5: SHA-256, HMAC and PBKDF2
File: bench/board_src/board_sha.py (new file)
Change: Write `sha256(data)` (a hex string), `sha256_digest(data)` (bytes), `hmac_sha256(key, msg)` (a hex string) and `pbkdf2_hmac_sha256(password, salt, iterations, dklen=None)` (bytes).
- They must match hashlib and hmac exactly.
- A str instead of bytes raises `TypeError`; fewer than 1 iteration or a dklen below 1 raises `ValueError`.

Not importable: hashlib, hmac, _sha256, _hashlib, secrets, ssl, crypt.
Verify: `sh /workspace/oportunity-finder/bench/verify/G5.sh`

## G6: Text wrapping
File: bench/board_src/board_textwrap.py (new file)
Change: Write `wrap`, `fill`, `shorten`, `dedent` and `indent`, exactly like `textwrap`.
- `wrap` and `fill` must support `width`, `initial_indent`, `subsequent_indent`, `break_long_words` and `break_on_hyphens`, with textwrap's defaults for everything else. That includes its word-splitting rules for hyphens and its whitespace handling.
- `shorten` uses the default placeholder ` [...]`.
- A width of 0 or less raises `ValueError`.

Not importable: textwrap, pprint.
Verify: `sh /workspace/oportunity-finder/bench/verify/G6.sh`

## G7: A Python tokenizer
File: bench/board_src/board_tokenize.py (new file)
Change: Write `tokens(source)`, which returns a list of `(type name, string, (start row, start col), (end row, end col))` exactly as `tokenize.generate_tokens` gives them, with the names from `tokenize.tok_name`.
- It must produce the same token stream: NEWLINE versus NL, INDENT and DEDENT, COMMENT, strings with prefixes and triple quotes, every number form, all operators, line continuations, and ENDMARKER.
- An unterminated string or bracket, or a bad dedent, raises `ValueError`.

Not importable: tokenize, token, ast, parser, codeop, keyword.
Verify: `sh /workspace/oportunity-finder/bench/verify/G7.sh`

## G8: Ascii85 and Base85
File: bench/board_src/board_b85.py (new file)
Change: Write `a85encode(data, foldspaces=False, pad=False, adobe=False)`, `a85decode(data, foldspaces=False, adobe=False)`, `b85encode(data, pad=False)` and `b85decode(data)`.
- They take and return bytes, and must match `base64` exactly.
- Invalid input raises `ValueError`.

Not importable: base64, binascii, codecs.
Verify: `sh /workspace/oportunity-finder/bench/verify/G8.sh`

## G9: Text calendars
File: bench/board_src/board_cal.py (new file)
Change: Write five functions, matching `calendar` exactly for years 1 to 9999:
- `formatmonth(year, month, w=0, l=0, firstweekday=0)`, like `calendar.TextCalendar(firstweekday).formatmonth(...)`;
- `formatyear(year, w=2, l=1, c=6, m=3, firstweekday=0)`;
- `isleap(year)`;
- `monthrange(year, month)`;
- `weekday(year, month, day)`.

English month and day names, as in the C locale.
Not importable: calendar, datetime, time, locale.
Verify: `sh /workspace/oportunity-finder/bench/verify/G9.sh`

## G10: The normal distribution
File: bench/board_src/board_normal.py (new file)
Change: Write a class `NormalDist(mu=0.0, sigma=1.0)` matching `statistics.NormalDist`. It needs:
- **Properties:** `mean`, `stdev`, `variance`, `median` and `mode`.
- **Methods:** `pdf`, `cdf`, `inv_cdf`, `zscore`, `quantiles(n=4)`, `overlap(other)`, and the classmethod `from_samples`.
- **Arithmetic and comparison:** `+ - * /` with numbers on either side, `+` and `-` between two distributions, and `==`.
- **Accuracy:** values must match within 1e-9 relative (`overlap` within 1e-7).
- **Errors:** a negative sigma, a `pdf` with sigma 0, `inv_cdf` outside (0, 1), and `from_samples` with fewer than 2 values raise `ValueError`.

`math` is allowed. Not importable: statistics, numpy, scipy.
Verify: `sh /workspace/oportunity-finder/bench/verify/G10.sh`
