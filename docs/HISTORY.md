# History

How DMAOS grew from a shared to-do list for two agents into an enforced, self-installing orchestration system. Each stage lists what was built, what was measured, and what went wrong and changed the design.

## Where it started

- Two AI agents shared one project in a Docker container, coordinating by hand through a shared notes file.
- They took the same task, skipped dependencies, edited the same files and skipped testing.
- The fix had to be a shared authority that both agents use and neither can talk its way around.

## Stage 1: the core board (Nov 11 to 13, 2026)

- **Built:**
  - `board.py`, one Python file on SQLite with atomic claims
  - dependency order and file ownership
  - locks, pings between agents
  - generated views (`TASKS.md`, `board.html`, `state.json`)
- **Review flow:** submit, test by the other agent, pass or fail, push.

## Stage 2: the extension layer (Nov 13 to 14)

- **Takeover:** a task silent for 10 minutes is reopened, and the taking-over agent leaves a takeover comment.
- **Auto-next:** the next task is handed over after finishing.
- **Board-recorded diffs:** agents spend no tokens on them and cannot misreport them.
- **Other additions:** a commit guard, an audit command, and the first dashboard with a Diffs page.
- **Design lesson:** the commit hook belonged to the project's secret scanning and was changed only with explicit approval.

## Stage 3: identity, modules, checks and measurement (Nov 14 to 25)

- **Isolation spike:** 40 of 40 checks passed. Agents running as separate Linux users can't read the board's database or code. That became the basis of the security model.
- **Built:**
  - IDs (`board_identity.py`)
  - owner-only flags and a signed state backup
  - task briefs, modules, one-ping offers
  - owner-approved acceptance checks run by the board
  - a usage log to measure the board itself
- **Incident:** a container restart brought back an older `board.py` and silently dropped three hooks. They were re-applied and verified by hash, and the code moved to its own repository.
- **Benchmarks:**
  - The first runs were too small to mean anything: 6 small tasks cost 2.14x the tokens of one agent and 5.6x the time.
  - Larger jobs and a cheaper flow followed: the brief at claim time, checks run at submit, review per module, `board wait` instead of polling, batch claims. Tokens dropped from 2.65x to 1.66x on a 28-task run.
- **Estimates and balance:** the board estimates each task's effort and shares the work out up front. An overrunning task can be split into independent pieces.

## Benchmark result (Nov 26)

- On a big job (10 library reimplementations, each checked against the real library), **two warm, lean agents used 1.05x the tokens of one agent and took 0.75x the time.**
- The benchmark phase was then closed. What remained was enforcement, delivery and installation.

## Stage 4: enforced identity (Nov 26)

- Each agent is its own Linux user. A root service learns every caller from the kernel and checks it against a hidden ID the agent never sees.
- Checks run as a separate `sandbox` user. Sub-agents form families under their parent.
- The container was recreated with Docker volumes instead of a host folder mount.

## Stage 5: planning phase and owner commands (Nov 27)

- **Planning:** a new board starts in planning. An agent writes the plan, and the owner approves it before any task exists.
- **Owner commands** under `board … --owner`, with `board help --owner` and `board help --agent`.
- **Smaller additions:** a VS Code guard for the owner, private home folders, and a forced claim for the owner (whose work still goes to an agent's review).

## Stage 6: the board commits and pushes (Nov 27 to 28)

- **How it works:**
  - The board runs approved checks on a merged test copy, holds the reviewed bytes, commits them in its own copy of the repository under the owner's name, and pushes with a token only one service user can read.
  - Sensitive files wait for the owner, and failed pushes are held for a retry.
- **Live trial on a throwaway repository:** two modules reviewed and pushed, one of them after the owner approved a sensitive file.
- **Bugs the trial found, all fixed test-first:**
  - lost default users on an older configuration
  - a project copy cloned with the wrong owner
  - tests that read the live project registry

## Stage 7: several projects, notifications and a clearer CLI (Nov 28)

- **Several projects:** one active at a time. A paused project's clock stops and its folder is read-only. Agents hear about a switch on their next command, with no extra turn.
- **Desktop notifications** from the dashboard page, for events that need or interest the owner.
- **Mistyped commands** print one plain line and where the help is.

## Stage 8: an MCP server and a one-command install (Nov 28 to 29)

- **Policy:** DMAOS handles no AI credentials. The user signs in to their own AI tool, one account with many sessions. Provider terms were checked on the official pages.
- **DMAOS became an MCP server:**
  - One terminal is one agent.
  - `dmaos-connect` picks the agent by itself, and a dropped agent holding work comes back as itself.
  - The AI tool's own PC tools are switched off by the agent folder's settings.
  - Five tools instead of a third-party terminal helper's 25.
  - A live trial on a real Claude plan passed: two agents, the PC wall held, a review caught a real problem, and a dropped agent came back mid-review.
- **One-command install:** `docker compose up -d`, hardened like the hand-made container, with four named volumes so nothing is lost when the container is recreated. Tested on Windows from a fresh folder.
- **Bugs found and fixed on the way:**
  - two sessions starting at the same moment could get the same agent
  - shared folders didn't keep their group for new files
  - agents' files weren't writable by the other agents
  - a wrong saved token couldn't be fixed by re-running the setup
  - the project clone couldn't read the board's copy

## Stage 9: the security audit of the code (Dec 2 to 3)

- **What was done:** the board's own code was audited for ways around its rules. The findings were fixed, and `test_audit_fixes.sh` and `test_audit_setup.sh` keep them fixed.
- **Fixed, among others:**
  - owner-only switches that agents could use
  - links in the project that could make the board read other files
  - what one check left behind for the next one
  - a push that could differ from what was reviewed

## Stage 10: the tripwire (Dec 22)

- **Why:** walls only stop the attacks somebody thought of. The tripwire assumes that a wall has a hole and watches for what a break-in cannot hide.
- **Built:**
  - It watches the programs that run, the programs the board starts, and whether the board's records match what really happened.
  - One breach locks everything: commands, checks and pushes stop, and the agents' IDs are sealed. Only the owner's credential opens the board again; being root is not enough.
  - It is on by default. Nothing is planted in the board: no bait and no fake key.
- **Tested by independent testers:** they were told what the tripwire promises, but not how the project's own tests work.
  - Of 51 break-ins it should have noticed, it caught 40 and missed 11.
  - Ordinary work must never lock the board. Of 51 ordinary cases, 3 did, for two reasons: git tidying up after about 50 passes, and a restart of the service while a submit or pass ran.
  - Each miss and each false alarm was fixed, with a test that failed first. The same scripts then ran again, with 3 more break-ins: 54 of 54 caught, 51 of 51 ordinary cases quiet.
- **One more gap, found by the tripwire's own demo:** a forged review went unnoticed when it was written within 0.3 seconds of a real review by the same agent. Now a command covers only the moments when it ran, and only the tasks it named.
- **And one behind the unlock:** a review forged together with the task's status locked the board, but after the owner's unlock it counted as a real one. Now no review from before an unlock counts, and work that is not in main yet is reviewed again.
- **A second outside tester, 47 more ordinary cases:** 11 locked the board for no reason (7 causes), 5 ran into ordinary faults. All but one are fixed, each with a test. The one that is left stands in the limits: a root script that turns into an agent in the moment it starts a helper.
- **A third one used the three real containers like an ordinary owner, 25 cases.** The worst finding was much older than the tripwire: an edit made on github.com was undone by the next task on the same file, and no reviewer saw it. Now the board brings the commits of others into the agents' folder first. Also fixed: a push that waited for the owner could lock the board, a power cut in the middle of a push lost it, one waiting agent blocked a project switch, and a renamed repository blocked every push.
- **Before the release every outside script ran once more, and that was needed.** A break-in that lasts 0.15 seconds was caught only about half the time, so the earlier 54 of 54 was partly luck. The cause is fixed, and two complete runs then caught 54 of 54. In 123 ordinary cases the board had locked 16 times; one rare case is left, and it stands in the limits.

What locks the board, and its limits: [BOARD_SYSTEM.md](../BOARD_SYSTEM.md), section 8.9.

## Stage 11: three containers (Dec 22)

- **Read-only code:** nothing in the board's container can change the board's code, not even root.
- **The GitHub token has a container of its own.** A break-in on the board cannot read it.
- **The dashboard has a container of its own.** It is the only part with an open port, and it says so when the board stops.

## Stage 12: the optional audit phase (Dec 22 to 23)

- **First version, dropped:** auditors attacked the running product from the outside, offline, and a gate replayed every attack. On a practice shop with 8 planted weaknesses they found 6. But all three auditors had been stopped by their model's safety filter within two seconds, and an older model did the work. In 4 of 6 small projects the program that starts the product was guessed wrong. A tool for everyday use cannot depend on either.
- **Now a code review:** fresh auditors in a container of their own read a clean copy of main and grade what is wrong. They know nothing about who wrote it.
- **Proof stayed:** a finding carries an example. The board runs it before the finding counts, and again after the fix.
- **Files that nobody reviewed are listed**, so a stopped auditor never looks like a clean result.
