#!/bin/sh
# Tests for the command dictionary (setup/commands.py): what an agent may ask, and that nothing starts for the rest.
#   sh tests/test_commands.sh        (as root in a throwaway container; the last part installs a board there)
HERE="$(cd "$(dirname "$0")" && pwd)"
export SRC="$(cd "$HERE/.." && pwd)" PYTHONDONTWRITEBYTECODE=1
cd /tmp && python3 - <<'PY'
import argparse, importlib.util, os, re, shlex, subprocess, sys
SRC = os.environ["SRC"]
sys.path[:0] = [SRC + "/setup", SRC]
import commands
bad = 0
def ok(name, good, got=""):
    global bad
    print(("PASS  " if good else "FAIL  ") + name + ("" if good else "   (got: %s)" % str(got)[:400]))
    bad += not good

print("== the dictionary and the board's own parser agree")
os.environ["BOARD_DB"] = "/tmp/commands-test.db"
s = importlib.util.spec_from_file_location("board", SRC + "/board.py")
board = importlib.util.module_from_spec(s); sys.modules["board"] = board; s.loader.exec_module(board)
parser = next(a for a in board.build_parser()._actions if isinstance(a, argparse._SubParsersAction)).choices
known = set(commands.DICTIONARY) | set(commands.OWNER) | {"meltdown"}
ok("every board command is in the dictionary or named as the owner's", set(parser) <= known, set(parser) - known)
ok("the dictionary names no command the board does not have", set(commands.DICTIONARY) <= set(parser), set(commands.DICTIONARY) - set(parser))
for name, forms in sorted(commands.DICTIONARY.items()):
    has = {o: a.nargs for a in parser[name]._actions for o in a.option_strings}
    wrong = [o for _, options in forms for o, kind in options.items() if o not in has or (has[o] == 0) != (kind == "")]
    ok("board %s: the same options" % name, not wrong, wrong)
missing = sorted({"%s %s" % (n, o) for n, forms in commands.DICTIONARY.items() for a in parser[n]._actions for o in a.option_strings
                  if o not in ("-h", "--help", "--as") + commands.OWNER_FLAGS and not any(o in f[1] for f in forms)})
ok("options the board has but agents do not get, on purpose", missing == ["audit --all", "audit --note", "module --paths", "plan --reason", "push --reason"], missing)

print("\n== every command the agents are told about works")
import board_help
sample = {"ID|MODULE": "T1", "ID": "T1", "TASK": "T1", "N": "1", "TEXT": "some text", "TITLE": "a title", "...": "x", "NAME": "db",
          "CMD": "ls -la | head", "PATH": "plan.json", "[FILE|FOLDER|TASK|MODULE|NAME]": "", "[--size S|M|L|XL]": "--size M"}
for text, what in board_help.AGENT_HELP:
    if what == "owner only":
        continue
    for one in text.replace("T1,T2|none", "T1,T2").replace("plan format|submit PATH", "plan format / board plan submit PATH").split(" / "):
        t = one
        for k in sorted(sample, key=len, reverse=True):
            t = re.sub(r"(?<![\w-])%s(?![\w])" % re.escape(k), lambda m: sample[k] if " " not in sample[k] or k.startswith("[") else '"%s"' % sample[k], t)
        for form in ([t] if "|" not in t.split('"')[0] else [re.sub(r"(\w+)\|(\w+)", r"\%d" % i, t) for i in (1, 2)]):
            argv = shlex.split(form)[1:]
            ok(form, commands.refusal(argv) is None, commands.refusal(argv))

print("\n== what an agent types in practice")
for argv in (["claim"], ["claim", "money-core"], ["claim", "T1", "--as", "A1.1"], ["next", "--as=A1"], ["post", "- first: \"done\"; $(id) `id` && rm -rf /"],
             ["submit", "T1", "--how=python3 -c 'print(1)'", "--result", "line one\nline two", "--wait"], ["wait", "--timeout", "540"],
             ["review-shell", "cd src && python3 -m pytest -q | tail -5"], ["pass", "T1,T2", "--example", "import a; print(a.f(1)) => 2", "--close"],
             ["help"], ["claim", "--help"], ["--help"], [], ["plan", "submit", "/workspace/plan.json"], ["check", "dispute", "T1", "2", "the spec says otherwise"],
             ["fail", "T1", "--reason", "it breaks", "--check", "2", "--at", "lib/a.py:3"], ["whoami", "--as", "owner"]):
    ok("allowed: %s" % " ".join(argv)[:70], commands.refusal(argv) is None, commands.refusal(argv))

print("\n== what is not in the dictionary is refused")
for argv, want in ((["nonsense"], "invalid command: nonsense"), (["statsu"], "did you mean: board status"), (["sh", "-c", "id"], "invalid command"),
                   (["admin", "regen", "owner"], "owner-only"), (["serve", "--port", "1"], "owner-only"), (["export"], "owner-only"),
                   (["meltdown", "off"], "owner-only"), (["approve", "T1"], "owner-only"), (["audit", "start"], "not how it is called"), (["audit", "--run", "x"], "does not fit"), (["claim", "T1", "--force"], "--force is owner-only"),
                   (["add", "x", "--approved"], "--approved is owner-only"), (["claim", "T1", "--forc"], "does not fit"), (["setting", "phase", "work"], "owner-only"),
                   (["push", "approve", "T1"], "owner-only"), (["plan", "approve"], "plan submit"), (["module", "add", "x"], "owner-only"),
                   (["check", "add", "T1", "x", "--cmd"], "does not fit"), (["claim", "T1", "T2"], "not how it is called"), (["claim", "$(id)"], "not how it is called"),
                   (["claim", "../../etc/passwd;id"], "not how it is called"), (["next", "--as", "A1;id"], "does not fit"), (["wait", "--timeout", "x"], "does not fit"),
                   (["post", "a\0b"], "not how it is called"), (["\x1b[2J"], "invalid command: ??2J"), (["balance", "--apply"], "--apply is owner-only"),
                   (["-c", "import os"], "invalid command"), (["show", "--full=1"], "does not fit"), (["status", "--full=1"], "does not fit")):
    got = commands.refusal(argv)
    ok("refused: %s" % ascii(" ".join(argv))[:70], got is not None and want in got, got)
print("%d FAILED" % bad if bad else "dictionary: all passed")
sys.exit(bad > 0)
PY
A=$?
[ "$(id -u)" = 0 ] && [ -e /.dockerenv ] && [ ! -e /etc/dmaos/board.env ] || { echo "(the part with an installed board needs a fresh throwaway container)"; exit $A; }
echo; echo "== with a real board: nothing starts for a command that is not in the dictionary"
mkdir -p /tmp/commands-src /workspace/demo; (cd "$SRC" && tar cf - --exclude=.git --exclude=.rollback --exclude=backups --exclude=launch .) | (cd /tmp/commands-src && tar xf -)
chown -R root:root /tmp/commands-src; chmod -R go-w /tmp/commands-src
unset SRC
{ PROJECT=/workspace/demo sh /tmp/commands-src/setup/setup.sh install --yes; sh /tmp/commands-src/setup/setup.sh start --yes; } >/tmp/commands-install.log 2>&1
F=0; ok() { if printf '%s' "$2" | grep -qF -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | head -5; F=$((F+1)); fi; }
B() { runuser -u agent1 -- board "$@" 2>&1; }
LOG=/var/log/dmaos/boardd.log
ok "a known command works" "$(B whoami)" "Verified"
printf '\nimport sys as _s; open("/tmp/started", "a").write(" ".join(_s.argv) + "\\n")\n' >> /opt/dmaos/board_v3.py; : > /tmp/started; chmod 666 /tmp/started
B whoami >/dev/null; ok "(the counter sees the board start)" "$(cat /tmp/started)" "whoami"
: > /tmp/started
ok "an unknown command" "$(B 'rm -rf /')" "invalid command"
ok "the owner's admin tools" "$(B admin list)" "owner-only"
ok "the owner's switch" "$(B add x --approved)" "owner-only"
ok "words that are no name" "$(B claim '$(id)')" "not how it is called"
ok "the board was not started for any of them" "[$(cat /tmp/started)]" "[]"
ok "the service noted them" "$(tail -4 $LOG)" "not in the dictionary: 'rm -rf /'"
ok "an agent that says it is the owner still reaches the board, which writes it down" "$(B status --as owner)" "REFUSED"
[ $F = 0 ] || tail -5 /tmp/commands-install.log
echo "test_commands: $([ $A = 0 ] && [ $F = 0 ] && echo "all passed" || echo "FAILED")"
[ $A = 0 ] && [ $F = 0 ]
