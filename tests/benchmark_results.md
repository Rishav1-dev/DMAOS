# Benchmark results

Every run is listed here, including the ones that went badly, in the order they were run. The early runs used
smaller tasks and older versions of the board; the later sections show what changed and why.

## How these runs were measured

- **Agents:** Claude Code sessions (model Sonnet), one per agent, started fresh for each run unless a section says
  "warm" (agents that had already done one job).
- **Arms:** arm A is one agent doing the whole job alone, with no board. Arm C is two agents sharing the job through
  the board. Both get the same task files and the same checks.
- **Cost:** from 2026-12-03 on, the cost each session reports from real provider usage; before that, tokens (the
  context size of each session), which undercounts cache reads. Both are given where known.
- **Time:** wall-clock, from the first claim to the last task done.
- **Correctness:** every task has check scripts in `tests/bench_verify/` (each library task is compared with the real
  library). The real-project runs are scored by hidden acceptance tests the agents never see.
- **One run per arm** unless a section says otherwise, so small differences are noise.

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

Why the tokens: each agent pays its own start-up context, and most of each agent's 82k is that fixed part.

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

Ratios C / A: **added tokens 2.68**, **time 1.8**. Start-up is paid once: a second job cost 5.7k to 15k tokens, against roughly 80k to 90k for a first job. But each turn re-reads the agent's whole conversation (from the cache, which costs less but still counts), so the number of turns (3 against 13) still decides the cost and the time on small jobs.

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
- **Uneven split:** A1 submitted at +242 s and A2 at +297 s. The estimate put A2 16% heavier, and it was: A1 waited about 55 s.
- **Board agents spent longer per task than the single agent:** A1 50 to 60 s, A2 about 50 s, against 43 s. A1, for one, fuzz-tested well beyond the checks (3,000 inputs, 400 stdlib files). That is thorough work, but slower.
- **The review adds about 15 s at the end.**
- **A perfect split of this work would have ended near 230 s, about 0.54.**

## Warm agents on the MCP path, 1 vs 2, G1-G10 (2026-12-03)

Same tasks as the 2026-11-26 G run (`BENCHMARK_TASKS_G.md`). Each agent is a headless Claude Code session (`claude -p`, Sonnet 5.5) started in `agent/`. It connects to the live container through `dmaos-connect`, in the same way as a developer's session does, and has the five dmaos tools plus Claude Code's default built-ins. Parts 1 and 2 are installed: the shell runs as `agentN-run`, and during a review it runs in the review copy.

Warm: each session first got a warm-up message ("call the shell once, reply READY") in the same running process. The real task was sent when both were warm. Only the real task is counted.

Tokens:
- **Billed:** input + cache writes + cache reads + output, from the session's cumulative counters. This matches the cost.
- **Context growth:** the conversation size at the end minus after the warm-up. This is the measure the earlier runs used.

| Arm | Time (s) | Billed tokens | Context growth | Cost | Tool calls | Tasks | Notes |
|---|---|---|---|---|---|---|---|
| A: 1 warm agent, no board | 130 | 135,826 (cache reads 84,643, output 23,555) | 27,618 | $0.35 | 12 (3 model calls) | 10/10 | wrote all ten files with parallel shell calls; every check passed first time |
| C: 2 warm agents, board | 100 (board: first claim to last done 94) | 597,586 (A1 309,001 + A2 288,585; cache reads 513,762, output 25,510) | 58,288 (A1 32,021 + A2 26,267) | $0.54 ($0.26 + $0.28) | 19 | 10/10 | auto-balance: M1 (5 tasks) to A1, M2 (5) to A2; 2 module reviews, 0 fails. A1's review ran 2 shell commands in the review copy of M2 (part 2, live); the copy was gone after pass |

Ratios C / A: **time 0.77**, **cost 1.52**, **context growth 2.11**, **billed tokens 4.40**. Most of the billed tokens are cache reads: each board call is a model round that re-reads the ~30k context.

Against the docker-terminal run (2026-11-26):
- **Arm A:** 431 s and 71,823 context growth there; 130 s and 27,618 here.
- **Arm C:** 322 s and 75,507 there; 100 s and 58,288 here.
- **The time ratio is about the same** (0.75 then, 0.77 now).
- **Absolute times are not a clean comparison.** The MCP agents wrote whole files in parallel calls and passed first time, and that run's agents did not. One run per arm cannot separate the tool path from how the model happened to work.
- **The plumbing itself is small:**
  - a shell call through the helper costs +0.5 ms;
  - `review-status` takes about 160 ms after state-changing board calls;
  - a review-shell command took 0.2 to 0.5 s.

Setup notes (fixed in the benchmark copy only):
- The check scripts default to `/workspace/project`; this run used a different project folder, so `bench/verify/*.sh` was rewritten.
- `bench_setup.sh` copies from the now root-only code folder, so its copies are 0600. They were made readable with `chmod` run as group dmaos, which keeps setgid; the container has no CAP_FSETID.
- A first arm A attempt hit both problems and is void.

### Run 2, same setup, with the review trim live (2026-12-03, later)

The review sheet now splits its diff budget across all files and asks the reviewer to judge from the checks and diffs, not to print whole files. Everything else is unchanged from run 1. Arm C ran before arm A this time; each arm started from a reset workspace.

| Arm | Time (s) | Billed tokens | Context growth | Cost | Tool calls | Tasks | Notes |
|---|---|---|---|---|---|---|---|
| A: 1 warm agent, no board | 132 | 135,789 | 27,391 | $0.36 | 5 (3 model calls) | 10/10 | almost identical to run 1 (130 s, $0.35) |
| C: 2 warm agents, board | 112 (board: first claim to last done 106) | 528,765 (A1 234,551 + A2 294,214) | 49,351 (A1 21,583 + A2 27,768) | $0.51 ($0.21 + $0.30) | 17 | 10/10 | same split as run 1 (M1 to A1, M2 to A2); 0 fails; **no file printing in either review** (run 1: 5 files, 11.2k tokens) |

Ratios C / A for run 2: **time 0.85**, **cost 1.44**, **context growth 1.80**, **billed tokens 3.89**. Run 1 was 0.77, 1.52, 2.11 and 4.40.

**Why the board arm was slower in run 2: the split, not the review.**
- A1 submitted at +55 s; A2 at +102 s, 47 s later (run 1: 32 s). A1 had nothing to review until then.
- The board's effort estimate is mostly the length of the task text (`1 + spec/400 + 0.15 × asserts + …`). It put the modules at 13.4 vs 14.2 units, but M2 holds the two biggest programs (regex engine, tokenizer).
- A2 wrote 14.8k output tokens in run 1 and 16.7k in run 2; A1 wrote 10.7k and 10.2k.

**Where the board arm's $0.51 goes (run 2):**

| Where | Tokens | Cost | Share |
|---|---|---|---|
| Output (the code) | 26.9k | $0.27 | 53% |
| Own code read back in | ~24.7k | ~$0.10 | 19% |
| Review sheets | ~13.7k | ~$0.06 | 11% |
| Context re-reads | 452k | $0.05 | 9% |
| Board chatter (status, wait, try) | ~6.5k | ~$0.03 | 5% |

Prices fitted from run 1: cache write $4/M, cache read $0.10/M, output $10/M. Each agent starts from a ~27.5k base context (Claude Code's system prompt and its default tools); it is re-read on every call.

### Run 3, same setup, with work dealt in rounds (2026-12-03, later)

The board now deals the work in rounds from a pool instead of splitting it in two up front: each agent starts with about a quarter, and whoever submits a round first gets the next one in the same `submit`. The review trim is still live. Arm C ran first, then arm A, each from a reset workspace.

| Arm | Time (s) | Billed tokens | Context growth | Cost | Tool calls | Tasks | Notes |
|---|---|---|---|---|---|---|---|
| A: 1 warm agent, no board | 132 | 317,364 | 28,498 | $0.37 | 7 | 10/10 | same time as runs 1 and 2; more tool calls this time (7 vs 5), so more re-reads |
| C: 2 warm agents, board | 103 (board: first claim to last done 95) | 763,788 (A1 408,769 + A2 355,019) | 52,911 (A1 26,162 + A2 26,749) | $0.56 ($0.29 + $0.27) | 26 | 10/10 | A1 did 3 rounds, A2 2; 0 fails; no file printing in reviews |

Ratios C / A for run 3: **time 0.78**, **cost 1.53**, **context growth 1.86**, **billed tokens 2.41**. Run 2 was 0.85, 1.44, 1.80 and 3.89; run 1 was 0.77, 1.52, 2.11 and 4.40.

**The rounds (board log, seconds after the first claim):**

| s | What |
|---|---|
| 0 | A1 takes T1, T3; A2 takes T2, T10 (first round; 6 tasks in the pool) |
| 41 | A2 submits its round and is dealt T6, T7, T9 in the same command |
| 44 | A1 submits and is dealt T4, T5 |
| 76 | A1 submits and is dealt T8, the last pool task |
| 79 | A2 submits its last round |
| 91 | A1 submits T8; the two modules are reviewed crosswise |
| 95 | both reviews pass; all done |

**What the rounds did:**
- The idle wait at the end fell from 47 s (run 2) to 12 s. The agents' busy time came out even: model time 92.5 s and 83.5 s, against 57.6 s and 103.9 s in run 2.
- Board time fell from 106 s to 95 s, and wall time from 112 s to 103 s. That's about run 1's 100 s, but run 1 still had a 32 s idle wait, and A2's share in run 1 happened to be smaller.
- The extra rounds cost more turns: 26 tool calls instead of 17. Output rose from 26.9k to 28.0k tokens, cache writes from 49k to 53k, and re-reads from 452k to 764k. So arm C cost $0.56 instead of $0.51, about 5 cents more.
- Each run is one sample. The ±10 s spread between runs 1 to 3 is about the size of the effect, so a few more runs would be needed for a firm number.

### Run 4, fewer turns and outline review sheets (2026-12-04)

Changes since run 3:
- Agents submit without a `board try` first, since submit runs the same checks.
- The benchmark prompt starts with `board wait`, not `board status`.
- New files appear in the review sheet as an outline: classes and functions with their arguments and first docstring line. The full code is one `board diff` away.
- The board's own output folder no longer shows up as "undeclared" changes.
- News is one line per module.

The rounds are unchanged. Arm C ran first, then arm A, each from a reset workspace.

| Arm | Time (s) | Billed tokens | Context growth | Cost | Model calls | Tasks | Notes |
|---|---|---|---|---|---|---|---|
| A: 1 warm agent, no board | 151 | 280,612 | 29,935 | $0.39 | 6 | 10/10 | slower than in runs 1-3 (130-132 s, $0.35-0.37): it wrote more code (25.0k output tokens) |
| C: 2 warm agents, board | 88 (board: first claim to last done 82) | 701,615 (A1 314,773 + A2 386,842) | 41,903 (A1 21,656 + A2 20,247) | $0.50 ($0.25 + $0.25) | 16 | 10/10 | 3 rounds each; 0 fails; idle at the end 2 s |

Ratios C / A for run 4: **time 0.59**, **cost 1.27**, **context growth 1.40**, **billed tokens 2.50**. Arm A was slower than usual this time. Against its usual 131 s and $0.36, arm C's ratios would be about **0.67** and **1.38**.

**What changed in arm C, run 3 to run 4:**

| | Run 3 | Run 4 |
|---|---|---|
| Wall time | 103 s | **88 s** |
| Board time (first claim to all done) | 95 s | **82 s** |
| Idle at the end | 12 s | **2 s** |
| Model calls (A1 + A2) | 19 | **16** |
| Review sheet | 13.5k characters | **4.6k and 6.2k** |
| Review call, new input | 7.0k and 6.9k tokens | **3.5k and 2.8k** |
| Context growth | 52,911 | **41,903** |
| Cost | $0.56 | **$0.50** |

- **Turns:** no `board try` calls remain. The 16 calls include one tool-search call (C2) and three of the agents' own choices: C1 read a check script, and C2 tried its code with python once and wrote a file in a separate call.
- **Review sheets** are a third to a half of their run 3 size. They hold no `DMAOS-staging` noise and outlines instead of file openings. Neither reviewer asked for `board diff`; both passed after reading the checks and outlines.
- **Board timeline:** A1 took T1, T6, T10 and A2 took T2, T3. At 39 s A1 was dealt T7, T9; at 46 s A2 got T5; at 57 s A2 got T4; at 67 s A1 got T8. Both last rounds were in by 78 s, and both reviews passed by 82 s.
- One run per arm, as before. Arm A's 151 s shows the spread: about 20 s between runs of the same arm.

## Long tasks on the MCP path, 1 vs 2, L1-L6 and X1-X8 (14 tasks, 2026-12-04)

Same harness as runs 1-4 (warm `claude -p --model sonnet` sessions, `dmaos-connect`, the go flag starts the real task). The tasks are the 6 LARGE and 8 XL reimplementations, each checked against the real library. The first try was invalid: both board sessions became A1 (a race in `dmaos_connect.py`, fixed and installed the same day). In this run they connected in the same clock tick and became A1 and A2.

| Arm | Time (s) | Billed tokens | Context growth | Cost | Model calls | Tasks | Notes |
|---|---|---|---|---|---|---|---|
| A: 1 warm agent, no board | 96 | 247,034 | 24,656 | $0.29 | 7 | 14/14 | 16.8k output tokens; one fix (a banned word in a docstring) |
| C: 2 warm agents, board | 94 | 766,991 (A1 470,846 + A2 296,155) | 40,698 (A1 23,456 + A2 17,242) | $0.45 ($0.28 + $0.17) | 31 | 14/14 | 0 failed submits; each module reviewed by the other agent |

Ratios C / A: **time 0.98**, **cost 1.57**, **context growth 1.65**, **billed tokens 3.10**.

- **No speed-up this time.** These "long" tasks took Sonnet about 7 s each (14 tasks in 96 s alone), so the job was as short as G1-G10. The board's start-up, rounds and review take a fixed part of a short job.
- **Dealing (corrected after a closer look):** by task count A1 got 10 and A2 got 4, but by time the two were close. A1 worked from 0 to 82 s; A2 from 0 to 68 s, then about 14 s until A1's module was ready for its review. A2 was not idle. It wrote its 4 files in one shell command, then wrote and ran its own fuzz-test script (with a 110 s time limit) before submitting. The finish-time rule did what it says: each new round went to whoever was free first, and that was always A1 (at 26, 42 and 52 s). The pool was empty at 52 s, before A2 came back at 68 s.
- **The estimates were 2 to 4 times too high:** 28-45 s a task, 528 s in all. The real time was about 5-17 s a task. `reset-board` had removed the history, so the board started from its 12 s default. After the run, fitted to these 14 tasks, it is 4 s a unit, and `board estimate --accuracy` says the task text predicts the time no better than "every task = the median".
- **Neither agent saw an estimate or a split prompt.** The claim text shows no effort. The only split rule is the mid-task hint: it fires when a task has run past max(120 s, overrun factor x its estimate) while another agent is idle, and no task ran 120 s. The split-at-claim prompt that was proposed (show "hard: split it?" when claiming) is not built yet; it was left until the estimates were better.
- **These were not long tasks for this model.** LARGE and XL are the biggest sets in `tests/`, but Sonnet wrote them in 33-146 lines each (1,209 lines in all), about 7 s a task alone. The G1-G10 job of run 4 took arm A 15 s a task and more output (25.0k against 16.8k tokens). So this "long" job was smaller than G1-G10. A job that takes each agent minutes needs new tasks.
- **Wasted calls:** A1 once called `board board pass ...` (refused, then repeated correctly). A2 spent one call printing library source and one running its own fuzz script.
- **To try next:** keep the board's speed history across `reset-board`; show each task's estimate (and a split offer for big ones) at claim; and write tasks that take an agent minutes.
- One run per arm, as before.

## Calibration run (2026-12-05): does the board learn task sizes?

100 tasks on one board, dealing off, two Sonnet agents in sessions of about six tasks (18 sessions, $5.43, 17 minutes of wall time). 66 public tasks (HumanEval, MBPP), 31 of our own, and 3 oversized tasks (Z2, Z6, Z4). The first 60 were for training and the last 40 for testing. My size labels (S/M/L/XL) were written before the run and never given to the board. Real time = claim to first submit. Every prediction is made online, from tasks finished before the claim. "Miss" is the typical (median) factor between predicted and real time.

| Test part (40 tasks) | miss | within 2x | rank match |
|---|---|---|---|
| board, live | 3.41x | 20% | 0.35 |
| median of finished tasks | 1.19x | 65% | 0.02 |
| board formula | 2.82x | 30% | 0.52 |
| fitted model | 1.67x | 68% | 0.59 |
| my labels only | 1.29x | 68% | 0.57 |
| fitted model + my labels | 1.44x | 72% | 0.64 |

Findings:
- The live board got worse from training (2.36x) to testing (3.41x). Its `QUICK_SECONDS = 5` rule drops any task submitted within 5 s of its claim as "written before the claim". Here that is wrong: a small task takes 2-5 s (the board auto-claims the next task inside submit, then one shell call writes it). The rule threw away 26 of the 40 test timings, and the board learned only from the slow ones.
- Learning works offline: a fitted model beats the formula (1.67x against 2.82x), and adding the owner's labels gives the best ranking (0.64). The median has a low miss only because most tasks take about 3 s; it cannot tell big from small (rank 0.02).
- Real seconds by my label: S 3 (2-27), M 7 (2-19), L 28 (9-80), XL 64 (40-228). The order is right; the scale was my guess.
- The oversized tasks: the board estimated 12-23 s for all three (it reads nothing from randomised checks). Z6 took 40 s (Sonnet wrote 511 lines of ipaddress, statistics and JSON that pass 1,700 random comparisons, checked again in isolation), Z4 64 s, Z2 229 s. The board never offered a split. The agent split Z2 by itself into three pieces, which finished in about 10 minutes all told.
- Two split bugs: (1) the pieces got new numbers (T101, T102) and waited behind every other ready task of their agent for about 7 minutes while the parent waited; (2) the parent was accepted for submit and review before its pieces existed, so its first review failed ("z2_tokenize.py is missing") and cost one review cycle.
- Next calibration: tasks must be hard for this agent (lots of output, fix cycles, reading an existing codebase), and their size should be measured in a one-agent pilot before they enter the pool.

## Real-project runs: Dungeon Engine (2026-12-08 to 2026-12-15)

The earlier benchmarks were separate small tasks. These runs test the whole flow on one real project: an agent reads
a written spec (`tests/bench_project/dungeon2/SPEC.md`), plans modules, tasks and checks; the owner approves or
rejects the plan; three agents build it; about a minute in, the owner files a feature request (achievements), which
the planner turns into a plan addition. Hidden acceptance tests then score the code.

The hidden tests were validated before any run: a reference implementation passes all of them, and planted bugs
were caught (6 of 6 for the first spec, 13 of 13 for the second).

| Run | Spec | Tasks done | Hidden tests | Time | Cost | What it showed |
|---|---|---|---|---|---|---|
| 1 | first (25 tests) | 13 of 13 | 25 of 25 | about 3 min | $1.55 | Flaws in the board's messages and estimates, all fixed |
| 2 | first | 13 of 13 | 25 of 25 | 117 s | $0.94 | Reviews passed too fast; reviews now show the full code |
| 3 | second (52 tests) | 15 of 15 | 51 of 52 | 183 s | $1.63 | Two module tasks merged out of order; a need now counts only once merged |
| 4 | second | 13 of 13 | 51 of 52 (1 skipped by its own guard) | 750 s | $3.43 | A wrong approved check stalled one task for 8.5 minutes; agents can now dispute a check |
| 5 | second | 14 of 14 | **52 of 52** | **287 s** | **$1.87** | A planted wrong check was disputed by the agent and replaced in seconds |
| 6 | second | 15 of 15 | 51 of 52 | 201 s | $1.77 | The board code moved to named hooks with no change in behaviour; a race between two reviews of one module was found and fixed |
| 7 | second | 17 of 17 | **52 of 52** | 4,225 s | $7.84 | The board code split into smaller files with no change in behaviour. A planned check needed an unmerged task of its own module, which held up that module's review; the agents disputed the check within 2 minutes, but the owner answered 34 minutes later. Most of the time and cost is that wait |

- Time is board time, from the approved plan to the last task done. Cost is the sum over every agent session.
- These runs have no one-agent baseline: they measure whether a team on the board ships a correct project, not
  whether it is cheaper than one agent.
- Runs 3 to 7 started from an empty project each time. In runs 3, 4, 5 and 7 the owner rejected the planner's
  first plan (one module holding almost every task) and approved a second plan with three modules. In run 6 the
  first plan had the opposite problem (ten small modules in a long chain); the second plan again had three modules.
