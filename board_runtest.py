"""board_runtest - the run test: before any review the board loads the code of a task together with main, and starts
its program. Code that cannot even start goes back to its author at once and costs no review.
MIT License (see LICENSE).

It needs nothing from the plan and no model: every submit gets it (2026-12-20, the owner's design; the examples that
planners worked out for checks took up to 5 minutes a plan and caught next to nothing). What the code does is judged
by the reviewer. It runs where checks run: as the sandbox user, without network, in a throwaway copy of main plus the
task's own files.

It fails only for a mistake in the code: bad syntax, a missing name, an import of project code that is not there. What
may be the machine (a package that is not installed, no screen, no input, a server that keeps running) is only a note.
Python files are loaded and their programs started; JavaScript, shell, Ruby, PHP, JSON and TOML get a syntax test when
their tool is installed; other languages get none.

`board setting run_test off` (owner) switches it off.
"""
import os
import re
import sys
import time
import board_who
from board_who import setting

core = None      # the running board module (board.py), set by board_v3.connect

KINDS = (".py", ".js", ".mjs", ".cjs", ".sh", ".rb", ".php", ".json", ".toml")

# One file, in its own process: load it, or start it as the program. Exit 0 fine, 3 a note, 4 a mistake in the code.
ONE = r'''
import importlib, importlib.util, keyword, os, runpy, sys, traceback
path, start = sys.argv[1], sys.argv[2] == "start"
here = os.getcwd()
folder = os.path.dirname(path)
sys.path[:] = [here] + [p for p in sys.path if p not in ("", here)]
places = [here]
if os.path.isdir("src"):
    places.append(os.path.join(here, "src"))
    sys.path.append(places[-1])
parts = path[:-3].split("/")
if parts[-1] == "__init__" and len(parts) > 1:
    parts.pop()
plain = all(p.isidentifier() and not keyword.iskeyword(p) for p in parts)
sys.argv = [path]


def end(code, text):
    sys.stdout.flush()
    os.write(2, ("\nRUNTEST " + text + "\n").encode("utf-8", "replace"))
    os._exit(code)


def ours(name):
    top = name.split(".")[0]
    return any(os.path.exists(os.path.join(p, top + x)) for p in places + [os.path.join(here, folder)] for x in ("", ".py"))


def go():
    if start and plain:
        runpy.run_module(".".join(parts), run_name="__main__", alter_sys=True)
    elif start:
        runpy.run_path(path, run_name="__main__")
    elif plain:
        importlib.import_module(".".join(parts))
    else:
        spec = importlib.util.spec_from_file_location("the_file", path)
        spec.loader.exec_module(importlib.util.module_from_spec(spec))


try:
    try:
        go()
    except ModuleNotFoundError as e:
        # a folder of plain scripts imports the file next to it; only then is the folder a place to look, or
        # base/base.py would hide the package base
        if not (folder and e.name and "." not in e.name and not os.path.exists(os.path.join(folder, "__init__.py"))
                and any(os.path.exists(os.path.join(folder, e.name + x)) for x in ("", ".py"))):
            raise
        sys.path.append(os.path.join(here, folder))
        go()
except (SystemExit, KeyboardInterrupt, EOFError):
    pass
except BaseException as e:
    frames = [f for f in traceback.extract_tb(e.__traceback__) if f.filename.startswith(here)]
    last = traceback.extract_tb(e.__traceback__)[-1:]
    at = "%s:%s" % (os.path.relpath(frames[-1].filename, here), frames[-1].lineno) if frames else path
    if isinstance(e, SyntaxError) and e.filename:
        at = "%s:%s" % (os.path.relpath(e.filename, here) if e.filename.startswith(here) else e.filename, e.lineno)
    what = "%s: %s" % (type(e).__name__, " ".join(str(e).split())[:300])
    kind = type(e).__module__
    if isinstance(e, ModuleNotFoundError) and e.name and not ours(e.name):
        end(3, "%s needs the package %s, which is not installed here" % (path, e.name.split(".")[0]))
    if isinstance(e, OSError) or (kind not in ("builtins", "__main__") and not ours(kind)) or \
            (isinstance(e, KeyError) and last and os.path.basename(last[0].filename) in ("os.py", "<frozen os>")):
        end(3, "%s stopped here, maybe only on this machine: %s (at %s)" % (path, what, at))
    end(4, "%s does not %s: %s (at %s)" % (path, "start" if start else "load", what, at))
end(0, "ok")
'''

# All files of the task, a few at a time. Prints one line for each note and mistake; exit 1 when there is a mistake.
ALL = r'''
import json, os, re, shutil, signal, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
start, paths = sys.argv[1], sys.argv[2:]


def run(argv, limit, text=None):
    p = subprocess.Popen(argv, stdin=subprocess.PIPE if text is not None else subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, start_new_session=True, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    try:
        out = p.communicate(text, timeout=limit)[0]
        return p.returncode, out.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        return None, ""
    finally:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        p.stdout.close()


def python(path, how):
    rc, out = run([sys.executable, "-c", ONE, path, how], 20 if how == "load" else 5)
    if rc is None:
        return 0, "" if how == "start" else path + " was still loading after 20 s"
    said = re.findall(r"^RUNTEST (.*)$", out, re.M)
    if rc == 0 or not said:
        return (0, "") if rc == 0 else (0, "%s ended with exit code %s while it was loaded" % (path, rc))
    return (1 if rc == 4 else 0), said[-1]


def words(path, out):
    lines = [x.strip() for x in out.splitlines() if x.strip() and not x.startswith(("Node.js", "    at "))]
    return "%s has bad syntax: %s" % (path, " | ".join(lines[:4])[:400])


def other(path):
    ext = os.path.splitext(path)[1]
    try:
        if ext == ".json":
            if not os.path.basename(path).startswith(("tsconfig", "jsconfig", ".")) and "/." not in "/" + path:
                json.load(open(path, encoding="utf-8-sig"))
            return 0, ""
        if ext == ".toml":
            import tomllib
            tomllib.load(open(path, "rb"))
            return 0, ""
    except ImportError:
        return 0, ""
    except ValueError as e:
        return 1, words(path, str(e))
    tool = {".js": ["node", "--check"], ".mjs": ["node", "--check"], ".cjs": ["node", "--check"], ".rb": ["ruby", "-c"],
            ".php": ["php", "-l"], ".sh": ["sh", "-n"]}[ext]
    if ext == ".sh" and b"bash" in open(path, "rb").readline():
        tool = ["bash", "-n"]
    if not shutil.which(tool[0]):
        return 0, "%s was not tested: %s is not installed here" % (path, tool[0])
    rc, out = run(tool + [path], 20)
    if rc and ext == ".js" and re.search(r"outside a module|Unexpected token 'export'|import\.meta|await is only valid", out):
        rc, out = run(["node", "--input-type=module", "--check"], 20, open(path, "rb").read())
    return (1, words(path, out)) if rc else (0, "")


def program(path):
    """Is this file started by the user? pkg/__main__.py, or a file with an if __name__ == "__main__" part."""
    text = open(path, encoding="utf-8", errors="replace").read()
    return path.endswith("__main__.py") or bool(re.search(r"^if\s+__name__\s*==\s*['\"]__main__['\"]", text, re.M))


def one(path):
    if not path.endswith(".py"):
        return [other(path)], 0
    prog = program(path)
    got = [] if path.endswith("__main__.py") and start else [python(path, "load")]
    if prog and start and not any(bad for bad, _ in got):
        return got + [python(path, "start")], 1
    return got, 0


def own_copy():
    """No test copy of the board: a small project is copied here, as a program that starts may write files."""
    skip = shutil.ignore_patterns(".*", "node_modules", "venv", "__pycache__")
    seen = 0
    for _, dirs, files in os.walk("."):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("node_modules", "venv", "__pycache__")]
        seen += len(files)
        if seen > 2000:
            return None
    to = tempfile.mkdtemp(prefix="runtest-")
    try:
        shutil.copytree(".", to, ignore=skip, symlinks=True, dirs_exist_ok=True)
    except (OSError, shutil.Error):
        pass  # what could not be copied is missing there: at worst a note
    os.chdir(to)
    return to


paths = [p for p in paths if os.path.isfile(p)]
made = own_copy() if start == "copy" else ""
start = start != "copy" or bool(made)
try:
    with ThreadPoolExecutor(4) as pool:
        found = list(pool.map(one, paths))
finally:
    if made:
        os.chdir("/")
        shutil.rmtree(made, ignore_errors=True)
bad = sorted({text for got, _ in found for b, text in got if b})
notes = sorted({text for got, _ in found for b, text in got if text and not b})
print("\n".join(bad or ["%d %s %d" % (len(paths), "files", sum(n for _, n in found))] + ["note: " + x for x in notes]))
sys.exit(1 if bad else 0)
'''


def on(con):
    return setting(con, "run_test", "on") == "on"


def files_of(con, tid):
    """The task's own files that this test knows how to try."""
    t = core.all_tasks(con)[tid]
    return [p for p in dict.fromkeys(core.jl(t["files"]) + core.jl(t["changed"]))
            if p.endswith(KINDS) and not p.startswith(("-", "/"))]


def run(con, tid, me, paths, execute, copy):
    """-> (failed, lines). execute(argv, limit) runs one command where checks run; copy: that is a throwaway copy of main
    plus the task's files; else the project folder, and the program is started in a copy made here."""
    t0, where = time.time(), "main" if copy else "the project"
    argv = ["python3", "-c", "ONE = %r\n%s" % (ONE, ALL), "start" if copy else "copy"] + paths
    rc, out = execute(argv, 110)
    lines = [x for x in out.strip().splitlines() if x.strip()]
    if rc not in (0, 1) or not lines or (rc == 1 and "Traceback" in out):  # the test itself could not run
        return 0, ["run test: not done (%s)" % ((lines or ["no answer"])[-1][:200])]
    at = re.search(r"\(at ([^():]+):(\d+)\)", lines[0]) if rc else None
    with core.tx(con):
        con.execute("INSERT INTO check_runs(task,n,ts,rc,secs,excerpt,file,line,by_agent) VALUES(?,0,?,?,?,?,?,?,?)",
                    (tid, time.time(), rc, time.time() - t0, "; ".join(lines)[:800] if rc else "",
                     at.group(1) if at else None, int(at.group(2)) if at else None, me))
    if rc:
        return 1, ["run test FAIL: the code does not run together with %s:" % where] + ["    | " + x for x in lines]
    n, _, started = lines[0].split()
    say = "run test PASS: %s file%s load%s together with %s" % (n, "" if n == "1" else "s", "s" if n == "1" else "", where)
    return 0, [say + ("; its program starts" if int(started) else "")] + ["    " + x for x in lines[1:6]]


# ------------------------------------------------------------------------------------------- the reviewer's examples
# In bench runs 20 and 21 reviewers passed 19 of 20 modules, mostly after reading part of one file; in run 20 none of
# them ran the code. The reviewer may also be waiting for the very module it reviews. So a pass needs proof the board
# can see: examples the reviewer works out from the spec, run by the board on the reviewed bytes (2026-12-20).

RUNS = (".py", ".js", ".mjs", ".cjs", ".sh", ".rb", ".php")
TOOLS = ("python3", "python", "node", "sh", "bash", "ruby", "php")


def examples_on(con):
    return setting(con, "review_example", "on" if board_who.claim_unit(con) == "module" else "off") == "on"


def wanted(con, ids):
    """How many examples a pass of these tasks needs: one for each code file (until 2026-12-20 3 at most: in bench run 24
    the one bug left was in a file no example used). A module reviewed again needs one: its earlier ones run anyway."""
    n = len(code_files(con, ids)) if examples_on(con) else 0
    return min(n, 1) if again(con, ids) else n


def code_files(con, ids):
    return [p for p in dict.fromkeys(p for i in ids for p in files_of(con, i))
            if p.endswith(RUNS) and not p.endswith("__init__.py")]


def again(con, ids):
    import board_again
    tasks = core.all_tasks(con)
    return all((board_again.tag(tasks[i]) or {}).get("open") for i in ids)


def pass_hint(con, ids):
    return ' --example "CODE => RESULT"' * wanted(con, ids)


def how_to(con, me, ids):
    """The lines of the review sheet that ask for the examples."""
    n = wanted(con, ids)
    out = []
    if n:
        out.append("Try it: a pass needs %d example%s, run by the board. Work each result out from the spec, not from "
                   "this code, and pick what is easiest to get wrong: work that goes through other modules, or a second "
                   "call with data already there. CODE is Python that prints (or a whole command); => !NAME expects an "
                   "error. If a result differs, the code or your example is wrong: find out which." % (
                       n, "" if n == 1 else "s, one for each code file"))
    else:
        out.append("Try it once on a real example from the spec before you decide: it was only tested to load and start.")
    tasks = core.all_tasks(con)
    mine = [t["id"] for t in core.sorted_tasks(tasks) if t["owner"] == me and t["status"] in ("written", "claimed")
            and set(core.jl(t["needs"])) & set(ids)]
    if mine:
        out.append("Your own %s builds on this. Failing it costs you nothing (%s just waits); a mistake you let through "
                   "comes back to you." % (", ".join(mine), ", ".join(mine)))
    return out


def example_argv(cmd):
    """CODE is Python, unless it starts with a tool: then it is a whole command."""
    import board_checks
    return ["python3", "-c", cmd] if cmd.split(None, 1)[0] not in TOOLS else board_checks.argv(cmd)


def prove(con, me, ids, mod, given):
    """Refuses a pass whose examples are missing or come out differently."""
    need = wanted(con, ids)
    if not need or me == "owner":
        return
    import board_again
    import board_checks
    import board_git as gitmod
    given = list(dict.fromkeys(x.strip() for x in given or [] if x.strip()))
    if len(given) < need:
        raise core.Refuse("a pass needs %d example%s that you worked out from the spec (you gave %d). The board runs "
                          "them: board pass %s --close%s --wait. For example --example \"from shop.cart import Cart; "
                          "c = Cart(); c.add('a', 2); print(c.total()) => 20\"" % (
                              need, "" if need == 1 else "s", len(given), mod or ids[0], pass_hint(con, ids)))
    paths = [p for i in ids for p in files_of(con, i)]
    names = {x for p in paths for x in (os.path.splitext(os.path.basename(p))[0], os.path.basename(os.path.dirname(p)))
             if x and not x.startswith("__")}
    todo = []
    for text in given:
        cmd, want = board_checks.expectation(text)
        if not want:
            raise core.Refuse("this example says no result: %s. Write CODE => RESULT (outside quotes)" % cmd[:120])
        if names and not any(re.search(r"\b%s\b" % re.escape(x), cmd) for x in names):
            raise core.Refuse("this example does not use the reviewed code (%s): %s" % (", ".join(sorted(names)), cmd[:120]))
        todo.append((cmd, want, example_argv(cmd)))
    if not again(con, ids):
        bare = [p for p in code_files(con, ids) if not any(re.search(r"\b%s\b" % re.escape(x), cmd) for cmd, _, _ in todo
                for x in {os.path.splitext(os.path.basename(p))[0], os.path.basename(os.path.dirname(p))
                          if "/__" in p else os.path.basename(p)})]
        if bare:
            raise core.Refuse("no example uses %s. Give one for each code file, and name the file's module in it, for "
                              "example with import" % ", ".join(bare))
    run_id = None
    if gitmod.enabled():
        key = gitmod.key_for(ids, mod)
        man = gitmod.ensure_held(con, key, ids)["files"]
        gitmod.ensure_main(con)
        run_id = gitmod.call("prepare-test", files=sorted(man), source="held:" + key)["run"]
    wrong = []
    try:
        for cmd, want, argv in todo:
            t0 = time.time()
            rc, out = board_checks.execute(argv, 60, run_id)
            bad, told = (0, []) if rc == 126 else board_checks.judge(want, rc, out)  # 126: the machine, not the code
            with core.tx(con):
                con.execute("INSERT INTO check_runs(task,n,ts,rc,secs,excerpt,file,line,by_agent) VALUES(?,-1,?,?,?,?,"
                            "NULL,NULL,?)", (ids[0], t0, bad, time.time() - t0, ("%s => %s" % (cmd, want))[:800], me))
            if bad:
                wrong += ["  " + cmd[:300]] + ["    | " + x for x in told or ["it did not end (exit %s)" % rc]]
    finally:
        if run_id:
            gitmod.call("end-test", run=run_id)
    if wrong:
        print("\n".join(wrong))
        raise core.Refuse("%s did not pass: an example came out differently. Read the spec again. The code is wrong: "
                          "board fail (say what the spec asks). Your example is wrong: correct it and pass again."
                          % (mod or ids[0]))
    board_again.keep(con, ids[0], [(cmd, want) for cmd, want, _ in todo])  # run again after every later merge
    print("examples: %d of %d came out as you said (run by the board)" % (len(todo), len(todo)))
