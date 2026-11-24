# Benchmark tasks

Ten independent tasks, used unchanged by every arm of the benchmark. Version 3 (2026-11-24: T7 to T10 added, each task is a `## T<N>:` heading so the board's brief can carry it with `--ctx`). Version 2: the first version's tasks were so small that one agent did all six in 20 seconds. These are sized so one agent needs several minutes for each.

- Agents work on a **copy** of the board's code in `bench/board_src/`, never on the live board in `DMAOS-staging/DMAOS/`. A broken edit then cannot stop the board the agents are using.
- `File` paths are relative to the project root `/workspace/oportunity-finder/`.
- Each Verify command runs a test script from `DMAOS-staging/DMAOS/tests/bench_verify/` (copied to `bench/verify/` by the setup). It prints `T<N> ok` when the task is done and fails with a message before that. **Do not edit the verify scripts.** You may read one to see exactly what is checked.
- No task needs another, and no two tasks touch the same file. Any order and any split between agents works.
- No task touches `board.py` or the review flow.
- Seven tasks are Python and three are JavaScript. Use the standard library only (no installs).

---

## T1: A cron-schedule parser for timed board jobs
File: bench/board_src/board_cron.py (new file)
Change: Write `parse_cron(expr)` and `next_run(expr, after)`.
- `parse_cron` takes the 5 standard fields (minute 0-59, hour 0-23, day of month 1-31, month 1-12, weekday 0-6 with Sunday 0; 7 also means Sunday). Each field may be `*`, a number, a range `A-B`, a step `*/S` or `A-B/S`, or a comma list of these. It returns a tuple of 5 sorted lists without duplicates.
- Extra spaces are allowed. A wrong field count, a value out of range, a backwards range, a step of 0 or any other syntax raises `ValueError`.
- `next_run` returns the first `datetime` strictly after `after` (seconds dropped) that matches.
- When both day of month and weekday are restricted (neither is `*`), a day matches if EITHER matches; otherwise both must match.
- If nothing matches within 5 years (for example 30 February), raise `ValueError`.
Verify: `sh /workspace/oportunity-finder/bench/verify/T1.sh`

## T2: HTTP Range header parsing for the dashboard server
File: bench/board_src/board_web.py
Change: Add an exception class `RangeNotSatisfiable(ValueError)` and a function `parse_range(header, size)` that returns a list of inclusive `(start, end)` byte ranges.
- A missing or empty header returns `None`, meaning serve the whole file.
- The unit `bytes=` is required, in any letter case. Comma-separated specs (spaces ignored) can be `a-b`, `a-` (to the end) or `-n` (the last n bytes; more than the size means the whole file). An end past the file is clipped to `size - 1`.
- A spec whose start is at or past `size`, or a suffix of `-0`, is unsatisfiable and skipped. When no spec is satisfiable, raise `RangeNotSatisfiable`. A file of size 0 satisfies nothing.
- Malformed input raises a plain `ValueError` (never `RangeNotSatisfiable`): wrong unit, an empty spec, letters, a backwards range, `-` alone, three numbers, or more than 10 specs.
- The result is sorted, and overlapping or touching ranges are merged (`0-9,5-20,21-30` gives `[(0, 30)]`).
Verify: `sh /workspace/oportunity-finder/bench/verify/T2.sh`

## T3: gitignore-style path patterns for the commit guard's allow list
File: bench/board_src/board_extra.py
Change: Add `path_matches(pattern, path)` and `filter_paths(patterns, paths)`.
- Paths: backslashes count as `/`, and a leading `./` or `/` is ignored.
- `*` matches within one folder level, `?` matches one character other than `/`, and `**` matches any number of whole folder levels, including none (`lib/**/a.py`, `**/test_*.py`, `dist/**`). Every other character, including `+ ( ) .`, matches itself.
- A pattern with no `/` except a trailing one matches at any depth (`*.py` matches `lib/a.py`, `docs` matches `x/docs/a.md`). A pattern with a `/` inside it, or a leading `/`, is anchored at the project root.
- A pattern that matches a folder also matches everything inside it. A trailing `/` (`build/`) matches folders only, so it never matches a file named `build`.
- `path_matches` returns `True` or `False`.
- `filter_paths` applies the patterns in order to each path. A pattern starting with `!` un-selects what it matches, and the last matching pattern wins. It returns the selected paths in their input order.
Verify: `sh /workspace/oportunity-finder/bench/verify/T3.sh`

## T4: Read pytest and unittest output so `board verify` can report counts and the failing line
File: bench/board_src/board_v3.py
Change: Add `summarize_test_output(text)`. It returns a dict with these keys: `tool` (`"pytest"`, `"unittest"` or `None`), `passed`, `failed`, `errors`, `skipped` (ints), `seconds` (float or `None`) and `failures` (a list of dicts with keys `test`, `kind` (`"failed"` or `"error"`), `file` and `line`).
- **pytest:** the counts and seconds come from the final summary line (`== 2 failed, 10 passed, 1 skipped, 1 error in 3.21s ==`; `error`/`errors` both count; words such as `warnings` or `xfailed` are ignored). `failures` lists the `FAILED` and `ERROR` lines of the short test summary, in order. `test` is the node id, and `file` is the part before the first `::`. `line` is the number in the LAST line of that test's traceback section that starts with `<file>:<number>:`, or `None` if there is none. A section starts with a header like `____ test_three ____`, `____ TestB.test_parse ____` (node id `...::TestB::test_parse`) or `____ ERROR at setup of test_db ____`.
- **unittest:** counts come from `Ran N tests in S s` and the closing `OK` / `OK (skipped=1)` / `FAILED (failures=1, errors=1, skipped=1)` line; passed is N minus the others. `failures` lists the `FAIL:` and `ERROR:` blocks in order. `test` is the text after `FAIL: ` or `ERROR: `, and `file` and `line` come from the LAST `File "...", line N` of that block.
- **Any other text** gives `tool` `None`, zero counts, `seconds` `None` and no failures.
Verify: `sh /workspace/oportunity-finder/bench/verify/T4.sh`

## T5: Dependency order for the dashboard's task graph
File: bench/board_src/dashboard/lib.js
Change: Add `topoOrder(tasks)` and export it in the `api` object. Tasks look like `{ id, needs }`, and `needs` may be missing.
- It returns `{ order, blocked, levels }`, where `order` lists every task that can run once its needs are done.
- Whenever several tasks are ready, take the lowest id first. Ids sort by their number (`T2` before `T10`); ids without a number come after, alphabetically.
- Needs that name a task not in the list are ignored, and duplicate needs count once.
- `blocked` lists, in the same id order, the tasks that can never run because of a cycle (a task needing itself included) or because they need such a task.
- `levels` maps each ordered id to 0 if it needs nothing that counts, otherwise to 1 more than the highest level it needs.
- An empty or missing list gives `{ order: [], blocked: [], levels: {} }`. The input must not be changed.
Verify: `sh /workspace/oportunity-finder/bench/verify/T5.sh`

## T6: An agent timeline (who worked on what, and when) for the dashboard
File: bench/board_src/dashboard/timeline.js (new file)
Change: Create `buildTimeline(events, now)`. Events look like `{ ts, actor, kind, task }`.
- Process events by `ts`; equal times keep their input order.
- `claim` opens a `work` segment for that actor and task. `test` opens a `test` segment.
- For the same actor and task, `submit`, `release` and `done` close the open `work` segment, `pass` and `fail` close the open `test` segment, and `done` also closes an open `test` segment.
- A closing event with nothing open, and any other kind of event, is ignored. A segment still open gets `end = now` and `open: true`.
- It returns `{ lanes }`: one lane per actor that has at least one segment, sorted by name, as `{ agent, busy, segments }`. `segments` are sorted by start, each shaped `{ task, kind, start, end, seconds, open }`, and `busy` is the sum of their seconds.
- Export it with `module.exports` when `module` exists, and as `window.BoardTimeline` in a browser (the same pattern as `lib.js`). The input must not be changed.
Verify: `sh /workspace/oportunity-finder/bench/verify/T6.sh`

## T7: Semantic versions and version ranges
File: bench/board_src/board_semver.py (new file)
Change: Write `parse_version(s)`, `compare(a, b)` and `satisfies(version, range)`.
- `parse_version` accepts `MAJOR.MINOR.PATCH` with an optional leading `v`, an optional `-prerelease` (dot-separated identifiers of letters, digits and `-`) and an optional `+build` part, which is ignored. It returns `(major, minor, patch, prerelease)`, where prerelease is a tuple in which all-digit identifiers become ints. Surrounding spaces are allowed.
- Leading zeros in numbers (also in numeric prerelease identifiers), missing or extra parts, empty identifiers and anything else raise `ValueError`.
- `compare` returns -1, 0 or 1 by semver precedence: numbers first; a version with a prerelease is lower than the same version without; prerelease identifiers compare left to right, numbers numerically, text by ASCII, numbers lower than text, and a shorter list is lower when all earlier identifiers are equal. Build metadata never counts.
- `satisfies` tests a range. `||` separates alternatives (any may match); inside an alternative, comparators separated by spaces must all match. A comparator is `>=`, `<=`, `>`, `<` or `=` followed by a full version, a bare full version (exact match), `^1.2.3` (at least that, below the next major; for `0.x` below the next minor; for `0.0.x` below the next patch), `~1.2.3` (at least that, below the next minor), a bare x-range `1.2.x` or `1.x`, or `*` (anything).
- Plain precedence decides prerelease versions (no special prerelease rule).
- An empty range or empty alternative, a partial version after `^`, `~` or an operator, an x-range with an operator, a lone operator and any other token raise `ValueError`.
Verify: `sh /workspace/oportunity-finder/bench/verify/T7.sh`

## T8: Human durations for timeouts and reports
File: bench/board_src/board_duration.py (new file)
Change: Write `parse_duration(text)` and `format_duration(seconds)`.
- `parse_duration` returns seconds as a number. It accepts amounts with units `d`, `h`, `m`, `s` and `ms` in any letter case, with optional spaces between parts and decimals allowed (`90s`, `1h30m`, `2d 3h`, `1.5h`, `250ms`). Each unit may appear at most once, in any order.
- It also accepts ISO 8601 durations of the form `P[nD][T[nH][nM][nS]]` (`PT1H30M`, `P1DT2H`, `PT0.5S`), also in lower case. At least one part is needed, and a `T` needs a time part after it.
- A number without a unit, an unknown unit, a sign, a repeated unit, text left over, `P` or `PT` alone, hours before the `T` and days after it raise `ValueError`.
- `format_duration` rounds to whole seconds and writes the non-zero parts as `1d 2h 3m 4s`, separated by single spaces; zero gives `0s`. A negative number or a non-number raises `ValueError`.
Verify: `sh /workspace/oportunity-finder/bench/verify/T8.sh`

## T9: CSV import and export for the dashboard
File: bench/board_src/dashboard/csv.js (new file)
Change: Write `parseCSV(text, opts)`, `toCSV(rows)` and `toObjects(text)`, exported with `module.exports` when `module` exists and as `window.BoardCSV` in a browser.
- `parseCSV` returns an array of rows (arrays of strings). The separator is `,` unless `opts.sep` says otherwise, and rows end with LF or CRLF; a final line ending adds no row, and empty input gives `[]`.
- A field that starts with `"` is quoted: it may contain separators and line breaks, and `""` inside it is one `"`. Any other `"` is a literal character.
- An unterminated quoted field, or text right after a closing quote (other than a separator or line end), throws an `Error`.
- `toCSV` joins rows with CRLF and fields with `,`. `null` and `undefined` become empty, and other values use `String()`. A field containing `,`, `"`, CR or LF, or starting or ending with whitespace, is quoted with inner `"` doubled. `toCSV([])` is `''`.
- `toObjects` uses the first row as the header and returns one object per later row. Missing cells are `''` and extra cells are ignored; input with no data rows gives `[]`.
Verify: `sh /workspace/oportunity-finder/bench/verify/T9.sh`

## T10: A small Markdown renderer for task briefs on the dashboard
File: bench/board_src/board_markdown.py (new file)
Change: Write `render(md)`, returning HTML for this subset, with the blocks joined by `\n`.
- **Headings:** `#` to `######` followed by a space give `<h1>` to `<h6>`; anything else starting with `#` is text.
- **Paragraphs:** consecutive text lines, each stripped, joined with one space into `<p>`. A blank line ends a paragraph or a list.
- **Lists:** lines starting with `- ` or `* ` are `<ul>` items, and lines starting with `1. ` (any number) are `<ol>` items. A list line ends the paragraph before it, and switching kind closes one list and opens the other. The output is `<ul>`, each `<li>...</li>` and `</ul>`, each on its own line.
- **Code blocks:** a line starting with three backticks opens a fenced block (an optional word after them gives `class="language-WORD"` on `<code>`). It runs to the next fence line or the end of the text, and is output as `<pre><code>...</code></pre>`, with every line kept, followed by `\n`, escaped, and nothing inside formatted.
- **Inline (headings, paragraphs and list items):** backtick spans become `<code>` (escaped, nothing formatted inside); `**x**` becomes `<strong>`; `*x*` becomes `<em>`; `[text](url)` becomes `<a href="url">text</a>`.
- **Links:** the url may be `http://`, `https://`, `/...`, `#...` or a relative path without a scheme. Any other url (`javascript:`) gives the text alone.
- **Escaping:** `&`, `<`, `>` and `"` are escaped everywhere outside the generated tags, urls included. Empty or blank input gives `''`.
Verify: `sh /workspace/oportunity-finder/bench/verify/T10.sh`
