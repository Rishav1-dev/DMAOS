# DMAOS design: how the board works and why

DMAOS (Deterministic Multi-Agent Orchestration System) coordinates several AI coding agents working on one project. BOARD_SYSTEM.md explains the design, the security model and the reasons behind them. For installing and using DMAOS, read [README.md](README.md).

## Contents
1. [The problem](#1-the-problem)
2. [Principles](#2-principles)
3. [Architecture](#3-architecture)
4. [Tasks: lifecycle, order and ownership](#4-tasks-lifecycle-order-and-ownership)
5. [Planning phase and modules](#5-planning-phase-and-modules)
6. [Review and checks](#6-review-and-checks)
7. [Git: the board commits and pushes](#7-git-the-board-commits-and-pushes)
8. [Identity, enforcement and security](#8-identity-enforcement-and-security)
9. [Agents: the MCP connection](#9-agents-the-mcp-connection)
10. [Several projects](#10-several-projects)
11. [Dashboard and notifications](#11-dashboard-and-notifications)
12. [Install and operations](#12-install-and-operations)
13. [Cost and speed](#13-cost-and-speed)
14. [Known limits](#14-known-limits)

---

## 1. The problem

Two or more agents in one project folder, with no shared authority, do four things wrong:
- they take the same task
- they ignore dependencies
- they edit the same files
- they skip testing

DMAOS is that shared authority. It does five jobs:
1. **Assignment:** one agent per task; claims are atomic.
2. **Ordering:** a task waits until the tasks it needs are done.
3. **Quality gate:** another agent reviews every module, and the board runs its approved checks first.
4. **Delivery:** the board commits and pushes only the reviewed code.
5. **Recovery and visibility:** abandoned work is reopened, and a dashboard shows everything.

## 2. Principles

- **Deterministic:** the board is a rules engine in Python (standard library) and SQLite. No model runs inside it, and the same inputs give the same decisions.
- **Enforced, not advisory:** rules that matter are enforced by the operating system and the board service, not by asking agents to behave.
- **The board does the bookkeeping:** diffs, check runs, commits and notices are done by the board, so agents spend no tokens on them and cannot misreport them.
- **No AI credentials:** DMAOS never asks for, sees, stores or passes an AI sign-in or API key. Agents are the user's own AI tool sessions.
- **Fewer agent turns:** a feature may not add an agent tool call. The board does more work so agents take fewer turns.

## 3. Architecture

| Part | File | Runs as | Role |
|---|---|---|---|
| Board core | `board.py` | `boardsvc` | Database, commands, tasks, locks, messages, events, exports |
| Board extensions | `board_v3.py` and its parts (`board_who.py`, `board_backup.py`, `board_status.py`, `board_flow.py`, `board_checks.py`, `board_review.py`, `board_rounds.py`, `board_early.py`, `board_runtest.py`, `board_fresh.py`, `board_again.py`, `board_map.py`, `board_langs.py`), `board_extra.py`, `board_plan.py`, `board_project.py`, `board_identity.py`, `board_help.py` | `boardsvc` | Modules, briefs, checks, planning, identity, takeover, owner commands |
| Git policy | `board_git.py` | `boardsvc` | What to push, held and gated pushes |
| Project switching | `board_switch.py` | `boardsvc` | Pause and resume a project's board |
| Board service | `setup/boardd.py` | root | Listens on local sockets, learns each caller's identity from the kernel, runs the board as `boardsvc`, runs checks as `sandbox` |
| Git operations | `setup/gitops.py` | root, `gitsvc`, `gitsync` | Test copies, held bytes, commit and push, syncing the shared folder |
| Client | `setup/board_client.py` | the caller | `/usr/local/bin/board`: relays a command to the service; owner commands |
| Agent connection | `setup/dmaos_connect.py` | root, briefly | Picks a session's agent, records it, becomes that agent's user |
| MCP server | `setup/mcp_server.py` | the agent's user | Five tools for the agent: `board`, `shell`, `read_file`, `write_file`, `edit_file` |
| Projects | `setup/projects.py` | root | Registry of projects; add, switch, list |
| Dashboard | `board_web.py` writes its data, `board_view.py` and `dashboard/` serve it | `boardsvc` | Read-only web page on `127.0.0.1:4747`, in a container of its own |
| Push service | `setup/pushd.py` | `gitsvc` | Holds the GitHub token in a container of its own; fetches main and pushes one commit at a time |
| Setup | `setup/setup.sh`, `docker/` | root | Users, permissions, install, service start, compose entry point |

**Linux users:**
- `agent1` … `agent9`: the agents
- `boardsvc`: the board
- `sandbox`: runs checks
- `gitsvc`: the board's git copy; in the push container, the only reader of the push token
- `gitsync`: moves the shared folder's git pointer
- `owner`: for editing files in VS Code
- root: the service, the setup, and owner commands through `docker exec`

**Data:**
- `/var/lib/board`: the SQLite database (WAL mode), readable only by `boardsvc`
- `/var/lib/dmaos-state`: hidden IDs, who is who, git settings without the token, project registry (root)
- `/etc/dmaos`: config, the tripwire's switch and the public half of the owner's key; only the setup container can write it
- `/var/lib/dmaos`: the board's own git copy, test copies, held bytes
- `/workspace`: projects
- `/var/lib/dmaos-push`: the token, only in the push container and the setup container

Each is a named Docker volume. In a container made by hand (`setup.sh install`, no compose) there is one container: the IDs, the settings and the token are then all under `/etc/dmaos`, and the code can be changed by root.

## 4. Tasks: lifecycle, order and ownership

```
 add (agent) -> PROPOSED --approve (owner)--> todo (WAITING or READY)
 add (owner) --------------------------------^
                                       claim / board wait
                                             v
     claimed --quiet 10 min--> INCOMPLETE --(another agent takes over)--> claimed
        |
     submit --(board runs approved checks)--> review --test (other agent)--> testing
                                                                    |-- fail --> todo (reason kept)
                                                                    '-- pass --> committed and pushed --> done
```

| Rule | What the board does |
|---|---|
| Atomic claims | Every write is one `BEGIN IMMEDIATE` SQLite transaction, so two agents can never claim the same task. |
| Dependencies | A task with unfinished `needs` is WAITING and can't be claimed. A need is met only once it is DONE (reviewed and merged into main), inside a module too. Ready tasks go by how many others wait on them, then by number. |
| Dependencies nobody wrote down | At submit, the board reads the task's imports and refuses an import of a file that another unfinished task makes, with a next step attached (see below). |
| One file set | A test copy is main plus the task's own files (and its split parts). `board verify` reruns the review's held copy, so the reviewer and the checks always see the same code. |
| Disputed checks and stuck tasks | An agent that thinks an approved check contradicts the spec files a dispute instead of bending its code. The owner sees `DISPUTED` or `STUCK` in the status (see below). |
| File ownership | A claim is refused while another running task owns one of its files. Each agent holds one task at a time. |
| Refusals explain themselves | Every refusal says why, and what to do next. |
| Takeover | A claimed task with no activity (file changes or board commands) for 10 minutes is reopened as INCOMPLETE. The next agent gets the partial work and a takeover note. |
| Pings | Each agent's next board command starts with `NEW SINCE YOUR LAST CHECK`, a list of what changed since its last command. Agents can't interrupt each other, so this is how they hear. |
| Diffs | The board records each task's changes itself (unified diffs per file), shown on the dashboard's Diffs page. |

The refusal for an import of unfinished work offers three ways out: wait for it (`board wait`), take it first if nobody has (`board release` yours, `board claim` it), or, when tasks import one another in a circle of any length, ask the owner to join them into one task.

For disputes: an agent that believes an approved check contradicts the spec runs `board check dispute TASK N "why"` instead of bending its code, and a failed submit says so. The owner's status shows `DISPUTED: ...` first, with the commands to replace the check or keep it (`board check keep`); removing a check closes its dispute. A check that fails 4 times in a row for the same agent (`BOARD_STUCK_FAILS`) shows `STUCK: ...` to the owner. Review sheets tell the reviewer to fail code that only exists to pass a check.

## 5. Planning phase and modules

- A new board starts in **planning**. The first agent becomes the planner: it asks the owner what to build and submits a plan (`board plan format` shows the format).
- The owner approves or rejects the plan (`board plan approve|reject --owner`). Approval creates the modules and tasks (IDs like `TA1`, `TB2`).
- **Modules** are self-contained areas with their own folders. Tasks inside a module can be claimed together, and a module is reviewed as a whole.
- **Balancing:** when work becomes free, the board shares it out by estimated size.
- **Plans grow during the project.** Few features are known at the start, so the plan grows as the work goes on.
  - Any agent may submit an **addition** in the work phase: new modules, more tasks for an existing module.
  - The owner asks for a feature with `board plan request "TEXT" --owner`. The request goes to the planner while the planner is active, otherwise to the next agent that uses the board, and an agent in `board wait` wakes for it. The addition it submits is tied to the request; approving it marks the request done.
  - An addition may also change work **nobody has started**:
    - `--TA3 edit:` changes only the fields it gives;
    - `--TA4 drop: reason` removes a task, and any task that needs it must be edited in the same plan;
    - `module B widen: folder/` gives a module more folders.
  - Finished work is never rewritten; rework is new tasks. Everything is checked again at approval, and a task started meanwhile stops the whole approval.
  - `board plan requests` shows each request: open (who has it) or done (which plan).

## 6. Review and checks

- **Reviewer:** a different agent family must review a module (see 8.3). If only one family exists, a sibling may review, and that is recorded.
- **Run test:** before any review the board loads the module's code together with main and starts the program. Code that doesn't run (bad syntax, a missing name, a broken import) goes back to its author and costs no review. What may only be missing on this machine (a package, an environment variable) is a note. Switch: `board setting run_test on|off`.
- **Module claims:** on a new board each planned module is one claim, one submit and one review. `board setting claim_unit task` (owner) goes back to single tasks; a board that already had tasks before this became the default keeps them.
- **Examples at a pass:** the reviewer gives one example for each code file of the module, worked out from the spec (`board pass M1 --close --example "CODE => RESULT"`). The board runs them on the reviewed code and refuses the pass when one differs. Switch: `board setting review_example on|off` (on with module claims).
- **No stake in the result:** nobody reviews a module that their own unfinished work builds on. A free agent does it; if there is none, the board asks the agent to start a subagent (`A1.1`) that does this one review and stops. If nobody came after two requests, the board asks the owner to open one more agent window (dashboard popup, `board status --owner`); that agent gets the review. Switch: `board setting fresh_review on|off` (on with module claims). The board trusts the label: it can't see who types it.
- **A bad module that got through:** `board bug TASK "what is wrong"` makes a task that fixes it and tags every module that builds on it, directly or through others, `REVIEW AGAIN`. Nothing moves until the fix has passed. Then finished modules go to review again, where the reviewer sees the bug and what the fix changed, and waiting ones go back to their author. If the fix changed no code, the tags go away.
- **Recheck after every merge:** the board keeps the examples reviewers gave and runs them again on the main copy. If one comes out differently now, its module goes to review again (at most 3 times, then the owner is told). It finds work that used to be right, not a mistake that was there from the start. Switch for both: `board setting review_again on|off` (on with module claims).
- **Checks:** optional, when the owner asks for them. Tasks can carry check commands written at planning time. Only owner-approved checks run.
- **Test copy:** the board runs the checks as the `sandbox` user, in a fresh **test copy**: main plus the module's files. They have a timeout and a clean environment, and can't reach the board, the IDs or the live project folder.
- **What the reviewer gets:** the check results and the stored diff in one command, so reviewing costs few turns.
- **Fail:** the module goes back to its author with the reason.
- **Changes after submit:** a pass is refused if a module file changed during review, so the reviewed bytes are identical to what ships.

### 6.1 The optional audit phase

After the last module the board asks the owner once: `ALL MODULES COMPLETED. PROCEED WITH OPTIONAL AUDIT PHASE?` Nothing starts without a yes. How to run it and its limits: [docs/AUDIT_MODE.md](docs/AUDIT_MODE.md).

- **The way out:** `board audit start --owner` writes a clean copy of main into the volume `dmaos-audit-in`. The auditors' container (`dmaos-auditors`, compose profile `audit`, no network, no rights) mounts it read-only.
- **Fresh eyes:** an auditor gets the code and its task, nothing of the board or of the agents who wrote it.
- **The way back:** each auditor writes one file into `dmaos-audit-out`, which the board mounts read-only and treats as untrusted. The kernel says who wrote it, every field is checked, and text loses its control characters.
- **Examples are run by the board:** `run`, `now` and `should be`, in the same sandbox as every check, on a copy of the version that was read. Another result than `now`: refused, and the auditor hears the real one (`answers.json`, next to the copies). No example, or one that cannot be run after three tries: "seen in the code", never "proven".
- **One place, two auditors:** one finding with both texts. Never two issues of one auditor, and never into a finding the owner has decided on.
- **The owner decides** on each finding. `accept` makes an owner request (section 5), so a fix is planned, approved, built and reviewed like all work.
- **Fixed means proven:** when everything is in main again, the board takes the new version by itself and runs the examples on it. Only `should be` counts.
- **Not reviewed is said:** a file counts only when an auditor read all of it and sent a report after that. A changed file has to be reviewed again. `board audit start --owner` gives out only what is left.
- Agents cannot start, skip or read an audit. Their own `board audit [--minutes N]` is something else: files changed outside the running tasks.

## 7. Git: the board commits and pushes

Agents never run `git commit` or `git push`, and hold no git credential. The board does every push itself, in the nine steps below.

| Step | What happens |
|---|---|
| 1. Setup, once (owner, on the PC) | `docker compose run --rm setup` asks for the repository URL, the owner's git name and email, and a fine-grained token (Contents: read and write, this repository only). The token goes into the push container's volume, which the board's container does not have. Git reads it there only through `askpass.sh`, which prints `x-access-token` as the username and the token file as the password, so the token never appears in a URL, an argument list or a log. The board then clones its **own copy** of the repository (`/var/lib/dmaos/git/repo`, `gitsvc` 0700). Agents can't see it. |
| 2. Submit | The author submits a module. The board records the real changes per file and compares them with the module's declared files; changes outside them are flagged. |
| 3. Test copy | The root service builds a fresh copy: `git archive` of main from the board's copy, plus the module's files. Module files are read with a safe walk: one file descriptor per path step, `O_NOFOLLOW` at every step, so a symlink or a swapped folder can't redirect the read. The owner-approved checks run there as `sandbox`, with a clean environment and a timeout. |
| 4. Review | Another agent family gets the check results and the stored diff, and passes or fails. |
| 5. Pass = freeze | The pass is refused if any module file changed since submit, so the reviewed bytes are what ships. The board copies those exact bytes to a root-only **held** folder with a SHA-256 manifest. |
| 6. Gate | If a held file matches a sensitive path (scripts, CI workflows, hooks, build and package config), the push waits as **gated** until `board push approve KEY --owner`. |
| 7. Commit and push, as `gitsvc` | The held bytes are checked against the manifest and written into the board's copy. The commit is made under the owner's name and email, with no co-author line. The push container gets it as a bundle over a local socket that only root in the board's container can open, checks that it is exactly one commit on top of GitHub's main, and pushes it to main of the one saved repository. It has no other push: no other branch, no rewritten history, no other address. If the push is rejected because main moved, the board fetches, re-applies on top and tries **once** more. If it still fails, or GitHub is unreachable, the push is **held** for `board push retry KEY --owner`; nothing is lost. A module whose files already equal main is recorded as **empty**. It is written down before it starts, so a push that a power cut interrupted stands in `board push list`. |
| 8. Sync the shared folder, as `gitsync` | The agents' project folder is moved to the new main with an incremental `git bundle`: only commits it lacks, with a full bundle as fallback. It refuses an unrelated history, and it refuses when the folder's origin isn't the configured repository, so a stray clone can never receive the push. `gitsync` has only the agents' group rights, so a hook an agent planted gains nothing. |
| Commits of other people | Before each push the board looks at what others put on GitHub since the last one: the owner on github.com, a merged pull request, another PC. Files nobody changed here are replaced. Where an agent changed other lines of the same file, git merges both. Where the same lines were changed, both versions stand in the agent's file between `<<<<<<<` and `>>>>>>>`, and it cannot be submitted until its author has decided. A file that is no text is replaced, and the agents' version is kept as `NAME.yours`. The agents hear of it in their news. If the file was under review at that moment, the push waits: send it back, the author then has both. |
| 9. Record | Every state is an event the owner sees: pushed (with hash), gated, held, empty. Files changed outside any task are never pushed; they're listed on `board status --owner` until someone makes a task for them. |

Branch protection on GitHub should block force pushes and branch deletion, but must not require pull requests: the board pushes straight to main.

## 8. Identity, enforcement and security

### 8.1 Who is calling
- Every `board` command goes through `/usr/local/bin/board`, which sends it over a Unix socket (`/run/dmaos/board.sock`, `root:boardusers` 0660) to the root service `boardd`.
- `boardd` asks the kernel for the caller's uid (`SO_PEERCRED`). The client sends no identity of its own, so it can't lie.
- For an agent user, `boardd` reads that user's 20-character ID from `/var/lib/dmaos-state/ids/agentN.id` (root, 0700 folder). It then runs `board.py` as `boardsvc`, passing the OS user and the ID in its environment, which only `boardsvc` and root can read.
- `board.py` checks the ID's hash against its table **and** that the ID belongs to that OS user. A mismatch is refused, recorded, and repeated failures raise a SECURITY event for the owner.
- `--as` can only name the caller's own sub-agents (`A1.1` under `A1`); anything else is refused and recorded.
- **The owner:** root in the container (the Exec tab or `docker exec`). Owner-only actions also need the owner credential, typed hidden and checked against its stored hash; it's never stored readable. Root without the credential gets only read-only commands.

### 8.2 What the board enforces, and where
| Rule | Enforced by |
|---|---|
| One agent per task, no double claims | one SQLite `BEGIN IMMEDIATE` transaction per write |
| Order | a task with unfinished `needs` cannot be claimed |
| File ownership | a claim is refused while another running task owns one of its files |
| Stay in your module | the board's own diff at submit; out-of-module changes flagged |
| Real checks | only owner-approved check commands run, by the board, as `sandbox`, in a test copy |
| Independent review | the reviewer must be another family (sibling review only when one family exists, recorded) |
| Reviewed bytes ship | pass refused on any change after submit; held bytes with a manifest |
| Owner-only decisions | plan approval, task approval, removals, settings, push decisions, forced claims: root plus the owner credential |
| Abandoned work | 10 minutes without activity reopens the task for takeover |

### 8.3 Walls (checked by `board check-walls`)
| Who | Cannot |
|---|---|
| agents | read the board code (`/opt/dmaos`, `root:boardsvc` 0750/0640), the database (`/var/lib/board`, `boardsvc` 0700), the IDs, the token, the board's git copy, each other's homes (0700) or processes; signal the service |
| `sandbox` | write the project folder (not in the project group); reach the board |
| `boardsvc` | change its own code (owned by root); read the token |
| `gitsvc` | write the project folder |
| everyone but root | run `dmaos-connect` (`/usr/local/sbin`, root 0700) |
| **root too** | change the code, the client, Python or git (read-only image); read the token (not in this container); change the tripwire's switch or the owner's key (read-only volume); reach the internet (no network) |

### 8.4 Agent sessions
- `dmaos-connect` runs only as root; `docker exec` from the PC is the only way in.
- It takes a lock, picks the agent, records a lease (the session's pid), then becomes that user for good, in one step (groups, gid, uid), with a clean environment. The agent's shell helper changes first; the session waits for it.
- The MCP server runs as that user, so every tool call has that user's rights only.
- A lease whose process is alive is never handed to a second session.
- Files the agent creates are group-writable (umask 002) inside setgid project folders, so other agents of the project can edit them. Folders outside the project stay closed.

### 8.5 The container and the PC
- **Three containers from one image.** Each holds only what it needs, so a break-in into one does not give the others away:

| Container | Has | Does not have |
|---|---|---|
| `dmaos` | the board, the agents, the projects | a network, a port, the token, a way to change its own code |
| `dmaos-push` | the GitHub token, a way to the internet | agents, projects, the board's data, root, any capability, a port |
| `dmaos-dashboard` | the one open port (`127.0.0.1` only), a read-only copy of what the page shows | the token, the board's database, the projects, a way to start or connect to anything, root, any capability |

- **Read-only.** All three run on a read-only file system. What root changes while the container runs (it can write only to the data volumes and to memory) is not code, and a restart starts exactly the image's code again.
- **The setup container** runs only while the owner types a setup command on the PC. It is the only one that can write the token, the switch and the owner's key.
- **All of them:** `no-new-privileges`, no Docker socket, no passwords, no sudo. The board's container keeps six capabilities (CHOWN, DAC_OVERRIDE, FOWNER, SETUID, SETGID, KILL) and has at most 512 processes and 8 GB of memory.
- **If your projects need the internet** while agents work: `DMAOS_BOARD_NETWORK=bridge docker compose up -d`. Then what agents can read can also leave the container.
- **The PC:** the `agent/` folder's settings deny Claude Code's own Bash, Read, Edit, Write, NotebookEdit, Glob and Grep tools, so an agent acts only through DMAOS inside the container. Claude Code enforces this, not DMAOS. The same folder has settings for Codex, Gemini CLI and Hermes Agent that do the same for those tools (`agent/README.md`); they have not been tested with the real tools yet.

### 8.6 Families and sub-agents
- A sub-agent runs inside its parent's session and shares its connection, so the kernel sees the same user. It is labelled `A1.1`, `A1.2` under `A1`, and is part of A1's **family**.
- A family never reviews its own work while another family exists.

### 8.7 Threat model
- **Protected against:**
  - agents taking or breaking each other's work
  - an agent that ignores the rules or is prompt-injected
  - unreviewed code reaching main
  - leaking the push token through agents, arguments or logs
  - symlink and folder-swap tricks on reviewed files
- **Partly protected against:** someone who is root in the board's container. They cannot get the token, change the code or switch off the tripwire's key, but they can still destroy the board's data, and until the board locks they can ask the push container for one more commit on top of main. Such a commit is in `docker logs dmaos-push` and can be reverted; history cannot be rewritten.
- **Not protected against:** someone with control of the host; secrets pasted into ordinary source files (run a secret scanner in your project); an AI tool that ignores its own permission settings.

### 8.8 The command dictionary

The board never runs what an agent sends. `setup/commands.py` lists every command, option and kind of argument an agent may use. The root service looks a request up there before anything starts. What is not in the list is refused and logged, and the board's user never sees it. The owner's commands and switches (`admin`, `approve`, `--force`, `--approved` ...) are not in the agents' list. Command lines that must run (`review-shell`, examples) run in the sandbox, never as the board.

### 8.9 Meltdown: the tripwire (on by default)

The walls keep agents out. The tripwire is for the hole nobody knows about: it watches for what a break-in cannot hide, and one breach locks the whole board. Nothing is planted in the board: no bait, no fake key. It is on from the install, which also teaches it who the owner is (a key made from the owner credential; the credential itself is not stored). A board from before the tripwire learns its owner at the first owner command. `docker compose run --rm setup meltdown off` switches it off. In a container made by hand the same commands are `board meltdown clear|on|off --owner`.

**Locks the board**

| Seen in | What |
|---|---|
| Processes | An agent's program turns into another user (root, a board user, another agent), or starts a program as one |
| | A program that carries an agent's kernel mark runs as root or as a board user |
| | One thread of a program runs as another user than the program itself |
| | An agent's or board user's program holds root's rights, also when it holds them back unused, or keeps a second user for more than 5 seconds |
| Program starts | A board or git user starts anything but git, ctags or git's own helpers, also a program that exists only in memory. It is refused before it runs |
| | The board's dashboard part (`board serve`) starts any program at all. It is refused before it runs |
| Sockets | A board user (service, git, sandbox) calls the board; an agent reaches the inner check or git socket |
| Ledger | Something is written in the name of an agent or the owner who gave no command at that moment. A pass, submit, approval, finished task, approved plan or spec needs exactly the command that makes it, and a pass or submit must be for a task or module that this command named. A wrong date does not help: the command must also have run when the entry appeared |
| | A check counts as passed, but no check ran for that command, or it failed |
| | An old entry, or the result of an earlier check, is changed or deleted |
| | An approved check, an approved plan or a rule (`board setting`, phase, spec) appears, changes or goes away without a command of the owner |
| | A task counts as passed or done without a review, by its own author's review, or without its checks passing |
| | An ID or an ID file is changed or an agent removed without the owner's command, or the list no longer fits the root-only ID store |
| Before main | Work on its way to main has no valid review or checks, or a file on its way belongs to no reviewed task. Looked up again at the last step, also when the owner approves or retries a push; nothing goes on before the watcher has seen the same entries |
| Owner | A credential that the board accepts but the owner never made |
| The tripwire | Its watcher is stopped, frozen or blind for some seconds; it is switched off, or its lock or key changed, by hand |

**Refused and logged, does not lock** (the wall held): unknown commands, owner-only commands and switches, `--as` somebody else, a wrong ID or credential, an OS user that is not enrolled, a copy for main that was made after its review.

**Not logged by the board:** what an agent types in its own shell, and files the kernel does not let it read. Neither reaches the board.

- **While locked:** every command, check, commit and push is refused, what is running is killed, and so is the intruder's program. The agents' IDs are sealed with a key that only the owner's credential can make, and the push container is told to stop: it pushes nothing until the owner unlocks (in a container made by hand the token is sealed too).
- **Unlock, on the PC:** `docker compose run --rm setup unlock` with the owner credential. It is typed into the setup container, not into the one where somebody just broke in. Being root is not enough: deleting the lock file or restarting the service leaves the IDs sealed and the pushes stopped.
- **After the unlock, no review from before it counts.** A break-in can forge a review, and an unlock must not make it a real one. Work that passed but is not in main yet goes back to review; what is in main stays. The agents are told that older news may be false. Settings, plans and checks are not undone: if the evidence names one, look at it yourself.
- **Evidence:** time, reason, program, user, process, its parents and the agent behind it, in `/var/lib/dmaos-state/meltdown.log` (root only) and in `docker logs`, which nothing in the container can take back.
- **Who sees what:** the agent behind it gets a short speech (`monologue.txt` next to that log replaces it), other agents are told to stop, the owner gets the facts and the unlock command, also on the dashboard (with an alarm sound, if switched on there).
- **One list for all projects:** who is who stands in `/var/lib/dmaos-state/identities.db`, not in a project's board. A new ID counts in every project at once. Only root can write the list, the board's own service only reads it, agents cannot see it. An older install moves over at the next start of the service.
- **Only the owner changes an ID:** `board agent new-id A1 --owner` asks for the owner credential; being root is not enough. It does not lock the board. The agent goes on; a command it gives at that very moment may be refused once ("unknown ID") and works when it is given again. If somebody changes the list or an ID file by hand, the board locks at the first change, so the evidence stays one line and not hundreds. While the board is locked no ID can be made. Root can still add a new agent (`board agent add`).
- **A new owner credential:** `docker compose run --rm setup owner-id`, on the PC. From inside the board's container nobody can replace it, not even root.
- **Lost the owner credential?** While the board is not locked, the same command makes a new one. A locked board has no way in without the credential: keep it in a password manager.
- **A restart of the service** lets running commands finish (up to 10 seconds) and sends away who only waits for news; `board wait` finds the new service by itself. The service takes no command before the watcher has had its first look.
- **Cost:** about 4% of one processor core. A board command takes as long as without it.
- **Limits:** it is an alarm with a brake, not a wall.
  - A program that is root for only a few milliseconds (one thread: a fifth of a second) can go unseen, unless it also touches the ledger, a socket or main.
  - A bug that only shows an agent something it should not read trips nothing, and neither does an extra group.
  - One ordinary case still locks: a root script that starts a program of its own in the background and then turns into an agent (`helper & exec setpriv --reuid agent1 ...`). It looks exactly like an agent that started a program as root. Start the helper from another script.
  - Whoever takes over the board's own process while an agent's command runs can still write in that agent's name what this command may write, for the task it names. The review by a second agent and the checks before main stay.
  - What an example or a check of the form `COMMAND => RESULT` printed is compared by the board, not by the root service: a board process that was taken over could call a wrong result right.
  - Whoever is really root in the board's container can still destroy its data, but cannot continue as the owner, get the token or change the code.

## 9. Agents: the MCP connection

- **Starting a session:** the user starts their AI tool in the repository's `agent/` folder. Its `.mcp.json` runs `docker exec -i dmaos dmaos-connect claude` once per session.
- **`dmaos-connect` runs as root, briefly.** It refuses any other caller, then picks the agent:
  1. an agent whose session dropped while it held claimed work comes back as itself (the one waiting longest first)
  2. otherwise, a free agent
  3. otherwise, a new one, up to `MAX_AGENTS` (at most 9)
- **Bookkeeping:**
  - A root-only lease (the session's process id) and a lock make sure two sessions never get the same agent.
  - It tells the board (`agent_joined`), which tells the owner but not the agents (no extra tokens).
  - It then drops to that agent's user for good and starts the MCP server.
- **The MCP server:**
  - Its instructions are the worker prompt, so the agent starts with `board wait` by itself.
  - Its five tools run with the agent user's rights only.
  - Files it creates are group-writable, so other agents of the project can edit them.
- **Account policy:** every agent is another session of the user's one AI account and shares its usage limit. DMAOS never handles that account.

## 10. Several projects

- **Registry:** `docker compose run --rm setup project NAME`, on the PC, registers a project with its own folder, database, git copy and token. `board project switch NAME` makes it active, and `board project list` shows them all.
- **Paused projects are frozen:** the clock stops, the folder is read-only, and on switching back every timer moves forward by the paused time.
- **During a switch:** board commands are held. Agents learn about the switch on their next command, without an extra turn.

## 11. Dashboard and notifications

- **Dashboard:** a read-only page in a container of its own. The board writes the page's data into a volume (at once after a change, else every 5 seconds); the dashboard only reads it. When the board stops, the page stays up and says since when there is no news. It shows:
  - agents
  - the board's columns
  - dependencies
  - locks
  - the event feed
  - per-task diffs
- **Notifications (optional, per browser):** with "Notify me" on, the page sends desktop notifications while you're not looking at it, for:
  - a plan or a proposed task waiting
  - a task finished
  - a review failed
  - a push done or waiting
  - a task reopened after inactivity
  - a project switch
  - a new agent
  - the board stopped

## 12. Install and operations

- **Install:** `docker compose up -d --build`, then `docker compose run --rm setup` once. See the README.
- **Every container start:** the board starts its service. Users and code are in the image and cannot change while it runs; everything else lives in the volumes.
- **Setup commands, on the PC in the DMAOS folder:** `docker compose run --rm setup` followed by `token`, `project NAME`, `unlock`, `meltdown on|off|status` or `owner-id`.
- **Updates:** `git pull` and a rebuild. The data is kept. An install from before the three containers also needs `docker compose run --rm setup` once: it moves the token and the switch out of the board.
- **Backups:** the volumes. The README has the command. `dmaos-push` holds the token.

## 13. Cost and speed

Measured with real provider usage, tasks checked against reference implementations:
- **Big job** (10 library reimplementations, about 7 minutes of work for one agent): two agents on the board took **0.6 to 0.85x** the time of one agent alone, at **1.3 to 1.5x** the cost (December runs on the MCP path).
- **Long single tasks:** no time gain (0.98x the time, 1.57x the cost).
- **Small jobs:** the board's fixed cost dominates (about **2.7x** the tokens in the November runs).
- **What made the difference:**
  - module-level review
  - checks run by the board
  - briefs printed at claim time
  - one ping that hands over the next work
  - lean worker sessions with few tool definitions

A worker session needs only the `dmaos` MCP server. Every other MCP server, connector or skill plugin left switched on
adds its tool definitions to each turn the agent takes, so switch them off in the folder the agents start in.

Every run and its setup is in `tests/benchmark_results.md`.

### 13.1 Estimates and splits

Estimates decide three things: how hard a task looks at claim (and whether a split is offered), when a running task gets a split suggestion, and how work is dealt to agents. Before 8 tasks have finished, the board uses a formula scaled by its own history; from 8 finished tasks on, it uses a three-point estimate. Sizes are optional, so nobody has to size every task: the planner writes one word per task line, and the fit weighs the sizes by how well they have predicted.

| Part | How it works |
|---|---|
| Before 8 tasks finish | A formula (1 + spec/400 + 0.15 × asserts + 3 × heavy checks + 0.1 × branches, or the plan's size S/M/L/XL = 1/2/4/8 units) times a per-unit time from the board's own history. |
| Model (from 8 finished tasks) | Task times are a fixed ~2 s floor plus a long-tailed part, so the board fits log(time − 2 s) to spec, asserts, files and size. |
| Priors for unseen sizes or inputs | Size: the time ratios measured in the calibration run, S 1 : M 2.4 : L 9.5 : XL 22. Spec: the formula. |
| Outputs per task | A **typical time** (the median), which the brief and `board estimate` show; an **expected time** (the mean), which the dealing adds up; a **9-in-10 time**. |
| Hard | The 9-in-10 time is 2 minutes or more. The split offer at claim goes on that, and the running split suggestion fires once a task runs past it. |
| Module correction | If a module's tasks keep running slower or faster than the model says, its other tasks move with them. The correction counts as 3 extra tasks with no correction, and no single task pulls it by more than 2.7x, so one lucky task barely moves it. |
| Evidence | Offline replays on the 40 test tasks of the 2026-12-05 calibration run; typical miss, lower is better: the live board missed by 3.4x; the fitted model with sizes and the floor by 1.28x; with the family correction 1.18x, with 5 tasks much better and none worse. |
| Rejected on evidence | Matching tasks by the words in their description (1.26 to 1.35x). Tasks that read alike do not take alike times, and the same task run twice varied 2.9x. |

## 14. Known limits

- **Root:** root on the host can bypass everything. Root in the board's container can destroy the board's data and use an agent's identity until the board locks (8.7).
- **VS Code attached to the container** has not been tested since the container is read-only and has no network.
- **The board can't force an agent to act.** It can only refuse moves and offer the next step.
- **The PC wall is the AI tool's.** The settings in `agent/` are enforced by Claude Code, Codex, Gemini CLI or Hermes Agent, not by DMAOS. An agent whose tool gives it a terminal on the PC could use Docker to get around the board. After an update of the tool, check which tools the agent has.
- **Takeover is a heuristic:** a long task that changes no file and runs no command for 10 minutes is reopened.
- **Secrets by filename:** secret detection in diffs goes by filename; a key pasted into a normal source file is not caught there. Run a secret scanner such as gitleaks in your project too.
- **`claude --continue`** reopens the most recent conversation in the folder, which may belong to another agent when several share it. `claude --resume` lets you pick. The board identity is always DMAOS's choice.
- **Estimates are calibrated on one model.** The calibration run used Sonnet only, so the board has no speed factor per agent or model yet, and no task in it depended on another (the dependency count is untested as an input).
- **Tested with Claude Code only so far, benchmarks included.** Codex, Gemini CLI and Hermes Agent have settings in `agent/`, but no run with them has been made.
