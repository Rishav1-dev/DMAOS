# Extra-large benchmark tasks

Eight more large tasks, same rules as `BENCHMARK_TASKS_LARGE.md`. Each must behave exactly like a Python standard-library module, and is checked against that module on hundreds of random inputs. One file each. Standard library only.

**The banned words below may not appear anywhere in the file, comments included.** You may use the real module in your own test commands.

## X1: CSV reading and writing
File: bench/board_src/board_csvpy.py (new file)
Change: Write `writer(rows, delimiter=",")`, which returns the text, and `reader(text, delimiter=",")`, which returns a list of rows. Both must match Python's `csv` module with its default (excel) dialect:
- **`writer`:** minimal quoting (a field is quoted when it holds the delimiter, a quote, CR or LF), quotes doubled inside quoted fields, and every row ends with `\r\n`.
- **`reader`:** text read with `newline=""`, including quoted fields with line breaks, and csv's handling of stray quotes in unquoted fields.

Banned: csv, importlib, `__import__`.
Verify: `sh /workspace/oportunity-finder/bench/verify/X1.sh`

## X2: IP addresses and networks
File: bench/board_src/board_ip.py (new file)
Change: Write three functions, all matching Python's `ipaddress`:
- `normalize(addr)`: the canonical text of an IPv4 or IPv6 address, like `str(ipaddress.ip_address(addr))`. For IPv6, that's lower case and the longest run of zero groups compressed to `::`.
- `network(cidr, strict=True)`: returns `(network address, prefix length, number of addresses)`. With `strict=True`, host bits set raise `ValueError`.
- `contains(network, addr)`: returns `True` or `False`.

Invalid input raises `ValueError`, including leading zeros in IPv4 parts.
Banned: ipaddress, socket, importlib, `__import__`.
Verify: `sh /workspace/oportunity-finder/bench/verify/X2.sh`

## X3: URL splitting and quoting
File: bench/board_src/board_url.py (new file)
Change: Write four functions, each matching Python's `urllib.parse` exactly:
- `urlsplit(url)`, returning a 5-tuple;
- `urlunsplit(parts)`;
- `quote(s, safe="/")`;
- `unquote(s)`, where invalid `%` sequences are kept as they are.

Banned: urllib, importlib, `__import__`, and importing the http module (the word http itself is fine).
Verify: `sh /workspace/oportunity-finder/bench/verify/X3.sh`

## X4: Exact fractions
File: bench/board_src/board_frac.py (new file)
Change: Write a class `Frac` that behaves like `fractions.Fraction` for the following:
- **Construction:** `Frac(n, d=1)` for ints, always reduced, with the sign on the numerator; `Frac(1, 0)` raises `ZeroDivisionError`. `Frac("3/4")`, `Frac("-2")`, `Frac("0.75")` and `Frac("1e2")` are accepted, with surrounding spaces allowed; bad text raises `ValueError`.
- **Attributes:** `.numerator` and `.denominator`.
- **Arithmetic:** `+ - * /` with Fracs and ints on either side; dividing by zero raises `ZeroDivisionError`.
- **Comparisons:** `== < <= > >=`, including against ints.
- **Text:** `str()` gives `"3/4"`, or `"2"` when the denominator is 1.

Banned: fractions, decimal, importlib, `__import__`.
Verify: `sh /workspace/oportunity-finder/bench/verify/X4.sh`

## X5: Statistics
File: bench/board_src/board_stats.py (new file)
Change: Write `mean`, `median`, `median_low`, `median_high`, `mode`, `pstdev`, `pvariance`, `stdev`, `variance` and `quantiles(data, n=4)`.
- Results must match Python's `statistics` module within 1e-9 relative, and the int versus float type must match where `statistics` keeps ints.
- `mode` returns the first of equally common values.
- `quantiles` uses the default "exclusive" method.
- Empty data (and fewer than 2 points for `stdev`, `variance` and `quantiles`) raises `ValueError`.

Banned: statistics, numpy, importlib, `__import__`.
Verify: `sh /workspace/oportunity-finder/bench/verify/X5.sh`

## X6: Templates with $ placeholders
File: bench/board_src/board_template.py (new file)
Change: Write `substitute(template, mapping)` and `safe_substitute(template, mapping)`, matching Python's `string.Template` exactly:
- placeholders are `$name` and `${name}`, where a name is letters, digits and `_` and doesn't start with a digit;
- `$$` is a literal `$`;
- a missing key raises `KeyError` in `substitute` and is left as written in `safe_substitute`;
- an invalid placeholder raises `ValueError` in `substitute` and is left as written in `safe_substitute`.

Banned: the word Template, `import string`, `from string`, importlib, `__import__`.
Verify: `sh /workspace/oportunity-finder/bench/verify/X6.sh`

## X7: Shell-style wildcards
File: bench/board_src/board_glob.py (new file)
Change: Write `match(name, pattern)`, which must return exactly what `fnmatch.fnmatchcase(name, pattern)` returns, and `filter(names, pattern)`, which keeps the matching names in order.
- Wildcards: `*`, `?`, `[seq]`, `[!seq]` and ranges.
- A `]` right after `[` or `[!` is a literal.
- An unclosed `[` is a literal.
- A `\` has no special meaning.

Banned: fnmatch, glob, importlib, `__import__`. (`re` is allowed.)
Verify: `sh /workspace/oportunity-finder/bench/verify/X7.sh`

## X8: ISO 8601 dates
File: bench/board_src/board_isodate.py (new file)
Change: Write three functions:
- `iso_week(year, month, day)`: returns `(ISO year, week, weekday 1-7)`, like `date.isocalendar()`.
- `weekday(year, month, day)`: returns 1 for Monday up to 7.
- `parse_date(text)`: returns `(year, month, day)` for `YYYY-MM-DD`, `YYYYMMDD`, week dates `YYYY-Www-D` and ordinal dates `YYYY-DDD`. Anything invalid raises `ValueError`, including impossible dates, week 53 in a 52-week year, weekday 8, day 366 in a common year, and missing leading zeros.

Banned: datetime, calendar, time (as words), importlib, `__import__`.
Verify: `sh /workspace/oportunity-finder/bench/verify/X8.sh`
