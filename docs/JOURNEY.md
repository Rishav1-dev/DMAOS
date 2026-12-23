# The DMAOS journey

How a shared notes file for two AI agents became an enforced multi-agent orchestration system in about a month
(2026-11-11 to 2026-12-09). This journey covers where the work got stuck, what sped it up, what slowed it down,
and what each lesson changed.

The stage-by-stage record of what was built is in [HISTORY.md](HISTORY.md).

## In one paragraph

It started with two coding agents in one Docker container, coordinating by hand in a notes file. They took the same
task, skipped dependencies and edited each other's files. The answer was a board: one program both agents must go
through, which neither can argue with. Over four weeks the board gained:
- reviews by another agent, checks the owner approves, and modules;
- identity enforced by the Linux kernel instead of by promises;
- its own git commits and pushes, a planning phase, and an MCP connection so any agent session can join;
- a one-command install.

The last stretch moved from small benchmark tasks to a real project. An agent plans it, three agents build it,
hidden acceptance tests score it, all on a separate test install with its own owner account. Every real-project run found
at least one flaw that the small benchmarks never would have.

## The arc, in five phases

| Phase | Dates | Question | Answer |
|---|---|---|---|
| 1. Rules | Nov 11 to 14 | Can two agents share one project without stepping on each other? | Yes: atomic claims, dependency order, file ownership, review by the other agent |
| 2. Cost | Nov 15 to 26 | Is it worth the tokens? | Down from 2.65x a single agent's tokens to about 1.05x on a big job, and faster than one agent alone |
| 3. Enforcement | Nov 14 to 26 | What if an agent doesn't play by the rules? | Each agent is its own Linux user, the kernel names the caller, a root service runs the board, checks run as `sandbox` |
| 4. Real use | Nov 27 to Dec 5 | Can it run a real project end to end? | Planning phase, board-made commits and pushes, several projects, MCP server, one-command install, calibrated estimates |
| 5. Trust | Dec 8 to 9 | Does it hold up on a real project with a written spec? | Mostly. Four Dungeon Engine runs found and fixed a read gap, forgotten dependencies, out-of-order merges and wrong checks |

## Where we got stuck, and how we got out

**1. The silent revert (Nov 19 to 23).** A container restart during a Windows update brought back an older `board.py`, and three hooks disappeared without an error. It took three days to find the cause. The hooks were re-applied one small save at a time and verified by hash, and the board moved into its own repository, later into a root-only, read-only source volume. Code that enforces rules must not be editable by anything it governs, and it must be checked by hash after a restart.

**2. Benchmarks that measured the wrong thing (Nov 24 to 25).** The first benchmark used tasks so small that coordination dominated, costing 2.14x the tokens and 5.6x the time of one agent. A later run was invalid because the workspace wasn't reset and the agents found finished code, and another was invalid because one of our own checks banned the word `http`. The fix was bigger tasks (the G set: DEFLATE, regex, TOML, SHA-256 and others), with every check validated against a reference first, setups that refuse to run on a dirty workspace, and bans that block only real imports. A benchmark is code too, and it needs its own tests before its numbers mean anything.

**3. The setup incident (Dec 3).** An install run without `PROJECT=` guessed the project folder as `/` and ran `chgrp -R dmaos /`. Secret files stayed `0600`, so nothing leaked, but the container had to be rebuilt. `safe_tree` now refuses recursive changes on `/` or a system folder, and `install` no longer guesses the folder. The same guard stopped a second, similar mistake on Dec 9 before it changed anything, and a script that runs as root must refuse dangerous inputs rather than trust that it gets good ones.

**4. Two agents, one identity (Dec 4).** In a long-task benchmark, both sessions became agent A1 because of a race in `dmaos_connect.py`. The race was fixed and tested over repeated rounds, and the rerun came out clean. Anything that hands out identities needs a concurrency test, not a functional one.

**5. Estimates that missed by 3.4x (Dec 5 to 8).** The calibration run (100 tasks, $5.43) showed the board's live estimates missing by 3.4x, and oversized tasks never triggered a split. Two offline replays of that run's data chose the model: a log-time model with the size as an input brought the typical miss to 1.28x, a per-family correction brought it to 1.18x, and matching tasks by their words did nothing. The estimator had to show evidence first ("we need evidence that it does more good than harm"), and that stopped one change that would have done nothing. Test an estimator on recorded data before it touches live work.

**6. The read gap (Dec 8 to 9).** An attack test showed that checks couldn't delete anything, but the `sandbox` user could still read the shared project folder. A check could import another agent's unreviewed file by absolute path and pass on code that wasn't in main. The project folder was then closed to other users, and the third Dungeon Engine run showed the fix working in the field when a reviewer's attempt to copy unreviewed files was refused. "Can't damage" isn't the same as "can't cheat," so reads need testing too, not only writes.

**7. Out-of-order merges (Dec 9, third Dungeon Engine run).** Inside a module, a task could start once a sibling it needed was *submitted*. Review rounds then merged the dependant first, which briefly broke main, and `board verify` used a different file set from the review, so it said "pass" where the review said "fail". The strict rule was chosen: a need is met only when it's merged, because a faster hybrid would let a waiting agent review its own blocker with a reason to pass it. A shortcut that is safe under one assumption (one review per module) breaks when another feature (review rounds by author) removes that assumption.

**8. Wrong checks (Dec 9, fourth Dungeon Engine run).** The planner wrote two checks that contradicted the spec, and the owner approved both. One agent bent its code to fit a wrong check, and the reviewer passed it, while another refused to bend and stopped five sessions in a row (8.5 minutes, about $0.90). Agents can now dispute a check, the owner sees DISPUTED and STUCK lines first, and review sheets tell reviewers to fail code bent to a check. The checks are part of the spec, so when they're wrong the system needs a path for disagreement, or agents either cheat or stall.

## What sped things up

- Test first, always. Every fix since late November started with a failing check. That caught several of our own mistakes before they shipped: a sed edit that touched the wrong test lines, a test runner pointed at `/`, and a test that passed by accident.
- Every suite ran in a throwaway container. No test ever touched the live board, which made it safe to run suites often, and that kept changes cheap.
- Each task took fewer turns. Claim prints the brief, submit runs the checks, and `pass --close` finishes the task. `board wait` blocks instead of polling, and batch claims cover a whole module. Each step removed whole model calls, and model calls are where the time and money go.
- Work was dealt out in rounds. Idle time at the end of a run fell from 47 s to 12 s, and the board arm finished 10 tasks in 103 s against 132 s for one agent alone.
- A separate test install with its own owner account let real-project runs be repeated, wiped and compared without risk to the real one.
- Hidden acceptance tests use a reference implementation. The score didn't depend on the agents' own tests, and planted-bug mutants proved the hidden tests could catch real mistakes.

## What slowed things down

Environment surprises cost time: Windows updates restarting the container, the Exec tab breaking multi-line pastes, a container that drops setgid on chmod, and no Python on the Windows host. Each cost an hour or more the first time.

Several benchmark runs had to be thrown away (small tasks, a dirty workspace, a bad ban, a shared identity), because the measurement itself had not been checked first.

Reviews are fast and shallow. Reviewers pass in seconds because the board's checks carry most of the weight. That's cheap, but it means a wrong check goes straight through review, as it did in the fourth Dungeon Engine run. Review depth is still an open question.

Every install, push and credential step needs an explicit yes from the owner. That's slower by design, and it's the right trade for a system that runs other agents' code.

Waiting for merges cost about 14% of a run in the fourth Dungeon Engine run. It buys a main that is never broken.

## The numbers over time

"Tokens" and "time" are the board arm compared with one agent doing the same job alone. Below 1x means the board
was cheaper or faster.

| Date | Run | Tokens or cost | Time | Notes |
|---|---|---|---|---|
| Nov 24 | 6 small tasks, 2 agents | 2.14x | 5.6x | tasks too small: coordination dominated |
| Nov 24 | 10 tasks, 3 agents | 2.65x | 0.99x | |
| Nov 24 | same, cheaper flow plus batch work | 2.67x | 0.81x | |
| Nov 24 | warm agents, large job | 1.78x | 0.93x | |
| Nov 26 | warm lean agents, G1 to G10 | 1.05x | 0.75x | token goal met |
| Dec 3 | MCP path, G1 to G10, rounds | 1.53x cost | 0.78x (103 s vs 132 s) | |
| Dec 4 | long tasks, 14 | | 94 s vs 96 s | 14/14 both |
| Dec 5 | calibration, 100 tasks | $5.43 | 17 min | estimates missed 3.4x, later 1.18x |
| Dec 8 | Dungeon Engine, first version, first run | $1.55 | about 3 min | hidden tests 25/25 |
| Dec 8 | Dungeon Engine, first version, second run | $0.94 | 117 s | 25/25 |
| Dec 9 | Dungeon Engine, second version, third run | $1.63 | 183 s | 51/52; out-of-order merges found |
| Dec 9 | Dungeon Engine, second version, fourth run (strict needs) | $3.43 | 750 s | 51 plus 1 skip; 8.5 min stalled on a wrong check |

## Where it stands

**Done:**
- enforced identity and walls (`board check-walls`, 0 failed);
- review by another agent on a merged test copy;
- the board's own commits and pushes;
- a planning phase with owner requests mid-project;
- calibrated estimates;
- strict dependencies;
- check disputes.

**New on Dec 22:**
- the tripwire: independent testers got 11 of 51 break-ins past the first version. Those gaps are closed. The demo then showed one more, a forged review right behind a real one; that is closed too;
- three containers: read-only board code, with the GitHub token and the dashboard each in a container of its own;
- the optional audit phase: fresh auditors read the finished code offline, the board runs their examples itself, and a fix counts only when the right result comes out.

**Open:**
- how deep a peer review must be (a planted-bug run would measure it);
- a clearer message when an agent runs `board` inside its shell;
- the project is published as a public repository with a clean history.
