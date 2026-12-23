"""board_help - `board help --owner` and `board help --agent`, and the owner commands' names.  MIT License.

One table per audience, so the owner never has to remember a command. The owner commands themselves (agent, service,
update, check-walls) are run by the board client (/usr/local/bin/board) as root in the Docker Desktop Exec tab; the
board only knows their names, so it can list them and refuse them anywhere else.
"""
import os

core = None  # the running board module (board.py)

# With compose these run in the setup container: the board's own one can write neither the token nor the switch nor code.
SETUP = {"board git setup --owner": "token", "board project add NAME --owner": "project NAME",
         "board meltdown on|off --owner": "meltdown on|off", "board meltdown clear --owner": "unlock"}
ON_PC = "docker compose run --rm setup "


def on_pc(command):
    """The command as this install knows it: a container made by hand has no setup container."""
    if command in SETUP and os.environ.get("BOARD_SETUP_PC") == "1":
        return ON_PC + SETUP[command]
    return command

OWNER_CMDS = ("agent", "service", "update", "check-walls", "git", "project")
REFUSAL = "owner command: run it as root in the Docker Desktop Exec tab"
HINT = "use board help --owner / board help --agent to view board commands"  # after any wrong command


def wrong_command(prog, message):
    """What a wrong command prints: one plain line (no argparse list of choices) and the hint."""
    import re
    m = re.match(r"argument (\S+): invalid choice: '?([^'\s,]*)", message)
    if m:
        line = "%s: invalid %s: %s" % (prog, "command" if m.group(1) == "cmd" else "choice", m.group(2))
        import difflib
        choices = re.findall(r"'([^']+)'", message.split("choose from", 1)[1]) if "choose from" in message else []
        near = difflib.get_close_matches(m.group(2), choices, n=1, cutoff=0.6)
        if near:
            line += "\ndid you mean: %s %s?" % (prog, near[0])
    else:
        line = "%s: error: %s" % (prog, message)
    return line + "\n" + HINT + "\n"


def owner_flag(argv):
    """--owner, the owner's one flag: on owner commands and admin it means --yes (do it), on everything else
    --as owner (root plus the owner credential are still checked). help --owner is help's own flag."""
    if "--owner" not in argv or argv[:1] == ["help"]:
        return list(argv)
    to = ["--yes"] if argv[:1] and (argv[0] in OWNER_CMDS or argv[0] == "admin") else ["--as", "owner"]
    out = []
    for x in argv:
        out.extend(to if x == "--owner" else [x])
    return out

OWNER_HEAD = ("OWNER COMMANDS (root, Docker Desktop Exec tab; without --owner a changing command only shows what it "
              "would do)")
OWNER_HELP = [
    ("board agent add help", "how to add agents: Claude Code in a terminal, one terminal = one agent"),
    ("board agent add agentN --owner", "create the agent's Linux user, issue its hidden ID, label it AN"),
    ("board agent list", "every agent: label, Linux user, when its ID was made"),
    ("board agent new-id A1|owner --owner", "replace an ID (needs the owner credential); the old one stops working at once"),
    ("board agent failures", "failed ID checks"),
    ("board service status", "is the board service running"),
    ("board service start|stop|restart --owner", "control the board service"),
    ("board update --owner", "show the code diff; with --owner install it and restart the service"),
    ("board check-walls", "check that agents cannot read the board, the IDs or each other"),
    ("board meltdown on|off --owner", "the tripwire: a break-in locks the whole board (on by default)"),
    ("board meltdown status", "is the board locked, by whom, and how to unlock it"),
    ("board meltdown clear --owner", "unlock the board after a meltdown"),
    ("board git setup --owner", "the repository, your git name and email, the push token (asked once, hidden)"),
    ("board git status", "the git settings (never the token) and the last commit the board made"),
    ("board push list|approve|reject|retry KEY --owner", "pushes waiting for you (reject needs --reason)"),
    ("board project list", "every project by name: active or paused, folder, repository, progress"),
    ("board project add NAME --owner", "a new project: its repository and token (asked once), its own folder and board"),
    ("board project switch NAME --owner", "pause the active project (its clock stops) and continue NAME where it was"),
    ("board plan show|approve|reject|release --owner", "the plan waiting for you (reject needs --reason)"),
    ("board plan request \"TEXT\" --owner", "ask for a feature mid-project: an agent plans it as an addition for you"),
    ("board plan requests", "your requests: open (who has it) or done (which plan)"),
    ("board plan spec \"TEXT\" --owner", "the project spec the planner plans from (or --file PATH); agents read it with board plan spec"),
    ("board audit --owner", "the optional audit phase: what the auditors found, and which files nobody reviewed"),
    ("board audit start|skip --owner", "yes or no to the audit after the last module (--note \"look at the payments first\")"),
    ("board audit show|accept|dismiss F1 F2 --owner", "read findings, have them fixed, or drop them; also a whole grade: accept high"),
    ("board approve ID --owner", "approve a task an agent proposed"),
    ("board remove ID --owner", "remove a task nobody started"),
    ("board check approve|remove TASK N --owner", "approve or drop a drafted check"),
    ("board check keep TASK N --owner", "keep a check an agent disputed (it was right)"),
    ("board setting KEY VALUE --owner", "phase, cross_module, auto_balance, agents, claim_unit, early_start, run_test, "
     "review_example, fresh_review, review_again"),
    ("board module add|assign NAME --owner", "modules by hand (plans create them for you)"),
    ("board balance --agents A1,A2 --apply --owner", "share the open work out evenly"),
    ("board status --owner", "the board, ending with every decision waiting for you"),
    ("board help --owner|--agent", "these lists"),
]

AGENT_HEAD = "AGENT COMMANDS (you never type an ID; --as is only for sub-agent labels like A1.1)"
AGENT_HELP = [
    ("board wait", "wait for work; it hands it over with the brief"),
    ("board status", "the board and your next step"),
    ("board next", "what you can do now"),
    ("board claim ID|MODULE", "take a task or a whole module"),
    ("board map [FILE|FOLDER|TASK|MODULE|NAME]", "the code: what a file has, its inputs, who makes it and who uses it"),
    ("board try", "run your task's approved checks"),
    ("board check dispute TASK N \"why\"", "a check contradicts the spec: tell the owner instead of bending your code"),
    ("board submit ID|MODULE --how ... --result ...", "finish work: another agent tests it (or it waits for its needs)"),
    ("board done ID", "finish a task that needs no test"),
    ("board release ID", "give a task back"),
    ("board test ID|MODULE", "review someone else's finished work"),
    ("board verify ID", "run the checks of the work you are testing"),
    ("board review-shell CMD", "during a review: run a command in your copy of the code under review"),
    ("board review-status", "whether you are reviewing now"),
    ("board pass ID|MODULE", "it works"),
    ("board fail ID|MODULE --reason ...", "it does not: back to its author"),
    ("board bug TASK \"what is wrong\"", "a bug in finished work: the board makes a task that fixes it; what "
     "builds on it is reviewed again"),
    ("board split ID --piece ...", "split a task that is too big"),
    ("board add TITLE --files ... [--size S|M|L|XL]", "propose a task (the owner approves it); the size is how much code it needs"),
    ("board approve ID", "owner only"),
    ("board remove ID", "owner only"),
    ("board needs ID T1,T2|none", "change what a task waits for"),
    ("board edit ID --brief ...", "change a task's brief before anyone starts it"),
    ("board heartbeat", "say you are alive during a long build"),
    ("board takeover-note ID", "add the note for work another agent left"),
    ("board lock NAME / board unlock NAME", "lock a shared resource"),
    ("board post TEXT / board inbox", "messages between agents"),
    ("board plan format|submit PATH", "the planning phase: the format, then your plan"),
    ("board help --agent", "this list"),
]


def cmd_help(con, a, me):
    owner, agent = bool(getattr(a, "for_owner", False)), bool(getattr(a, "for_agent", False))
    if owner == agent:
        print("board help --owner   commands for the owner")
        print("board help --agent   commands for agents")
        return
    head, rows = (OWNER_HEAD, OWNER_HELP) if owner else (AGENT_HEAD, AGENT_HELP)
    rows = [(on_pc(c), what) for c, what in rows if not (c == "board update --owner" and on_pc("board git setup --owner").startswith(ON_PC))]
    if owner and any(c.startswith(ON_PC) for c, _ in rows):
        rows += [(ON_PC + "owner-id", "a new owner credential (the old one stops working at once)")]
        head += "\nThe lines with docker compose: on your PC, in the DMAOS folder. Update: git pull; docker compose up -d --build"
    print(head)
    width = max(len(c) for c, _ in rows)
    for c, what in rows:
        print("  %-*s  %s" % (width, c, what))


def owner_stub(con, a, me):
    raise core.Refuse(REFUSAL)


def register(sub, cmd):
    sp = cmd("help", cmd_help, "board help --owner | --agent: every command and what it does")
    sp.add_argument("--owner", dest="for_owner", action="store_true")
    sp.add_argument("--agent", dest="for_agent", action="store_true")  # not "agent": --as uses that
    for name in OWNER_CMDS:
        sp = cmd(name, owner_stub, "owner command (root, Exec tab): see board help --owner")
        sp.add_argument("rest", nargs="*")
        sp.add_argument("--yes", action="store_true")
