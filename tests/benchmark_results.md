# Benchmark results

> **Run 1 below used version 1 of the tasks** (six 10-to-30-line helpers). They were too small: one agent did all six in one command in 20 seconds. `BENCHMARK_TASKS.md` is now version 2, with larger tasks. Do not combine run 1 with later runs; start a new table for version 2.

Token source: context size of each Code-tab session at the end of the run (read with the app's session usage tool). Model: Sonnet 5.5. Advisor: off. Date: 2026-11-24.

| Run | Arm | Time (min) | Tokens | Tasks completed | Notes |
|---|---|---|---|---|---|
| 1 | A | 0.33 | 93,364 | 6/6 | 4 terminal calls: read the tasks, looked at the files, wrote all six changes in one command, ran the six checks. Message tokens 34,878 |
| 1 | C | 1.87 | 200,124 | 6/6 | A1 100,329 + A2 99,795 (message tokens 41,843 + 41,309). Board: first claim to last done 1.2 min; 40 terminal calls; A1 did 4 tasks and tested 2, A2 did 2 and tested 4 |

Headline (run 1 only; runs 2 and 3 not done):
- **Token ratio** C / A = 200,124 / 93,364 = **2.14** (message tokens only: 83,152 / 34,878 = 2.38)
- **Time ratio** C / A = 1.87 / 0.33 = **5.6** (board timing, 1.2 min: 3.6)

Fixed cost per session: 58,486 tokens (system prompt, tool definitions, skills) before any work. Arm C pays it twice.

Terminal traffic (outputs over about 4,800 characters are cut short): A 4 calls, 5,187 characters; C 40 calls, 36,718 characters.

## Version 2 tasks

| Run | Arm | Time (min) | Tokens | Tasks completed | Notes |
|---|---|---|---|---|---|
| 1 | A | 1.62 | 112,495 | 6/6 | Valid. 24 terminal calls; wrote all six files. Message tokens 50,105 |
| 1 | C | (2.28) | (191,049) | (6/6) | **INVALID: not counted.** `bench_setup.sh` was not re-run after Arm A, so the agents found Arm A's finished code: 0 file writes, only claim, check, submit, verify, pass, done. A1 100,004 + A2 91,045 tokens; board first claim to last done 1.6 min |

What the invalid run still shows: the board's coordination alone, with no coding at all, cost 191,049 tokens and 1.6 to 2.3 minutes. That is more than Arm A's whole run (112,495 tokens, 1.62 min). Of it, 117,000 tokens are the two sessions' fixed start-up cost (58,486 each).

`bench_board_setup.sh` now refuses to run while any task's check already passes.

## Version 3 tasks (10 tasks), cheaper board flow, agents run as subagents (2026-11-24)

Token source: the app's per-subagent token figure at completion (same measure for every agent). Model: Sonnet. Time: the agents' own start and end stamps.

| Arm | Time (s) | Tokens | Terminal calls | Tasks | Notes |
|---|---|---|---|---|---|
| A: 1 agent, no board | 104 | 93,108 | 10 | 10/10 | wrote several files per command |
| C: 3 agents, board, review per module | 103 (board: first claim to last done 95) | 246,846 (A1 81,763 + A2 83,097 + A3 81,986) | 49 | 10/10 | modules M1 (4 tasks, A1), M2 (3, A2), M3 (3, A3); 3 module reviews, 0 fails |

Ratios C / A: **tokens 2.65**, **time 0.99**.

Why no time gain: A1's module had 4 tasks and set the finish time (its last submit at +88 s, then the review of M1 at +95 s). Each board task cost the agent about 3 to 4 turns (task handed over, write, check, submit), about 18 to 22 s per task, while the single agent batched and averaged about 10 s per task.

Why the tokens: each agent pays its own start-up context, and most of each agent's 82k is that fixed part, not the work.

### Same tasks, batch work per module and balanced modules (2026-11-24, later run)

| Arm | Time (s) | Tokens | Terminal calls | Tasks | Notes |
|---|---|---|---|---|---|
| A: 1 agent, no board | 113 | 90,755 | 9 | 10/10 | |
| C: 3 agents, board, batch per module | 92 (board: first claim to last done 86) | 242,543 (A1 81,239 + A2 85,335 + A3 75,969) | 28 | 10/10 | modules M1 3 tasks, M2 3, M3 4 (balanced by size); 3 module reviews, 0 fails |

Ratios C / A: **tokens 2.67**, **time 0.81** (the previous run: 2.65 and 0.99). Terminal calls fell from 49 to 28.

What this shows: batching and balancing made the board faster than one agent, but did not change the token ratio. Each agent's roughly 80k is mostly the fixed start-up context (tool definitions, system prompt, skills), so three agents cost about three times one agent on a job this small. A lean worker agent targets that part; it loads only in a new session and is not measured yet.

## Warm agents, 1 vs 2 (2026-11-24): the same agents, a second job (`BENCHMARK_TASKS_WARM.md`, 4 new tasks)

Tokens = growth of each agent's token figure during the second job (start-up was already paid in the first job).

| Arm | Time (s) | Added tokens | Terminal calls | Tasks | Notes |
|---|---|---|---|---|---|
| A: 1 warm agent, no board | 20 | 5,703 (90,755 to 96,458) | 3 | 4/4 | wrote all four files in one command |
| C: 2 warm agents, board | 36 (board: first claim to last done 27) | 15,301 (A1 +7,077, A2 +8,224) | 13 | 4/4 | 2 module reviews, 0 fails |

Ratios C / A: **added tokens 2.68**, **time 1.8**. Start-up really is paid once: a second job cost 5.7k to 15k tokens, against roughly 80k to 90k for a first job. But each turn re-reads the agent's whole conversation (from the cache, which costs less but still counts), so the number of turns (3 against 13) still decides the cost and the time on small jobs.

## Warm agents, 1 vs 2, a LARGE job (2026-11-24): `BENCHMARK_TASKS_LARGE.md`, 6 reimplementations checked against the real libraries

| Arm | Time (s) | Added tokens | Terminal calls | Tasks | Notes |
|---|---|---|---|---|---|
| A: 1 warm agent, no board | 120 | 23,220 (96,458 to 119,678) | 7 | 6/6 | 657 lines written |
| C: 2 warm agents, board | 112 (board: first claim to last done 102) | 41,288 (A1 +21,679, A2 +19,609) | 17 | 6/6 | 2 module reviews, 0 fails |

Ratios C / A: **added tokens 1.78** (small warm job: 2.68; cold jobs: 2.65), **time 0.93**.

Why not half the time: A2 finished its module (expressions, codecs, diffs) at +70 s; A1's module held the biggest task (JSON, 233 lines) and finished at +95 s. Each agent writes code at about the same speed as the single agent, so the larger module sets the end. A split by actual size would end near +70 s plus the review (about 8 s), about 0.65 of the single agent's time. The board's own time was small: `pass` 0.4 s; `submit` 4.3 s (it runs the real checks); `wait` is idle waiting.

## 28 tasks, fresh lean agents (board-worker), board balancing automatic, 1 vs 2 (2026-11-25)

Tasks: `BENCHMARK_TASKS.md` T1-T10, `_WARM.md` W1-W4, `_LARGE.md` L1-L6, `_XL.md` X1-X8. The board shared them out itself when the team was named (A1: 12 tasks, 143 units; A2: 16 tasks, 147 units). Goals: tokens under 2x, time near 0.5x.

| Arm | Time (s) | Tokens | Tool calls | Tasks | Notes |
|---|---|---|---|---|---|
| A: 1 fresh agent, no board | 308 | 79,337 | 13 | 28/28 | |
| C: 2 fresh agents, board | 357 (board: first claim to last done 350) | 131,790 (A1 67,218 + A2 64,572) | 37 | 28/28 | 2 module reviews, 0 fails |

Ratios C / A: **tokens 1.66 (goal under 2: met)**, **time 1.16 (goal about 0.5: not met)**.

Why the time missed:
- **A2's half** (16 tasks) was submitted at +150 s, which is 0.49 of the single agent's time.
- **A1's half** stalled on a fault in the benchmark, not in the board: the X3 check banned the word `http`, which an exact `urllib.parse` copy needs. A1 refused to dodge the ban, the permission system blocked a dodge attempt, and A1 stopped to ask. The check was fixed and A1 was resumed; A1's half was submitted at +333 s.
- **Waiting:** A2 then waited about 3 minutes for A1.
- **A side effect of the same fault:** the split suggestion fired for all 12 of A1's tasks at once, including ones already passing. Fixed afterwards: one suggestion per command, and only for a task that does not pass yet.
- **One more fault in the benchmark:** the L2 check banned `compile` (it also caught `re.compile`). A2 worked around it legitimately. Fixed afterwards.
- **Rerun:** a rerun with the fixed checks is needed before the time figure means anything.

## Warm lean agents, 1 vs 2, a big job (G1-G10, about 7 minutes for one agent), board balancing automatic (2026-11-26)

Tasks: `BENCHMARK_TASKS_G.md` (DEFLATE, regex engine, TOML, struct, SHA-256/HMAC/PBKDF2, textwrap, tokenizer, Base85, calendars, NormalDist). Each is checked against the real module; only importing that module is banned, so the X3 kind of fault cannot recur. Agents: the same warm board-worker agents as the 28-task run. Tokens = growth during this job.

| Arm | Time (s) | Added tokens | Tool calls | Tasks | Notes |
|---|---|---|---|---|---|
| A: 1 warm agent, no board | 431 | 71,823 (79,337 to 151,160) | 7 | 10/10 | |
| C: 2 warm agents, board | 322 (board: first claim to last done 312) | 75,507 (A1 +31,318, A2 +44,189) | 23 | 10/10 | board split: A1 4 tasks (45.9 units), A2 6 (53.4); 2 module reviews, 0 fails |

Ratios C / A: **tokens 1.05 (goal under 2: met)**, **time 0.75 (goal about 0.5: not met)**.

Why the time is 0.75 and not 0.5:
- **Uneven split:** A1 submitted at +242 s and A2 at +297 s. The estimate put A2 16% heavier, and it really was: A1 waited about 55 s.
- **Board agents spent longer per task than the single agent:** A1 50 to 60 s, A2 about 50 s, against 43 s. A1, for one, fuzz-tested well beyond the checks (3,000 inputs, 400 stdlib files). That is thorough work, but slower.
- **The review adds about 15 s at the end.**
- **A perfect split of this work would have ended near 230 s, about 0.54.**
