# DMAOS

**Run several AI coding agents on one project without them stepping on each other.**

A task board, not a model, decides who does what. Agents claim tasks, build them, review each other's work, and the
board pushes only what passed review. Plain rules in Python and SQLite, no AI inside the board.

![Two agents are refused by the board, then pass its check gate one at a time](docs/demo.gif)

**Hackathon judges:** [what is new](#for-the-hackathon-judges) · [try it in one command](#try-the-tripwire-in-one-command) · the audit phase is on the branch [`audit-mode`](https://github.com/Rishav1-dev/DMAOS/tree/audit-mode)

**The real board in one minute:** real commands and real answers, waiting time cut.

https://github.com/user-attachments/assets/1cab81db-8e28-4079-8e8b-dc6c7c649b76

**The story behind it**, in under two minutes. Security voice: elevenlabs.io

https://github.com/user-attachments/assets/2fbc4370-6272-4d5e-a003-7dacc321cd84

| | |
|---|---|
| **52 of 52** hidden acceptance tests passed | a real project built from a written spec by three agents, in 287 s for $1.87 (best of five runs) |
| **0.6 to 0.85×** the time, **1.3 to 1.5×** the cost | two agents on the board against one agent alone, on ten separate library reimplementations |
| **About the same** time, **2.6×** the cost | the same comparison on a larger, connected project (newest run) |
| **0 collisions** | atomic claims, dependency order, file ownership and review are enforced by the board, not asked of the agents |

- **Every module is reviewed by another agent** before it counts, and the board runs your checks on the merged code first.
- **Agents can't cheat.** Each agent is its own Linux user; the board learns who is calling from the kernel, so no agent can act as another, approve its own work or touch the token.
- **You stay in charge.** An agent proposes a plan, you approve it; the dashboard at `localhost:4747` shows everything live.

Honest trade-off: the board buys review, enforced rules and evidence, not savings. It cost more than one agent alone in every comparison we ran, and it was faster only on separate tasks ([numbers](#benchmarks)).

**We do not recommend using DMAOS when dealing with small tasks**, because the overhead in price and time dominates and can worsen your workflow. Use it when it matters that a second agent reviews every module, that the board enforces the rules, and that you can see afterwards who did what.

**Works with Claude Code** over MCP. DMAOS never asks for, sees or stores your AI sign-in or API key.

## For the hackathon judges

DMAOS is older than this hackathon. This is what is new, and what is not.

**Before** (November to 20 December 2026, up to commit `5b35b98`): the board with its plans, claims, reviews and checks, a Linux user for each agent, the owner credential, commits and pushes by the board, the dashboard, and all benchmarks below.

**New** (since 22 December 2026):

- **The tripwire.** Every record on the board has to match a command somebody really gave. One that does not locks the board. Only the owner's credential unlocks it; being root is not enough.
- **Three containers instead of one.** The GitHub token and the dashboard each have a container of their own. The board's container has no network by default.
- **Read-only board code.** Nothing in a running container can change it, not even root.
- **The alarm on the dashboard.** It says what happened and shows the command that unlocks the board. The sound is off until you switch it on.
- **An optional audit phase** (this branch, `audit-mode`; [how it works](docs/AUDIT_MODE.md)). Fresh AI auditors read a read-only copy of the finished code, in a container without a network, and grade what is wrong. The board runs their examples itself: a finding is proven or refused, and after the fix it is proven fixed. A finding without an example only counts as seen.

**Not covered.** The tripwire notices a break-in, it does not make one impossible, and a very short one can go unseen ([limits](BOARD_SYSTEM.md#89-meltdown-the-tripwire-on-by-default)). An audit is only as good as its auditors: finding nothing does not prove that there is nothing. What agents and auditors read goes to your AI provider, as in every Claude Code session.

### Try the tripwire in one command

![Somebody with root writes a fake review. The board locks, root cannot open it, the owner can](docs/tripwire.gif)

No AI, no key, no GitHub account. You need Docker and Git. On Windows, use Git Bash:
```
git clone https://github.com/Rishav1-dev/DMAOS.git && cd DMAOS && sh demo/tripwire_demo.sh
```
It takes about a minute. The first time takes some minutes more, because Docker builds the image. It runs in a throwaway container without a network and does not touch your board.

Two scripted agents work on a real board. There is no known way in, so the script opens one by hand: as root, it writes a review that nobody gave. You see the board lock, root fail to unlock it, and the owner's credential open it again. It shows only the tripwire, not the three containers.

## Start here

You need Docker, Git, and Claude Code, plus a GitHub repository for your project and a fine-grained token for it. The [Requirements](#requirements) section has the details.

New to DMAOS? Follow the step-by-step walkthrough in [follow_the_board.md](follow_the_board.md).

Already know it? Jump to [Install](#install-exact-steps).

---

## What you get

The task board hands out work with atomic claims, keeps tasks in dependency order, and tracks file ownership and locks. The board also has a planning phase: an agent proposes a plan, and you approve it.

- **Peer review for every module.** The board runs the approved checks on a merged copy of the code first.
- **Enforced identity.** Every agent is its own Linux user. The board learns who is calling from the kernel, and agents never hold an ID.
- The board commits and pushes what passed, under your name, with a token that sits in a container of its own, away from the agents.
- Each terminal you start becomes an agent (A1, A2 …) by itself. If an agent drops and you open a new terminal, it comes back as the same agent with its claimed work.
- The dashboard at `http://localhost:4747` can send optional Windows/macOS notifications for a plan waiting, a task done, a review failed or a push.
- You can run several projects, one active at a time. A paused project stays frozen where it was.
- **A tripwire behind the walls.** Every record on the board has to match a command somebody really gave. One that does not locks everything, and only you can unlock it. See it in a minute, without AI: `sh demo/tripwire_demo.sh`
- **An optional audit at the end.** When the last module is done, the board asks whether fresh AI auditors should read the finished code, in a container of their own without a network. The board runs their examples itself, so a finding with an example is proven before you see it, and proven fixed after the fix. Files that nobody reviewed are listed.

## How it works

```
 Your PC                                   Docker container "dmaos"
 ───────                                   ────────────────────────
 terminal 1: claude  ──MCP──►  dmaos-connect ─► agent1 ─┐
 terminal 2: claude  ──MCP──►  dmaos-connect ─► agent2 ─┼─► board service ─► SQLite board
 (your own sign-in)                                     │        │
 browser ◄────────── dashboard (127.0.0.1:4747) ◄───────┘        └─► git: commit + push what passed
```

- Each Claude Code session starts `docker exec … dmaos-connect`.
  - `dmaos-connect` picks the session's agent, becomes that Linux user for good, and runs DMAOS's MCP server.
  - The MCP server has five tools: `board`, `shell`, `read_file`, `write_file`, `edit_file`.
- The `agent/` folder switches off Claude Code's own PC tools, so agents work only inside the container.

---

## Requirements

- **Docker:**
  - Windows or macOS: [Docker Desktop](https://www.docker.com/products/docker-desktop/), running.
  - Linux: Docker Engine with the Compose plugin (`docker compose version` must work).
- **Git:** to download the code. Without Git, use the ZIP download below.
- **Claude Code:** installed and signed in with **your own** Claude plan (Pro/Max) or your own API key. See [claude.com/claude-code](https://claude.com/claude-code).
- **A GitHub repository** for the project the agents will build, and a **fine-grained token** for it:
  1. GitHub → Settings → Developer settings → Fine-grained tokens → Generate new token.
  2. Repository access: **Only select repositories** → your project's repository.
  3. Permissions: **Contents → Read and write**. Nothing else.
  4. Copy the token. You paste it once during setup. It's kept in a container of its own that no agent can reach.

## Install (exact steps)

### 1. Download

**Windows (PowerShell):**
```powershell
cd $env:USERPROFILE
git clone https://github.com/Rishav1-dev/DMAOS.git
cd DMAOS
```

**macOS / Linux (Terminal):**
```bash
cd ~
git clone https://github.com/Rishav1-dev/DMAOS.git
cd DMAOS
```

**Without Git:**
1. Open https://github.com/Rishav1-dev/DMAOS.
2. Click **Code → Download ZIP**.
3. Extract the ZIP, for example to `C:\Users\<you>\DMAOS` or `~/DMAOS`.
4. Open a terminal in that folder.

### 2. Build and start the containers

Run this in the `DMAOS` folder:
```
docker compose up -d --build
```
The first build takes a few minutes. To check it started:
```
docker compose logs
```
It should say: `dmaos: not set up yet. Run once, in the DMAOS folder:  docker compose run --rm setup`.

### 3. Set it up (once)

```
docker compose run --rm setup
```
It asks four things, **git first**:
1. **Repository URL:** your project's repository, e.g. `https://github.com/you/your-project.git`.
2. **Your git name:** the commits the board makes are under it.
3. **Your git email.**
4. **Push token:** paste the fine-grained token. Nothing shows while you paste; that's normal.

It then:
- creates the agent users and their hidden IDs
- starts the board service and the dashboard
- clones your project into the container

**It shows your owner credential once.** Save it in your password manager. You need it for owner actions, such as approving a plan. It's stored nowhere readable.

Open the dashboard: **http://localhost:4747**

### 4. Start agents

Open a terminal **in the `agent` folder of the DMAOS folder you downloaded** and start Claude Code:

**Windows (PowerShell):**
```powershell
cd $env:USERPROFILE\DMAOS\agent
claude
```
**macOS / Linux:**
```bash
cd ~/DMAOS/agent
claude
```

- The first time, Claude Code asks you to trust the folder and enable the `dmaos` server: say yes. Type `/mcp` to check that `dmaos` is connected.
- **One terminal is one agent.** Open another terminal and run the same two lines for a second agent, and so on, up to 9.
- On a new board the first agent is the **planner**. Tell it what you want built. It writes a plan, and you approve it:
  ```
  docker exec -it dmaos board plan show --owner
  docker exec -it dmaos board plan approve --version 1 --with-checks --owner
  ```
  Use the version number `plan show` prints (after a rejection the new plan is v2, v3, ...); drop `--with-checks` to look at each check yourself. It asks for your owner credential, hidden. After that the agents claim tasks, build, review each other's modules, and the board pushes what passed.
- **An agent dropped?** Run `claude` again in the `agent` folder. If that agent still holds claimed work, the new session comes back as the same agent. `claude --resume` lets you pick its conversation too.

## Everyday commands (you, the owner)

Owner commands run inside the container. From any terminal:
```
docker exec -it dmaos board status --owner      # the board and every decision waiting for you
docker exec -it dmaos board help --owner        # all owner commands
docker exec -it dmaos board help --agent        # all agent commands
```

Optional, on Windows: make `board` type itself. Add this line to your PowerShell profile (`notepad $PROFILE`):
```powershell
function board { docker exec -it dmaos board @args }
```
Then `board status --owner` works directly.

Useful ones:

| Command | What it does |
|---|---|
| `board plan show\|approve\|reject --owner` | the plan waiting for you |
| `board approve ID --owner` | approve a task an agent proposed |
| `board audit start\|skip --owner` | the optional audit after the last module ([how it works](docs/AUDIT_MODE.md)) |
| `board push list\|approve\|retry KEY --owner` | pushes waiting for you, e.g. sensitive files |
| `docker compose run --rm setup project NAME` (in the `DMAOS` folder), then `board project switch NAME --owner` | several projects, one active |
| `board agent list` | every agent and when its ID was made |
| `board agent new-id A3 --owner` | stop an agent's ID at once |
| `board check-walls` | check that agents cannot read the board, the IDs or each other |

## Optional: edit files yourself in VS Code

The **DMAOS owner guard** extension lets you edit project files from VS Code attached to the container, without
stepping on the agents. A file the board is still using (claimed by an agent, in review or testing, or waiting on
another task) opens read-only with a warning, and you can either edit it anyway or copy the command that takes the
task over. The status bar shows the board's state, for example `Board: you hold TA3`.

The extension only reads the dashboard. It holds no credential and can never change the board. Install it from the
ready-built `vscode/dmaos-owner-guard-0.1.0.vsix` in your own clone on your PC. A copy inside the container is not safe:
agents can write there. The steps are in [`vscode/dmaos-owner-guard/README.md`](vscode/dmaos-owner-guard/README.md).

## Using your AI plans: please read

- **DMAOS never handles your AI credentials.** You sign in to Claude Code yourself, with your own plan or API key. DMAOS only starts tools inside its container.
- **One person, one account.** Every agent is another session of *your* account. Never share an account between people; the providers forbid it.
- **All agents share your plan's usage limit.** More agents use the limit faster. DMAOS never works around limits or swaps accounts.
- **At work, check your company's AI policy** before using it on company code. For code that may not leave your machine, use a local model.
- These rules come from the providers' terms. Check their current terms yourself:
  - [Claude Code legal and compliance](https://code.claude.com/docs/en/legal-and-compliance)
  - [Anthropic consumer terms](https://www.anthropic.com/legal/consumer-terms)
  - [OpenAI terms of use](https://openai.com/policies/row-terms-of-use/)

## Security model, in short

Each agent is its own Linux user. The board service asks the kernel who is calling (`SO_PEERCRED`) and checks that user's hidden ID, which the agent can't read.

- **Walls.** Agents can't read the board's code, its database, the IDs or each other's homes. Approved checks run as a separate `sandbox` user, in a throwaway copy of the code.
- **Git.** The push token is in a container of its own, which only takes one reviewed commit at a time. Agents never commit or push, and sensitive files (scripts, workflows) wait for your approval.
- **Three containers.** `dmaos` (board and agents) has no network and no token. `dmaos-push` has the token and no agents. `dmaos-dashboard` has the web page on `127.0.0.1` and nothing else.
- **Read-only.** Nothing in a running container can change the board's code, not even root. The board's container drops all capabilities except six, sets `no-new-privileges`, and has process and memory limits.
- **The optional audit** runs in one more container, without a network and without any rights. The auditors get a read-only copy of your code and nothing else: no board, no internet.
- On your PC, the `agent/` folder's settings switch off Claude Code's own file and shell tools, so agents act only inside the container.

## Update

In the `DMAOS` folder:
```
git pull
docker compose up -d --build
```
The new image has the new code; your board, IDs, git settings and projects live in volumes and stay. If `docker compose logs` says `not set up yet` after an update, run `docker compose run --rm setup` once: it moves your data over.

## Backup, stop and uninstall

- **Stop:** `docker compose stop`. **Start again:** `docker compose start`.
- **Remove the containers but keep all data:** `docker compose down`.
- **Delete everything, including the board and your projects in the container:** `docker compose down -v`. This can't be undone. Push your project to GitHub first.
- **Back up the volumes:** volumes aren't backups, and a Docker Desktop reset deletes them. Back up with:
  ```
  docker run --rm -v dmaos-workspace:/w:ro -v dmaos-board:/b:ro -v dmaos-config:/c:ro -v dmaos-gitdata:/g:ro -v dmaos-owner:/o:ro -v dmaos-push:/p:ro -v "${PWD}:/out" debian:bookworm-slim tar czf /out/dmaos-backup.tgz /w /b /c /g /o /p
  ```
  This writes `dmaos-backup.tgz` into the current folder. It contains your GitHub token: keep it private. The volumes always have these names (`docker volume ls`).

## Troubleshooting

| Problem | Fix |
|---|---|
| `port is already allocated` | Another program uses 4747. Start with another port: `DMAOS_PORT=4748 docker compose up -d` (PowerShell: `$env:DMAOS_PORT="4748"; docker compose up -d`). |
| Setup says the URL or token is wrong | `docker compose run --rm setup token`: Enter keeps the saved answers; paste a new token. Then run `docker compose run --rm setup` again. |
| The board is locked | The tripwire saw a break-in; the dashboard says what. Then: `docker compose run --rm setup unlock` with your owner credential. |
| `no configuration file provided` | `docker compose` must run in the `DMAOS` folder. `docker exec -it dmaos …` works from anywhere. |
| `/mcp` shows `dmaos` failed | Is Docker running? Is the container up (`docker ps` shows `dmaos`)? Did you start `claude` inside the `agent` folder? |
| Claude Code says "API Usage Billing" but you have a plan | That's your Claude Code sign-in, not DMAOS. In Claude Code: `/logout`, then `/login` and choose your Claude subscription. |

## Benchmarks

Every number below comes from a real run: provider cost, wall-clock time, and correctness checked by tests the agents never saw.

| Benchmark | What was measured | Result |
|---|---|---|
| **A real project from a written spec** (Dungeon Engine) | An agent plans it, the plan is approved, three agents build it; a feature request arrives mid-run; 52 hidden acceptance tests score the result | **14 of 14 tasks, 52 of 52 hidden tests passed**, in 287 s for $1.87 (best of five runs). In a later comparison one agent alone also passed 52 of 52, in 123 s for $0.43; two agents on the board took 254 s and $1.31 |
| **Ten library reimplementations** | Two agents on the board against one agent alone, each result checked against the real library | **0.6 to 0.85x the time** at **1.3 to 1.5x the cost** |
| **A larger, connected project** (LedgerLite, bookkeeping, about 3,000 lines) | Same comparison; 175 hidden acceptance tests score the result | **About the same time** (476 s against 481 s) at **2.6x the cost** ($3.70 against $1.42), 175 of 175 passed. This is the newest run. Six runs on earlier versions of the board took 465 to 648 s and $2.82 to $4.50, and passed 173 to 175. One agent: mean of two runs, 174 and 175 passed |
| **Long single tasks** (14 tasks) | Same comparison | No time gain (0.98x), 1.57x the cost |
| **Effort estimates** (100-task calibration run) | How far the board's estimate is from the real time | Typical miss down from **3.4x to 1.18x**, replayed afterwards on the data of that run |

The board buys review, enforced rules and evidence, not savings: every board call is another model turn. Most numbers
are one run each, so small differences are noise. The hidden tests of the Dungeon Engine were checked first against a
reference implementation and against planted bugs (every planted bug was caught). The runs, with their setup and their
failures, are in [`tests/benchmark_results.md`](tests/benchmark_results.md); the LedgerLite runs and the later Dungeon
Engine comparison are not in it yet. The Dungeon Engine spec and its hidden tests are in
[`tests/bench_project/`](tests/bench_project/), so you can rerun it.

## For developers

**Where to read next:**

| Document | What it covers |
|---|---|
| [`README.md`](README.md) | install and daily use |
| [`follow_the_board.md`](follow_the_board.md) | step-by-step walkthrough for a first project |
| [`BOARD_SYSTEM.md`](BOARD_SYSTEM.md) | how the board works and why |
| [`ARCHITECTURE.md`](ARCHITECTURE.md) | code map for developers |
| [`docs/AUDIT_MODE.md`](docs/AUDIT_MODE.md) | the optional audit phase: how to run it, and its limits |
| [`docs/HISTORY.md`](docs/HISTORY.md) | what was built, stage by stage |
| [`docs/JOURNEY.md`](docs/JOURNEY.md) | how the project got here |
| [`tests/benchmark_results.md`](tests/benchmark_results.md) | every benchmark run |

- **Tests:** the suites in `tests/` run in a throwaway container and never touch your board:
  ```
  docker build --target tools -t dmaos-tools .
  docker run --rm --init --network none --entrypoint sh -v "${PWD}:/src:ro" dmaos-tools -c "cp -r /src /tmp/t && cd /tmp/t && sh tests/test_v3.sh"
  ```
  `sh tests/test_containers.sh` starts the real containers under throwaway names, attacks them as root and removes them.
  `sh tests/test_audit_container.sh` does the same for the audit: a finding, the fix and the proof.
- **Without Docker,** for a quick look only: `python3 board.py --help`, the cooperative mode, with no identity enforcement.

## How it was built

DMAOS was built and accelerated with the use of AI coding agents, but all the design and architecture decisions were
made by me. I directed and tested every change; the test suites in `tests/` and the benchmarks above check the result.

## License

MIT. See [`LICENSE`](LICENSE).

DMAOS is an independent project. It is not affiliated with, endorsed by or sponsored by Anthropic, OpenAI or Docker. Claude and Claude Code are trademarks of Anthropic; other names belong to their owners and are used only to describe compatibility.
