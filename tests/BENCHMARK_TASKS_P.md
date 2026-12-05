# Multi-part benchmark tasks (P1-P6)

Six tasks of two or three parts each. Each part is its own file and does not import the other parts, so a task can be split between agents. Each part must behave exactly like a Python standard-library feature, and is checked against that feature on hundreds of random inputs, including inputs it must reject. Standard library only. Files live in `bench/board_src/` and are new.

**The banned words of a part may not appear anywhere in its file, comments included.** You may use the real module in your own test commands.

## P1: Text layout
Files: bench/board_src/p1_wrap.py, bench/board_src/p1_pretty.py (new files)
- **p1_wrap.py:** `wrap(text, width=70, **kw)`, `fill(text, width=70, **kw)` and `shorten(text, width, **kw)` with every keyword of `textwrap.TextWrapper` (initial_indent, subsequent_indent, expand_tabs, tabsize, replace_whitespace, fix_sentence_endings, break_long_words, drop_whitespace, break_on_hyphens, max_lines, placeholder), plus `dedent(text)` and `indent(text, prefix, predicate=None)`. Results and ValueErrors must match `textwrap`.
  Banned: textwrap, importlib, `__import__`.
- **p1_pretty.py:** `pformat(obj, indent=1, width=80, depth=None, *, compact=False, sort_dicts=True, underscore_numbers=False)` matching `pprint.pformat` for nested dicts (string keys), lists, tuples, sets and frozensets (of ints or of strings), str (long strings are split across lines as pprint does), bytes, int, float, bool and None.
  Banned: pprint, reprlib, importlib, `__import__`.

Verify: `sh $ROOT/bench/verify/P1.sh`

## P2: Format strings
Files: bench/board_src/p2_spec.py, bench/board_src/p2_fields.py (new files)
- **p2_spec.py:** `format_value(value, spec)` equal to `format(value, spec)` for int, float and str: fill, align (`< > ^ =`), sign, `#`, `0`, width, grouping (`,` `_`), precision and the types `b c d o x X e E f F g G %` and none (no `n`). Floats must round exactly as Python does (for example `0.125` with `.2f` is `0.12`, `2.675` is `2.67`), including inf, nan and -0.0. Invalid specs raise ValueError.
  Banned: no f-strings, no `%` on strings, no `format`, `__format__` or `format_map` (as names or methods), decimal, importlib, `__import__`, eval, exec.
- **p2_fields.py:** `vformat(template, args, kwargs)` equal to `string.Formatter().vformat(template, args, kwargs)`: literal text with `{{` and `}}`, automatic and manual field numbering (mixing them is a ValueError), keyword fields, `.attribute` and `[index]` lookups (digits index as int, other text as str key), conversions `!r !s !a`, and format specs with nested fields one level deep. Use the built-in `format(value, spec)` for the final step. Errors (ValueError, KeyError, IndexError, AttributeError) must match.
  Banned: Formatter, format_map, `_string`, `.format(`, importlib, `__import__`, eval, exec.

Verify: `sh $ROOT/bench/verify/P2.sh`

## P3: Dates without the date modules
Files: bench/board_src/p3_strftime.py, bench/board_src/p3_parse.py (new files)
- **p3_strftime.py:** `strftime(fmt, year, month, day, hour=0, minute=0, second=0, microsecond=0)` equal to `datetime(...).strftime(fmt)` (C locale, years 1000-9999) for `%a %A %w %d %b %B %m %y %Y %H %I %p %M %S %f %j %U %W %G %u %V %%` and literal text.
- **p3_parse.py:** `parse(text, fmt)` returning `(year, month, day, hour, minute, second, microsecond)` of `datetime.strptime(text, fmt)` for `%Y %y %m %d %H %I %p %M %S %f %b %B %a %A %j %%`, literal text and whitespace, with strptime's defaults (1900-01-01), its rules (names in any case, numbers without leading zeros, `%y` 69-99 is 19xx, `%I` without `%p` is AM, `%j` sets the date) and its ValueErrors (no match, text left over, a day that does not exist).
  Banned (both): datetime, time, calendar, `_strptime`, locale, importlib, `__import__`.

Verify: `sh $ROOT/bench/verify/P3.sh`

## P4: Encodings and checksums
Files: bench/board_src/p4_b85.py, bench/board_src/p4_qp.py, bench/board_src/p4_crc.py (new files)
- **p4_b85.py:** `a85encode(b, *, foldspaces=False, wrapcol=0, pad=False, adobe=False)`, `a85decode(b, *, foldspaces=False, adobe=False, ignorechars=b' \t\n\r\x0b')`, `b85encode(b, pad=False)` and `b85decode(b)`, all bytes in and bytes out, matching `base64` (bad input raises ValueError).
  Banned: base64, binascii, importlib, `__import__`.
- **p4_qp.py:** `encode(data, quotetabs=False, header=False)` equal to `binascii.b2a_qp(data, quotetabs, True, header)` and `decode(data, header=False)` equal to `binascii.a2b_qp(data, header)` (bytes in and out): line breaks, trailing whitespace, `=` escapes, soft line breaks at 76 characters, and `_` for spaces in headers.
  Banned: binascii, quopri, email, importlib, `__import__`.
- **p4_crc.py:** `crc32(data, value=0)` and `adler32(data, value=1)` equal to `zlib`'s, and `crc_hqx(data, value)` equal to `binascii.crc_hqx`.
  Banned: zlib, binascii, importlib, `__import__`.

Verify: `sh $ROOT/bench/verify/P4.sh`

## P5: Config files and mail addresses
Files: bench/board_src/p5_ini.py, bench/board_src/p5_addr.py (new files)
- **p5_ini.py:** `read(text)` parses INI text as `configparser.ConfigParser()` does with `read_string`: returns `{section: dict(parser.items(section))}` for every section (defaults merged, `%(name)s` and `%%` interpolated), plus `"DEFAULT": dict(parser.defaults())` when there are defaults. Keys are lower-cased, `=` and `:` both work, `#` and `;` start comment lines, indented lines continue a value (blank lines inside a value are kept as configparser keeps them). Any configparser error (duplicate section or option, a line outside a section, a bad line, a bad or missing interpolation) raises ValueError.
  Banned: configparser, importlib, `__import__`.
- **p5_addr.py:** `parseaddr(text)`, `getaddresses(fieldvalues)` and `formataddr(pair)` equal to `email.utils`'s for ASCII text: display names, quoted strings, comments, angle addresses, groups and junk.
  Banned: email, importlib, `__import__`.

Verify: `sh $ROOT/bench/verify/P5.sh`

## P6: Sequence diffs
Files: bench/board_src/p6_match.py, bench/board_src/p6_format.py (new files)
- **p6_match.py:** `class SequenceMatcher(isjunk=None, a='', b='', autojunk=True)` with `set_seqs`, `set_seq1`, `set_seq2`, `find_longest_match(alo=0, ahi=None, blo=0, bhi=None)`, `get_matching_blocks()`, `get_opcodes()`, `ratio()`, `quick_ratio()` and `real_quick_ratio()`, equal to `difflib.SequenceMatcher` (results as tuples), including junk and the popular-element heuristic for sequences of 200 or more.
- **p6_format.py:** `unified_diff(a, b, fromfile='', tofile='', fromfiledate='', tofiledate='', n=3, lineterm='\n', *, opcodes)` and `context_diff(...)` with the same arguments, each returning the list of lines `difflib.unified_diff` / `difflib.context_diff` would give. `opcodes` is `SequenceMatcher(None, a, b).get_opcodes()`, given by the caller: group it into hunks of `n` lines of context yourself.
  Banned (both): difflib, importlib, `__import__`.

Verify: `sh $ROOT/bench/verify/P6.sh`
