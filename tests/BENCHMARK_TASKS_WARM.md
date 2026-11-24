# Warm-agent benchmark tasks

Four new tasks for agents that already did one benchmark job (their tools, instructions and history are already loaded). Same rules as `BENCHMARK_TASKS.md`: one file each, no task needs another, `File` paths are relative to `/workspace/oportunity-finder/`, the Verify command prints `W<N> ok`, and the check scripts must not be edited.

## W1: Slugs for task titles and file names
File: bench/board_src/board_slug.py (new file)
Change: Write `slugify(text, max_len=40)` and `unique_slug(text, taken, max_len=40)`.
- `slugify`: NFKD-normalize and drop non-ASCII characters, lower-case, turn every run of characters other than `a-z0-9` into one `-`, and strip `-` at both ends. If the result is longer than `max_len`, cut it to `max_len` and then back to its last `-` if there is one (stripping `-` again). An empty result gives `"untitled"`. A `max_len` below 1 raises `ValueError`.
- `unique_slug`: the slug if it is not in `taken`; otherwise the first free one of `slug-2`, `slug-3`, and so on. Shorten the base (`base[:max_len - len(suffix)]`, stripped of a trailing `-`) so the whole result stays within `max_len`.
Verify: `sh /workspace/oportunity-finder/bench/verify/W1.sh`

## W2: Word wrap for terminal output
File: bench/board_src/board_wrap.py (new file)
Change: Write `wrap(text, width)`.
- Paragraphs are separated by one or more blank lines. Inside a paragraph, all whitespace (newlines included) collapses to single spaces.
- Words fill lines greedily up to `width` characters. A word longer than `width` always starts a new line and is split into `width`-sized pieces, each on its own line; its last piece then acts like a normal word, so the next words may follow it on the same line.
- Lines are joined with `\n` and paragraphs with `\n\n`. Empty or blank input gives `""`. A `width` below 1 raises `ValueError`.
Verify: `sh /workspace/oportunity-finder/bench/verify/W2.sh`

## W3: Natural sort for the dashboard
File: bench/board_src/dashboard/natsort.js (new file)
Change: Write `naturalCompare(a, b)` and `sortBy(items, key)`, exported with `module.exports` when `module` exists and as `window.BoardNatsort` in a browser.
- `naturalCompare` splits both strings into runs of digits and runs of other characters, and compares run by run:
  - two digit runs compare by number, and when the numbers are equal, the shorter run comes first (`1` before `01`);
  - a digit run comes before a non-digit run;
  - two text runs compare case-insensitively.
- If every compared run is equal, the string with fewer runs comes first, and then a plain comparison of the original strings breaks the tie (so `T1` comes before `t1`). It returns a negative number, 0 or a positive number.
- `sortBy` returns a new array sorted naturally by `item[key]`, or by the items themselves when no key is given. It is stable and does not change the input.
Verify: `sh /workspace/oportunity-finder/bench/verify/W3.sh`

## W4: Colours for status badges
File: bench/board_src/dashboard/color.js (new file)
Change: Write `parseHex`, `toHex`, `contrast`, `textColor` and `mix`, exported with `module.exports` when `module` exists and as `window.BoardColor` in a browser.
- `parseHex` takes `#rgb` or `#rrggbb` (the `#` is optional, either letter case) and returns `{ r, g, b }`; anything else throws an `Error`.
- `toHex({ r, g, b })` rounds each channel and clamps it to 0..255, and returns `#rrggbb` in lower case.
- `contrast(a, b)` is the WCAG contrast ratio of two hex colours, rounded to 2 decimals. Relative luminance is `0.2126 R + 0.7152 G + 0.0722 B`, where each channel c = v / 255 becomes `c / 12.92` if c ≤ 0.03928, else `((c + 0.055) / 1.055) ^ 2.4`. The ratio is `(L1 + 0.05) / (L2 + 0.05)`, with the lighter colour as L1.
- `textColor(bg)` is `'#000000'` if black contrasts at least as well with `bg` as white does, otherwise `'#ffffff'`.
- `mix(a, b, t)` blends the two colours channel by channel (`t` = 0 gives a, 1 gives b) and returns hex; a `t` outside 0..1 throws an `Error`.
Verify: `sh /workspace/oportunity-finder/bench/verify/W4.sh`
