"""commands - the dictionary of everything an agent may ask the board.  MIT License (see LICENSE).

Used by boardd.py, as root, before anything runs as the board's own user. The board never runs what an agent sends: it
looks the command up here. Not in the dictionary = refused, and no program starts. One line per form:

    ID a name or number   N a number   TEXT any text (stored or shown, never run by the board)   word? may be left out
    CMD a command line: it runs, but in the sandbox (no network, no board, no other agent's files), never as the board
    --x a switch   --x=N --x=TEXT an option with a value

tests/test_commands.sh fails when this list and the board's own parser disagree. The owner's commands are not here."""
import difflib
import re

FORMS = """
add TEXT --needs=TEXT --files=TEXT --note=TEXT --module=TEXT --brief=TEXT --ctx=TEXT --size=ID
audit --minutes=N
balance --agents=TEXT
brief ID?
bug ID TEXT
changes --since=N
check add ID TEXT --cmd=CMD
check list ID
check dispute ID N TEXT
claim ID?
diff ID TEXT?
done ID --result=TEXT --changed=TEXT --no-review
edit ID --brief=TEXT --ctx=TEXT --module=TEXT
estimate ID? --accuracy
fail ID --reason=TEXT --check=N --at=TEXT --excerpt=TEXT --tasks=TEXT --close --wait
guard-commit
handoff ID
heartbeat
help --agent --owner
inbox
lock TEXT --minutes=N
locks
map TEXT?
module list
needs ID TEXT
next
pass ID --note=TEXT --attest=TEXT --example=CMD --close --wait
plan format
plan submit TEXT --file=TEXT --with-checks
plan show TEXT? --full --version=N
plan spec
plan requests
post TEXT
prompt
push list
release ID
remove ID
review-shell CMD --timeout=N
review-status
setting ID
show ID
split ID --piece=TEXT --to=TEXT
status --recent=N --full
submit ID --result=TEXT --changed=TEXT --how=TEXT --wait
takeover-note ID
test ID?
try ID?
unlock TEXT
usage --by=ID --task=ID --since=N --all --json
verify ID --timeout=N
wait --timeout=N
whoami
"""
KINDS = {"ID": re.compile(r"\w[\w .,:/+-]{0,119}"), "N": re.compile(r"-?\d{1,9}(\.\d{1,6})?"),
         "TEXT": re.compile(r"[^\0]*", re.S), "CMD": re.compile(r"[^\0]*", re.S)}
LABEL = re.compile(r"[\w.]{1,20}")  # --as: the board itself decides whether the caller may use it
OWNER = ("approve", "admin", "agent", "check-walls", "export", "git", "meltdown", "module", "project", "push", "serve",
         "service", "setting", "sweep", "update", "watch")
OWNER_FLAGS = ("--force", "--approved", "--ignore-files", "--apply")
HINT = "use board help --owner / board help --agent to view board commands"


def _read(line):
    name, *rest = line.split()
    words = [x for x in rest if not x.startswith("--")]
    return name, words, dict(x.partition("=")[::2] for x in rest if x.startswith("--"))


DICTIONARY = {}
for _line in FORMS.strip().splitlines():
    _name, _words, _options = _read(_line)
    DICTIONARY.setdefault(_name, []).append((_words, _options))


def _split(argv, options):
    """-> (the plain words, the first option that does not fit or None)"""
    words, rest = [], list(argv)
    while rest:
        x = rest.pop(0)
        if x == "--":
            return words + rest, None
        name, eq, value = x.partition("=")
        if not x.startswith("-") or x == "-" or " " in name or KINDS["N"].fullmatch(x):
            words.append(x)
            continue
        kind = "LABEL" if name == "--as" else options.get(name)
        if kind is None or (eq and not kind):
            return words, name
        if kind:
            if not eq:
                if not rest:
                    return words, name
                value = rest.pop(0)
            if not (LABEL if kind == "LABEL" else KINDS[kind]).fullmatch(value):
                return words, name
    return words, None


def _fits(words, form):
    if len(words) > len(form) or len(words) < len([f for f in form if not f.endswith("?")]):
        return False
    return all((KINDS[f.rstrip("?")].fullmatch(w) if f.rstrip("?") in KINDS else w == f) for w, f in zip(words, form))


def usage(name):
    return "\n".join("  board %s" % " ".join([name] + ["[%s]" % w[:-1] if w.endswith("?") else w for w in words] +
                                             ["[%s%s]" % (k, " " + v if v else "") for k, v in options.items()])
                     for words, options in DICTIONARY[name])


def refusal(argv):
    """None when an agent may ask this, else the text of the refusal."""
    if not argv or argv in (["-h"], ["--help"]):
        return None  # prints the help
    name, rest = argv[0], argv[1:]
    if name not in DICTIONARY:
        if name in OWNER:
            return "REFUSED: board %s is owner-only: the owner runs it\n" % name
        near = difflib.get_close_matches(name, DICTIONARY, n=1, cutoff=0.6)
        return "board: invalid command: %s\n%s%s\n" % (
            re.sub(r"[^\w.-]", "?", name)[:40], "did you mean: board %s?\n" % near[0] if near else "", HINT)
    if rest in (["-h"], ["--help"]):
        return None
    wrong = None
    for words, options in DICTIONARY[name]:
        given, bad = _split(rest, options)
        if bad is None and _fits(given, words):
            return None
        wrong = wrong or bad
    if wrong in OWNER_FLAGS:
        return "REFUSED: %s is owner-only: the owner runs it with --as owner\n" % wrong
    if name in OWNER:
        return "REFUSED: this form of board %s is owner-only. Yours:\n%s\n" % (name, usage(name))
    return "board %s: error: %s\n%s\n" % (
        name, "%s does not fit" % re.sub(r"[^\w-]", "?", wrong)[:40] if wrong else "that is not how it is called", usage(name))
