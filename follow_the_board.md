# Follow the board: using DMAOS step by step

This is a hands-on guide. You don't need to have read anything else. Do the steps in order, and type the commands
in the form shown. (How the board works inside is in [BOARD_SYSTEM.md](BOARD_SYSTEM.md); you don't need it to use
it.)

---

## The idea in one minute

Think of a building site:

- **You are the boss** (the board calls you the **owner**). You say what to build and you make the big decisions.
- **The agents are the workers.** Each agent is one Claude Code window on your PC. They are called A1, A2, A3 ...
- **The board is the big wall chart in the site office.** It lists every job, says who is doing which one, and
  makes sure nobody does the same job twice or starts a job before the jobs it depends on are finished.
- **Every piece of work is checked by a different worker** before it counts as finished. Nobody checks their own
  work.

You don't tell each worker what to do. You tell the board what you want, approve the plan, and watch. The workers
ask the board for jobs by themselves.

## Words you will see

| Word | What it means |
|---|---|
| **owner** | You. Only you can approve plans, add work, or change settings. |
| **agent** | One AI worker (one Claude Code window). Named A1, A2, A3 ... |
| **spec** | Your description of what to build. The planner reads it. |
| **planner** | The first agent. It turns your spec into a plan. |
| **plan** | The list of jobs, grouped into modules, with what each job needs first. You approve it. |
| **task** | One job, for example "write the map generator". Named like TA1, TB2 (module letter + number). |
| **module** | A group of tasks that belong together, for example "World" or "Game". An agent takes it, writes it and has it reviewed as one piece. |
| **check** | A command that tests the code, for example `python3 -m unittest ...`. The board runs it, not the agents. |
| **review** | Another agent reads the finished module and runs its checks, then passes or fails it. |
| **main copy** | The board's own clean copy of the project: only work that passed review goes in. |
| **push** | Sending the passed work to your GitHub repository. The board does it. |
| **owner credential** | Your secret password for owner-only actions. You get it once, at setup. |

---

## Part 1: what you need first

1. **Docker Desktop**, installed and running (the whale icon in the taskbar). Download it from docker.com.
2. **Claude Code**, installed and signed in with **your own** Claude plan or API key (claude.com/claude-code).
   DMAOS never sees your sign-in.
3. **Git**, to download DMAOS. (No Git? Download the ZIP from GitHub instead.)
4. **A GitHub repository** for the project you want built, and a **token** for it. The README's "Requirements"
   section says which buttons to click (Contents: Read and write, only that one repository).

## Part 2: install DMAOS (once)

Open **PowerShell** and type these, one at a time:

```powershell
cd $env:USERPROFILE
git clone https://github.com/Rishav1-dev/DMAOS.git
cd DMAOS
docker compose up -d --build
```

What happened: Docker built three sealed boxes (**containers**): `dmaos` with the board and the agents, `dmaos-push`
with your GitHub token, and `dmaos-dashboard` with the web page. The first time takes a few minutes.

Now set it up:

```powershell
docker compose run --rm setup
```

It asks four questions:

1. **Repository URL:** the address of your GitHub repository, like `https://github.com/you/my-game.git`.
2. **Your git name:** the board's commits use it.
3. **Your git email.**
4. **Push token:** paste the GitHub token. **Nothing appears while you paste. That's normal.** Press Enter.

The last thing on the screen is your **owner credential**, in a box. It is shown **once**.

> **Save the owner credential in your password manager right now.** It's your boss password: the only thing that can
> run owner commands and unlock the board after a break-in. Lose it while the board is locked, and nobody can open that
> board again. Never paste it into an agent's chat.

Open the dashboard in your browser: **http://localhost:4747**. It shows the board live. You can leave it open.

## Part 3: a shortcut so you can type `board`

Every board command runs inside the container. The long way is:

```powershell
docker exec -it dmaos board status --owner
```

To type `board status --owner` instead, run this once:

```powershell
notepad $PROFILE
```

Add this line, save, and open a new PowerShell window:

```powershell
function board { docker exec -it dmaos board @args }
```

From here on, this guide writes `board ...`. (Without the shortcut, put `docker exec -it dmaos` in front.)

**Two rules that make every command make sense:**

- A command with **`--owner`** at the end is you, the boss. The board asks for your owner credential (hidden
  input) and then does it.
- An owner command that changes something does nothing **without `--owner`**: it only shows what it would do. That
  makes it safe to try.

## Part 4: tell the board what to build (the spec)

Write what you want built in plain words: what it is, what it must do, anything that must be exact (names of
functions, file names, rules). More detail = a better plan.

Give it to the board:

```powershell
board plan spec "A to-do list app in Python. Tasks have a title, a due date and done/not done. Save to a JSON file. Command line: add, list, done, delete. Tests with unittest." --owner
```

The board answers `SPEC saved (N characters)`. Anyone can read it back with `board plan spec`.

> No spec? That works too: the first agent will **interview you** in its chat window about what to build.

**Your repository already has code?** The board sees it too: agents get a map of the existing files and how they
connect.

### Agents take whole modules

On a new board an agent takes a whole module of the plan at a time, not one small task. With that come:

- **Early start:** an agent may write a module before the modules it needs are finished. It's reviewed once they are.
- **Stricter reviews:** the reviewer must give an example for every code file, and the board runs it. Nobody reviews a
  module that their own unfinished work builds on.
- **Review again:** when a finished module turns out to be bad, everything built on it is checked again.

Prefer one small task at a time? Set this before the agents start:

```powershell
board setting claim_unit task --owner
```

A board that already had tasks when you updated DMAOS keeps working with single tasks. Switch it with
`board setting claim_unit module --owner`, best when no work is in progress.

## Part 5: start the agents

Each agent is one PowerShell window running Claude Code **in the `agent` folder**:

```powershell
cd $env:USERPROFILE\DMAOS\agent
claude
```

- The first time, Claude Code asks you to **trust the folder** and to **enable the `dmaos` server**: say yes to
  both.
- Type `/mcp` to check: `dmaos` should say **connected**.
- Then type: **`Start working on the board.`** That's all. The board tells it the rest.

Want 3 agents? Open 3 windows and do the same in each. (Up to 9. They all use your one Claude account, so they
share its usage limit.)

Codex, Gemini CLI and Hermes Agent have settings in the same folder, but they haven't been tested with the real
tools yet: see [agent/README.md](agent/README.md).

**What happens now:** the board is empty, so it's in the **planning** phase. The first agent becomes the
**planner**. It reads your spec, writes a plan and sends it to you. The other agents wait until you approve it.

## Part 6: read and approve the plan

When the plan is ready, the dashboard shows it and `board status --owner` says a plan waits for you. Read it:

```powershell
board plan show --owner
```

You see:

- **the modules** (groups of work) and which folders each one owns;
- **the tasks** in each module;
- **the check commands** the planner wants the board to run;
- two time estimates: the planner's guess and the board's own.

Then decide. **Each decision names the version you read** (the board shows it as `PLAN v1`, `v2` ...). That way,
if the planner sends a newer plan while you're reading, your "yes" can't land on the wrong one.

| You want to | Type |
|---|---|
| Approve, and trust the check commands | `board plan approve --version 1 --with-checks --owner` |
| Approve, but look at each check yourself later | `board plan approve --version 1 --owner` |
| Send it back with a reason | `board plan reject --version 1 --owner --reason "what to change"` |

**What makes a good plan** (send it back if not):

- **About one module per agent.** Each module is reviewed as one piece. One giant module for 3 agents means one
  giant review at the end and less work in parallel.
- **Small tasks.** One task is about one or two files.
- **Real "needs".** A task that uses another task's code must say it needs that task.
- **Checks a machine can run**, like `python3 -m unittest discover -s tests/world`.

After you approve, the board switches to the **work** phase and the agents start on their own.

## Part 7: watch the work

```powershell
board status --owner
```

This is the command you'll use most. It shows every task, the news, and **at the end, every decision waiting for
you**. The dashboard shows the same thing live.

What a task's state means:

| State | Meaning |
|---|---|
| **WAITING** | It needs another task to finish first: reviewed and merged, not written. |
| **READY** | It can start; an agent will take it. |
| **IN PROGRESS** | An agent is writing it. |
| **IN REVIEW** | Written and submitted; it waits for another agent to check it. |
| **TESTING** | Another agent is checking it right now. |
| **PASSED** | The check said yes. |
| **WRITTEN, WAITING** | Written early. It waits for the work it needs before its review. |
| **DONE** | Finished and merged into the main copy (and pushed, once git is set up). |

What happens to every task, without you:

1. An agent takes it, with the rest of its module, and writes the files.
2. The agent submits it. **The board runs the checks first.** If one fails, nothing is submitted and the agent
   fixes it. The board also starts the code once, so a program that can't even load never reaches a reviewer.
3. When its module is complete, a **different** agent reviews it: the board tests the module merged with the main
   copy, and the reviewer reads the code.
4. Pass: the board merges it into the main copy and commits and pushes it. Fail: it goes back to its author with
   the reason.

## Part 8: when the board needs you

`board status --owner` ends with what waits for you. The usual ones:

| The board says | You type |
|---|---|
| a plan waits for you | `board plan show --owner`, then approve or reject (Part 6) |
| an agent proposed a new task | `board approve TB4 --owner` (or `board remove TB4 --owner` to say no) |
| an agent drafted a check | `board check approve TB4 1 --owner` (task, then check number) |
| a push waits for you | `board push list --owner`, then `board push approve KEY --owner` |
| DISPUTED: TB3 check 2 (an agent says the check is wrong) | Read the reason and the spec. Check wrong: `board check remove TB3 2 --owner`, then `board check add TB3 "..." --cmd "..." --owner`. Check right: `board check keep TB3 2 --owner` |
| Review of A waits for a reviewer | Open one more agent window (Part 5). It gets that review by itself |
| STUCK: TB3 check 2 failed 4 times in a row | `board check list TB3 --owner` and compare the check with the spec. If the check is wrong, replace it as above; if not, the agent keeps working |

A wrong check is the worst thing that can wait for you: an agent either bends its code to fit it or stops.
Agents are told to dispute a check that contradicts the spec instead of bending their code, so fix DISPUTED
lines first.

Pushes wait for you when the work touches sensitive files (scripts, workflows): the board won't push those
without your yes.

## Part 9: ask for something new, halfway through

Had a new idea while they work? Don't stop anyone. File a request:

```powershell
board plan request "Add a high-score table saved to scores.json, shown when the game ends." --owner
```

The planner plans it as an **addition**: new tasks, plus changes to tasks nobody started yet. You approve that
addition like a plan (Part 6). Agents that are busy keep working the whole time.

See your requests and where they stand:

```powershell
board plan requests
```

## Part 10: git and pushing

If you set up git in Part 2, the board commits and pushes every module that passes, under your name. The agents
never touch git.

If git isn't set up, **every board command starts with this line:**

```
Git is not set up: docker compose run --rm setup token, on your PC in the DMAOS folder (until then the board merges reviewed work into its own main copy; nothing reaches GitHub)
```

The work is still reviewed and merged into the board's main copy. It doesn't reach GitHub. To fix that:

```powershell
docker compose run --rm setup token
```

This and the other setup commands run in the `DMAOS` folder, not with `board ...`: the token never enters the board's
container.

It asks for the repository, your name, your email and the token (hidden). Press Enter to keep an answer it already
has. Check it with `board git status`.

## If you want an audit (optional)

When the last module is done, the board asks: `ALL MODULES COMPLETED. PROCEED WITH OPTIONAL AUDIT PHASE?` You can say no: `board audit skip --owner`.

With a yes, AI auditors read the whole code, in a container of their own and without internet:

1. `board audit start --owner`
2. On your PC, in the DMAOS folder: `docker compose --profile audit up -d --build`
3. Open the folder `audit/agent` in a terminal, start `claude`, and say: `start 3 auditors`
4. `board audit --owner` shows what they found, the worst first, and which files nobody reviewed. "proven" means the board ran the auditor's example and got the wrong result. Files left over? Begin again with step 1: only those are given out.
5. For each finding: `board audit show F1 --owner`, then `board audit accept F1 --owner` (an agent plans the fix and you approve it) or `board audit dismiss F1 --owner`.

When the fix is in main, the board runs the example again and tells you whether it is really fixed. More: [docs/AUDIT_MODE.md](docs/AUDIT_MODE.md)

## If the board locks itself

The board has a tripwire: when it sees a break-in, for example an agent that became another user, everything stops and
nothing is pushed. The dashboard says what happened. Read it first. Then unlock it, in the `DMAOS` folder:

```powershell
docker compose run --rm setup unlock
```

It asks for your owner credential. Work that had passed its review but was not in main yet is then reviewed again,
because a break-in can forge a review. If the dashboard named a setting, a plan or a check, look at that one yourself:
the unlock does not change it back.

## Part 11: when something goes wrong

| What you see | What it means / what to do |
|---|---|
| `board: invalid command: checkwalls` and `did you mean: board check-walls?` | A typo. Type the suggested command. |
| `owner command: run it as root in the Docker Desktop Exec tab` | That command is for you. Run it from your PowerShell (with the shortcut) or Docker Desktop's Exec tab for the `dmaos` container. |
| `name the plan version you read: board plan approve --version 2 ...` | Add `--version` with the number from `board plan show --owner`. |
| `the plan waiting now is v3, not v2` | The planner sent a newer plan. Read it again, then use the new number. |
| An agent window closed or got stuck | Open a new window, `cd` into the `agent` folder, run `claude`. If that agent held work, the new window comes back as the same agent with its work. |
| An agent says `NOTHING LEFT FOR YOU right now ... board wait` | Normal: it waits until other work unblocks it. Leave it. |
| An agent says `NOTHING LEFT FOR YOU. Tell the owner ...` | Everything is done. The agent stops. |
| `/mcp` shows `dmaos` failed | Is Docker Desktop running? Does `docker ps` show `dmaos`? Did you start `claude` inside the `agent` folder? |
| A review failed | Nothing to do: the work goes back to its author with the reason, and they fix it. |
| `Push did not go through (T1): could not reach GitHub` | No internet, or GitHub is away. Later: `board push retry T1 --owner`. |
| `Push did not go through (T1): the board stopped while it was on its way` | The PC went off in the middle of a push. `board push retry T1 --owner` finishes it, whether GitHub already has it or not. |
| `Push did not go through (T1): main on GitHub changed README.md since the review started` | You or somebody else changed the same file on GitHub. `board push reject T1 --owner --reason "main changed"`: the agent then has both changes and sends it again. |
| `The token is wrong or has expired` | Make a new one, then `docker compose run --rm setup token`, then the retry. |
| `port is already allocated` at install | Something else uses port 4747. Start with `$env:DMAOS_PORT="4748"; docker compose up -d`. |

To check the safety walls at any time (agents can't read the board, the IDs or each other):

```powershell
board check-walls
```

It should end with `0 failed`.

## Part 12: stop, start, update

| You want to | Type (in the `DMAOS` folder) |
|---|---|
| Stop everything | `docker compose stop` |
| Start again | `docker compose start` |
| Get the newest DMAOS | `git pull`, then `docker compose up -d --build`. If the board then says `not set up yet`: `docker compose run --rm setup` once; your data moves over |

Your board, plans, IDs and project are kept in Docker **volumes**, so stopping and updating don't lose them.
**`docker compose down -v` deletes all of it.** Don't type that unless you mean it.

---

## Cheat sheet

| Command | What it does |
|---|---|
| `board status --owner` | Everything, ending with what waits for you. **Start here.** |
| `board plan spec "TEXT" --owner` | Say what to build. |
| `board plan show --owner` | Read the plan waiting for you. |
| `board plan approve --version N --with-checks --owner` | Approve plan vN and its checks. |
| `board plan reject --version N --owner --reason "..."` | Send plan vN back. |
| `board plan request "TEXT" --owner` | Ask for something new mid-way. |
| `board plan requests` | Your requests and where they stand. |
| `board approve ID --owner` / `board remove ID --owner` | Yes / no to a task an agent proposed. |
| `board check approve TASK N --owner` | Approve a drafted check. |
| `board check keep TASK N --owner` | Keep a check an agent disputed (it was right). |
| `board push list --owner` | Pushes waiting for your yes. |
| `board git status` | See the git setup. |
| `docker compose run --rm setup token` | Change the repository or the token (in the `DMAOS` folder). |
| `docker compose run --rm setup project NAME` | Add a project (in the `DMAOS` folder). |
| `board setting claim_unit task --owner` | Agents take single tasks instead of whole modules. |
| `board agent list` | Your agents and their labels. |
| `board check-walls` | Check the safety walls (`0 failed` is good). |
| `board meltdown off --owner` | Switch off the tripwire, which locks the whole board after a break-in (on by default). |
| `board meltdown status` | Is the board locked, and by whom? |
| `board meltdown clear --owner` | Unlock the board after a meltdown. |
| `board help --owner` | Every owner command, with one line each. |
| `board help --agent` | Every agent command (what the agents type). |

**The whole job, start to finish:** install (Part 2), spec (Part 4), start agents (Part 5), approve the plan
(Part 6), then `board status --owner` now and then until every task says DONE.
