# DMAOS code map

This is a map of the code for someone who will change it. It explains where a command goes, which file does what,
how the board files fit together, where the data lives, and which test suite covers what.

- **Why the board works this way:** [BOARD_SYSTEM.md](BOARD_SYSTEM.md).
- **How to use it:** [follow_the_board.md](follow_the_board.md).
- **How it grew:** [docs/HISTORY.md](docs/HISTORY.md).

## 1. One command, end to end

An agent types `board submit TB3` through its MCP tool. This is what happens:

```
agent session (Claude Code, as Linux user agent2)
  -> setup/mcp_server.py        MCP server; its tool "board" runs the client
  -> /usr/local/bin/board       setup/board_client.py: sends the command over a Unix socket
  -> board.sock                 setup/boardd.py (root): the kernel says who called (SO_PEERCRED)
       looks up that user's hidden ID (root-only), then runs board.py as boardsvc
  -> board.py + board_*.py      the board: checks the ID, applies the rules, writes SQLite
       runs checks   -> runner.sock -> boardd runs the command as user "sandbox" in a test copy
       test copies, held bytes, commit and push -> git.sock -> setup/gitops.py (gitsvc / gitsync)
  <- output streamed back in frames, exit code last
```

- **Who the caller is comes from the kernel.** An agent never sees or types its ID. A flag like `--as A1` can't
  change who an agent is.
- **The owner is root plus a credential.** The owner runs `docker exec ... board ... --owner` as root, and the
  client asks for the owner credential without showing it. Token, unlock, switch and a new credential go through the
  setup container (`docker compose run --rm setup ...`), because the board's container cannot write them.
- **Agent code never runs with the board's rights.** Checks run as `sandbox`, which can't read the board, the
  IDs, the token or the project folder.
- **The push token is not in the board's container.** `setup/pushd.py` holds it in the container `dmaos-push` and takes
  one kind of push: exactly one commit on top of main. `gitops.py` hands it over as a bundle on a socket only root reaches.
- **Nothing in a running container can change the code**, root included: the file systems are read-only.

## 2. The board files and how they fit together

The board is one program spread over several files. `board.py` is the core. The other files load into it and
add behaviour through the named hooks listed at the top of `board.py` (`add_hook`, `set_hook`); no file replaces a
function of another. That way the core stays small, and `board.py` shows every place where another file can
change what runs.

| File | Lines | What it holds |
|---|---|---|
| `board.py` | ~1,300 | The core: schema, `tx()` (one `BEGIN IMMEDIATE` per write), tasks, claims, needs (`unmet`), file ownership, locks, events, news, `cmd_*` for the basic commands |
| `board_extra.py` | ~860 | Takeover of silent tasks, auto-next, board-recorded diffs, the commit guard, dashboard export. Loads `board_v3` |
| `board_v3.py` | ~280 | The wiring: `connect()` hands `core` to the parts below, `register()` adds their hooks and commands, news text for new event kinds |
| `board_who.py` | ~260 | Who is acting: `who()`, `require_owner`, owner-only flags, sibling and solo agents, small shared helpers |
| `board_backup.py` | ~80 | The signed state backup |
| `board_status.py` | ~170 | Compact output (one table of rewrite rules) and the status screens |
| `board_flow.py` | ~490 | Offers and the next step, claims, adding tasks, modules, settings, briefs (`board brief`, `board edit`) |
| `board_checks.py` | ~380 | Acceptance checks (`run_checks`, `check_files`, disputes and stuck alerts), `board verify`, the check sandbox, test / pass / fail |
| `board_review.py` | ~370 | What a reviewer reads: the review sheet, outlines of new files, who may review a module, the module test |
| `board_rounds.py` | ~440 | Submit and done, the reviewer's own copy, passing or failing a module, `board wait`, batch claim and submit |
| `board_map.py` | ~270 | The code map: each file's names and inputs, its imports and its task (`board map`, and the finished code a task needs in its brief) |
| `board_early.py` | ~290 | Writing a module before the ones it needs have passed: it waits, then the board checks it |
| `board_runtest.py` | ~320 | Before review: does the code load and start with main? At a pass: the reviewer's examples, run by the board |
| `board_fresh.py` | ~200 | Nobody reviews work their own work builds on: a free agent or a fresh subagent does |
| `board_again.py` | ~240 | A bad module that got through: what builds on it is reviewed again; earlier examples run again after every merge |
| `board_langs.py` | ~400 | The code map for languages other than Python: Universal Ctags in its sandbox mode, or the board's own rule without it |
| `board_plan.py` | ~1,000 | Estimates and dealing in rounds, splits, `independence_problem` and `dependency_problem` (imports read at submit, circles of any length) |
| `board_project.py` | ~1,000 | The planning phase: spec, plan file parser (`_fields`, `CHANGE_RE`), plan approval, owner requests and additions, the owner footer |
| `board_identity.py` | ~260 | IDs: enroll, hash and check, families (`A1.1` under `A1`), symlink-safe reads |
| `board_git.py` | ~370 | Board side of git: held bytes, merge into the board's main copy, push policy, gated pushes |
| `board_help.py` | ~130 | `board help --agent` / `--owner`, "did you mean" for mistyped commands |
| `board_switch.py` | | Several projects: pause, resume, switch notice |
| `board_web.py` | | Collects the dashboard's data; with compose it writes them to a volume (`serve --view`) |
| `board_view.py`, `dashboard/` | | The web page on port 4747: reads that volume, imports nothing of the board |
| `board_audit.py` | ~550 | The optional audit phase: the question after the last module, the findings (read as untrusted data), their examples, the owner's decisions |
| `board_audit_code.py` | ~70 | What the board and the auditors' tool must agree on: which files there are, and where a quoted line stands |
| `audit/` | | The auditors' container: their four tools (`auditor.py`: start, read, search, report) and their instructions (`agent/`) |
| `setup/pushd.py` | | The push container's program: fetch main, push one commit, halt |

**Load order** (set in `board_v3.register`, called from `board.py` through `board_extra`):

1. `board.py` defines the core functions.
2. `board_extra` is loaded on first use (`ext()`), loads `board_v3` and calls `board_v3.connect`, which hands
   `core` to every part (`board_who` to `board_rounds`).
3. `board_v3.register` hands `core` to `board_plan`, `board_project` and `board_git` and registers their commands.
4. Then it adds the hooks: `board_review.patch_flow` (reviews and their order), `board_flow.patch_after_claim`,
   `patch_pings` (news), `patch_events` (news text for new event kinds), `patch_state`. Wrappers such as
   `board_flow.wrap_claim`, `board_rounds.wrap_submit` and `board_checks.wrap_pass` sit around the core commands.

The parts call each other by module name (`board_checks.run_checks(...)`), so a call shows which file holds the
function. Only `board_who` is imported by name (`from board_who import trunc`), because it uses no other part.

**Adding a rule:**
- Put it in the file that owns the topic (needs and imports: `board_plan`; checks: `board_checks`; reviews:
  `board_review` and `board_rounds`; offers and claims: `board_flow`; planning: `board_project`).
- Refuse with `core.Refuse("what is wrong. What to do next")`. Every refusal says what to do next.
- Write the event with `core.add_event`, and give a new event kind its news text in `patch_events`.
- Test it first, in the suite for that file (section 4).

## 3. Data

| Where | What | Who can read it |
|---|---|---|
| `/var/lib/board/board.db` | SQLite (WAL), see the tables below | `boardsvc` |
| `/var/lib/board/backup/` | signed state copy; refills an emptied board (`restore()`) | `boardsvc` |
| `/var/lib/dmaos-state/` | hidden IDs, `identities.db`, the lock and its evidence, git settings, project registry | root, some files `boardsvc` or `gitsvc` |
| `/etc/dmaos/` | config and switch (`board.env`), the public half of the owner's key; read-only here | written only by the setup container |
| `/var/lib/dmaos-push/` | the token per project, GitHub's main, `push.log` | only in the push container (`gitsvc`) |
| `/var/lib/dmaos/` | the board's main copy, test copies (`runs/`), held bytes (`held/`) | `boardsvc`, `gitsvc` |
| `/workspace/<project>` | the shared project folder (`drwxrws---`, group `dmaos`) | agents and the owner; not `sandbox` |

Each of these is a named Docker volume. Recreating the containers loses nothing. A container made by hand has no
`STATE_DIR` in `board.env`: everything of the first three rows after the database is then under `/etc/dmaos/`.

**Tables:**

| Group | Tables |
|---|---|
| Tasks | `tasks` (status, owner, reviewer, needs, files, module, split_of, size), `locks`, `snapshots`, `diffs`, `submits` |
| Checks | `checks`, `check_runs` (every run, its exit code and excerpt), `failures`, `disputes` |
| Plans | `plans`, `plan_requests`, `modules`, `agent_modules` |
| People | `agents` (last seen, news cursor), `identities`, `issued`, `auth_failures` |
| Other | `events` (everything that happened; news is read from here), `settings`, `pushes`, `review_copies`, `usage`, `speed_history` |

**A task's states:** `proposed` -> `todo` (WAITING while a need isn't done, else READY) -> `claimed` -> `review`
-> `testing` -> `passed` -> `done` (merged).

- A need counts as met only when it's `done`.
- A failed review sends the task back to its author.

**Test copies:**
- **At submit and in `board try`:** main plus the task's own files (and its split parts).
- **In a review:** main plus the round's held bytes, and `board verify` reruns that same copy.

## 4. Tests

Every suite is a shell script. It uses a temporary board and never touches an installed one. Run it as root in a
throwaway container, on a copy of the repository:

```
docker build --target tools -t dmaos-tools .
docker run --rm --init --network none --entrypoint sh -v "${PWD}:/src:ro" dmaos-tools -c "cp -r /src /tmp/t && cd /tmp/t && sh tests/test_v3.sh"
```

`test_containers.sh` is the one that runs on the PC: it starts the real containers under throwaway names and volumes,
with a stand-in for GitHub, attacks them as root and removes them again.

| Suite | Covers |
|---|---|
| `test_v3.sh` | Identity flags, briefs, compact output, modules and offers, module reviews, batch work, dealing, dependencies (strict needs, imports, circles), disputes and stuck alerts. The biggest suite |
| `test_plan.sh` | Planning: plan file parser and validator, phase gate, approval, requests, additions and edits |
| `test_r7.sh` | Git: test copies, held bytes, merge, commit and push, gated pushes. Has parts: `sh test_r7.sh flow` |
| `test_r6.sh` | Enforced identity end to end through the root service |
| `test_features.sh` | Auto-next, diffs, takeover, commit guard, sub-agent names |
| `test_audit_fixes.sh`, `test_audit_setup.sh` | Regressions for the security audit's fixes |
| `test_mcp.sh` | The MCP server and `dmaos-connect` (needs an installed throwaway) |
| `test_owner_cmds.sh` | Help, the client's root commands, `setup.sh` checks (3 checks need an installed throwaway) |
| `test_projects.sh` | Several projects and switching |
| `test_compose.sh` | The one-command install files |
| `test_audit_examples.sh` | The auditors' examples: proven, refused, fixed, or still there |
| `test_audit_phase.sh` | The audit phase on the board's side: the question, the owner's decisions, untrusted results |
| `test_audit_container.sh` | The audit for real, on the PC: board, auditors' container (scripted), a finding, the fix, the proof |
| `test_containers.sh` | The three containers for real: setup, work up to the push, root's limits, a break-in, the unlock from the PC |
| `test_web.sh`, `test_usage.sh`, `test_guard.sh`, `test_hook.sh` | Dashboard diffs, the usage log, the commit guard, the pre-commit hook |

**The real-project benchmark** (`tests/bench_project/dungeon2/`) is a spec and 52 hidden acceptance tests. Agents
build the project on a separate test install, then the hidden tests score it. The results are in
`docs/JOURNEY.md` (numbers over time).

## 5. Install and update

| Command | What it does |
|---|---|
| `setup/setup.sh install --yes` | Users and groups, folders and permissions, the client and service, the walls check |
| `setup/setup.sh update --yes` | Copies new code in (the old copy goes to `/opt/dmaos.old`); then `board service restart --yes` |
| `setup/setup.sh start` / `restart` | Start the service. Also closes the project folder to other users |
| `board check-walls` | Checks every wall (agents can't read the board, the IDs or each other; `sandbox` can't read the project). `0 failed` is the goal |

With compose the image is built with `setup/setup.sh image`, and an update is a new image; `update` refuses there. The code
runs from `/opt/dmaos`. Agents can't read it, and in the compose containers nobody can change it.
In a container made by hand its source is the root-only folder `/opt/dmaos-src`.
