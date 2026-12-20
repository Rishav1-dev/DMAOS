"""board_map - a map of the project's code and who makes it: `board map`, and the part of it in a task's brief.
MIT License (see LICENSE).

An agent that builds on finished work needs the names and inputs of that work, not its code. The map has them: each
file's classes, functions and what they take, which files it imports, and which task makes it. It is read from the
files each time, so it is never out of date and nothing is stored, installed or sent anywhere (Python's own parser: a
project of 300,000 lines takes about 4 s). Other languages are read by board_langs.py.
Code that was there before the board (no task made it) is in the map too, marked "existing code"; a brief shows only
the part of it that the task's files, checks, spec or text name.
The files are other agents' work, so they are data: read through extra.read_text (nothing outside the project), never
run, and long texts in default values are left out.
"""
import ast
import os
import posixpath
import re
import time
import warnings
import board_early
import board_langs
import board_review
from board_git import TEST_FILE

core = None      # the running board module (board.py), set by board_v3.connect
extra = None     # board_extra
identity = None  # board_identity

BRIEF_CAP = 12000  # characters of map in a brief
LINE_CAP = 240     # characters of one signature
MOST = 20000       # files of one task
SECONDS = 10       # a map of a very large project stops here and says so
BRIEF_SECONDS = 4  # ... and the map in a brief here: it then shows what it has found
LIST = 150         # files listed one by one; more are listed by folder
MADE = {"venv", "vendor", "third_party", "site-packages", "bower_components", "Pods", "dist", "build", "target",
        "coverage"}  # folders of packages and generated files
MARKS = re.compile(r"`([^`\n]{1,200})`")
PATHS = re.compile(r"[\w@.-]+(?:/[\w@.-]+)*\.\w+")
DEFINED = re.compile(r"(?m)^(?:async +)?(?:def|class) +([A-Za-z]\w*)")
IMPORTED = re.compile(r"\bfrom\s+([\w.]+)\s+import\s+([\w, ]+)|\bimport\s+([\w.]+)")
MORE_TESTS = re.compile(r"\.spec\.\w+$|(^|/)__tests__/|(Test|Tests|Spec)\.(java|kt|cs|swift|scala|php)$")


def existing(known):
    """The project's code files that no task made: no packages, generated, hidden or secret-looking files."""
    out = []
    own = {os.path.realpath(x) for x in (core.HERE, core.OUT_DIR)}  # the board itself is not the project
    for dp, dn, fn in os.walk(core.ROOT):
        dn[:] = sorted(d for d in dn if not d.startswith(".") and d not in MADE and d not in core.SKIP_DIRS and
                       os.path.realpath(os.path.join(dp, d)) not in own and
                       not os.path.exists(os.path.join(dp, d, "pyvenv.cfg")))
        for f in sorted(fn):
            rel = os.path.relpath(os.path.join(dp, f), core.ROOT).replace(os.sep, "/")
            if "." not in f[1:] or f.startswith(".") or ".min." in f or not board_langs.is_code(f) or rel in known or \
                    extra.sensitive(f):
                continue
            out.append(rel)
            if len(out) >= MOST:
                return out
    return out


class Files:
    """The project's code files: the task that makes each ("" for code no task made), and each one read and parsed
    once per command."""

    def __init__(self, tasks, seconds=SECONDS):
        self.seconds = seconds
        self.task, self.by_name, self.cache, self.t0, self.late = {}, {}, {}, time.time(), False
        self.other, self.words, self.definers, self.guessed, self.ends = {}, {}, None, set(), {}
        for t in core.sorted_tasks(tasks):
            for p in extra.tracked_files(core.jl(t["files"]) + core.jl(t["changed"]), MOST):
                self.task.setdefault(p, t["id"])
        for p in existing(self.task):
            self.task[p] = ""
        for p in self.task:
            self.by_name.setdefault(posixpath.basename(p), []).append(p)

    def get(self, path):
        """(text, tree): text None when the file is missing or may not be read, tree None when it does not parse."""
        if path not in self.cache:
            if time.time() - self.t0 > self.seconds:
                self.late = True
                return None, None
            text, tree = extra.read_text(os.path.join(core.ROOT, path))[0], None
            if text is not None and path.endswith(".py"):
                try:
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore")
                        tree = ast.parse(text)
                except (SyntaxError, ValueError, RecursionError, MemoryError):
                    pass
            self.cache[path] = (text, tree)
        return self.cache[path]

    def load(self, paths):
        """Read what these files offer, the ones in other languages all at once (one helper process for many)."""
        texts = {p: self.get(p)[0] for p in paths if p not in self.other and not p.endswith(".py")}
        texts = {p: t for p, t in texts.items() if t is not None}
        if texts:
            got, late = board_langs.read_all(texts, max(0.1, self.seconds - (time.time() - self.t0)))
            self.other.update(got)
            self.late = self.late or late
            for p in got:
                self.words[p] = set(board_langs.WORD.findall(board_langs.scrub(texts[p], p))) \
                    if board_langs.is_code(p) else set()

    def names(self, path):
        """The names a file in another language defines for others (classes and functions, not their members)."""
        return [name for _, name, _ in self.other.get(path) or [] if name and "." not in name and len(name) > 2]

    def likely(self, path):
        """Files whose name for something this file mentions, when only that file defines it: C#, Go and Java use
        files of their own package without naming them."""
        if self.definers is None:
            self.definers = {}
            for p in self.other:
                for name in self.names(p):
                    self.definers.setdefault((board_langs.family(p), name), set()).add(p)
        kind, out = board_langs.family(path), []
        for name in sorted(self.words.get(path, set()) - set(self.names(path))):
            by = self.definers.get((kind, name), ())
            if len(by) == 1:
                out += by
        return sorted(set(out))

    def find(self, parts, here=None):
        """The project file that import parts ["shop", "money"] mean, or None (the standard library, a package)."""
        for tail in ("/".join(parts) + ".py", "/".join(parts + ["__init__.py"])):
            if tail in self.task:
                return tail
            if here is not None and posixpath.join(here, tail) in self.task:  # a script's neighbour
                return posixpath.join(here, tail)
            if len(parts) > 1:  # shop.money under src/
                hits = [p for p in self.by_name.get(posixpath.basename(tail), ()) if p.endswith("/" + tail)]
                if len(hits) == 1:
                    return hits[0]
        return None

    def uses(self, path):
        """The project files this file imports, in order."""
        text, tree = self.get(path)
        out, here = [], posixpath.dirname(path)
        if tree is not None:
            for n in ast.walk(tree):
                if isinstance(n, ast.Import):
                    out += [self.find(a.name.split("."), here) for a in n.names]
                elif isinstance(n, ast.ImportFrom):
                    up = [x for x in here.split("/") if x]
                    base = (up[:len(up) - n.level + 1] if n.level else []) + (n.module.split(".") if n.module else [])
                    where = None if n.level else here
                    out += [self.find(base + [a.name], where) or (self.find(base, where) if base else None)
                            for a in n.names]
        elif text is not None and not path.endswith(".py") and board_langs.is_code(path):
            self.load(self.task)
            kind = board_langs.family(path)
            if kind not in self.ends:
                self.ends[kind] = board_langs.by_end([p for p in self.other if board_langs.family(p) == kind])
            out = board_langs.links(path, text, self.ends[kind], self.names)
            more = [] if kind in board_langs.IMPORTS_ALL else [p for p in self.likely(path) if p not in out]
            self.guessed |= {(path, p) for p in more}
            out += more
        return [p for p in dict.fromkeys(out) if p and p != path]

    def label(self, path, link=None):
        return "%s%s (%s)" % ("~" if link in self.guessed else "", path, self.task[path] or "existing code")


def _code(node):
    """A node as one short line; texts over 30 characters become '...' (they could be written to talk to an agent)."""
    for n in ast.walk(node):
        if isinstance(n, ast.Constant) and isinstance(n.value, (str, bytes)) and len(n.value) > 30:
            n.value = "..."
    return core.trunc(" ".join(ast.unparse(node).split()), LINE_CAP)


def _marks(f):
    """The last name of each decorator: @functools.cached_property -> cached_property."""
    out = set()
    for d in f.decorator_list:
        d = d.func if isinstance(d, ast.Call) else d
        out.add(d.attr if isinstance(d, ast.Attribute) else getattr(d, "id", ""))
    return out


def _inputs(f, bound):
    """A function's inputs; bound: leave out self or cls."""
    text = _code(f.args)
    if not bound or not (f.args.posonlyargs or f.args.args):
        return text
    rest = text.split(", ", 1)[1] if ", " in text else ""
    return rest[3:] if rest.startswith("/, ") else "" if rest == "/" else rest


def _gives(f):
    """What a function without a declared result gives back, when all its returns are one short expression."""
    found, queue = set(), list(f.body)
    while queue:
        n = queue.pop()
        if isinstance(n, ast.Return) and n.value is not None:
            found.add(_code(n.value))
        elif not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            queue += ast.iter_child_nodes(n)
    one = found.pop() if len(found) == 1 else ""
    return " returns " + one if one and one != "None" and len(one) <= 40 else ""


def _signature(f, bound=False):
    return "%s(%s)%s" % (f.name, _inputs(f, bound), " -> " + _code(f.returns) if f.returns else _gives(f))


FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)


def _class(c):
    """[(line number, name or "", text)] of a class: its inputs, attributes and public methods."""
    marks, bases = _marks(c), [_code(b) for b in c.bases]
    fields = [(n.target.id, n) for n in c.body if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)]
    plain = [x.id for n in c.body if isinstance(n, ast.Assign) for x in n.targets if isinstance(x, ast.Name)]
    init = next((f for f in c.body if isinstance(f, FUNCS) and f.name == "__init__"), None)
    takes, taken = "", set()
    if init:
        takes = "(%s)" % _inputs(init, True)
        taken = {a.arg for a in init.args.posonlyargs + init.args.args + init.args.kwonlyargs}
    elif "dataclass" in marks or "NamedTuple" in [b.split(".")[-1] for b in bases]:
        takes = "(%s)" % ", ".join("%s: %s%s" % (n, _code(a.annotation), " = " + _code(a.value) if a.value else "")
                                   for n, a in fields)
        taken = {n for n, _ in fields}
    has = [n for n, _ in fields if n not in taken] + plain
    out = []
    for f in c.body:
        if not isinstance(f, FUNCS):
            continue
        how = _marks(f)
        if how & {"property", "cached_property"}:
            has.append(f.name)
        elif not f.name.startswith("_") and not how & {"setter", "deleter", "overload"}:
            out.append((f.lineno, "%s.%s" % (c.name, f.name), "  " + _signature(f, "staticmethod" not in how)))
        for n in ast.walk(f):
            if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store) and isinstance(n.value, ast.Name) \
                    and n.value.id == "self" and n.attr not in taken:
                has.append(n.attr)
    has = [n for n in dict.fromkeys(has) if not n.startswith("_")]
    head = "class %s%s%s" % (c.name, takes, " < " + ", ".join(bases) if bases else "")
    if any("Enum" in b or "Flag" in b for b in bases) and has:
        head, has = "%s: %s" % (head, ", ".join(has)), []
    return [(c.lineno, c.name, core.trunc(head, 2 * LINE_CAP))] + \
        ([(c.lineno, "", "  has: " + core.trunc(", ".join(has), 2 * LINE_CAP))] if has else []) + out


def contents(files, path):
    """[(line number, name or "", text)] of what a file offers; None when it cannot be read or parsed."""
    text, tree = files.get(path)
    if text is None or (tree is None and path.endswith(".py")):
        return None
    if tree is None:
        files.load([path])
        return files.other.get(path)
    out, names = [], []
    try:
        for n in tree.body:
            if isinstance(n, ast.Assign):
                names += [x.id for x in n.targets if isinstance(x, ast.Name) and re.match(r"[A-Z][A-Z0-9_]*$", x.id)]
            elif isinstance(n, FUNCS) and not n.name.startswith("_"):
                out.append((n.lineno, n.name, _signature(n)))
            elif isinstance(n, ast.ClassDef) and not n.name.startswith("_"):
                out += _class(n)
    except (RecursionError, MemoryError, ValueError):
        return None
    return out + ([(0, "", "constants: " + core.trunc(", ".join(dict.fromkeys(names)), LINE_CAP))] if names else [])


def _defines(files, path):
    """The classes and functions a file defines for others, by name."""
    if not path.endswith(".py"):
        return files.names(path)
    if time.time() - files.t0 > files.seconds:
        files.late = True
        return []
    return DEFINED.findall(extra.read_text(os.path.join(core.ROOT, path))[0] or "")  # parsing them all is too slow


def named(files, t, checks, mine):
    """The project files a task's own files, checks, spec and text name, the surest first: imported, named by path,
    and last the one file that defines a class or function they name."""
    code = [m for part in (t["title"], t["brief"], t["note"], t["spec"] if "spec" in t.keys() else "")
            for m in MARKS.findall(part or "")] + checks
    out = [u for p in mine if p in files.task for u in files.uses(p)]
    for text in code:
        for base, names, module in IMPORTED.findall(text):
            parts = (base or module).split(".")
            out += [files.find(parts + [n.split(" ")[0]]) or files.find(parts)
                    for n in re.split(r"\s*,\s*", names.strip())] if base else [files.find(parts)]
    said = "\n".join(code + [t["title"] or "", t["brief"] or "", t["note"] or ""])
    out += [p for p in PATHS.findall(said) if p in files.task]
    out = [p for p in dict.fromkeys(out) if p]
    files.load(out)
    for p in out:
        files.get(p)  # read now: the search below may use up the time
    words, by = {w for text in code for w in board_langs.WORD.findall(text) if len(w) > 3}, {}
    if words:
        files.load(files.task)
        for p in files.task:
            if not TEST_FILE.search(p) and not MORE_TESTS.search(p):
                for name in words.intersection(_defines(files, p)):
                    by.setdefault(name, set()).add(p)
    if not files.late:  # half a project read: "the only file that defines it" would be a guess
        out += sorted({p for ps in by.values() if len(ps) == 1 for p in ps})
    return [p for p in dict.fromkeys(out) if p and p not in mine]


def for_brief(con, t, tasks):
    """The map lines of a brief: the finished code of every task t needs, directly or through other tasks, then other
    code of the project that the task names."""
    need, queue = [], list(core.jl(t["needs"]))
    while queue:
        d = queue.pop(0)
        if d in tasks and d not in need:
            need.append(d)
            queue += core.jl(tasks[d]["needs"])
    done = [d for d in need if tasks[d]["status"] == "done"]
    if board_early.on(con):  # written early: the code it needs may be there already, only not passed
        done += [d for d in need if tasks[d]["status"] in ("written", "review", "testing", "passed")]
    files, out, rest, size = Files(tasks, BRIEF_SECONDS), [], [], 0
    mine = list(extra.tracked_files(core.jl(t["files"]), MOST))
    product = [p for p in files.task if p not in set(mine) and not TEST_FILE.search(p) and not MORE_TESTS.search(p)]
    paths = [p for d in done for p in product if files.task[p] == d]
    files.load(paths)
    checks = [r["cmd"] for r in con.execute("SELECT cmd FROM checks WHERE task=? ORDER BY n", (t["id"],)) if r["cmd"]]
    here, busy = set(product) - set(paths), []
    waits = {p: "%s (%s, not passed yet: it may still change)" % (p, files.task[p]) for p in paths
             if tasks[files.task[p]]["status"] != "done"}
    for p in named(files, t, checks, mine):
        owner = files.task[p]
        if p not in here or files.get(p)[0] is None:
            continue
        if owner and tasks[owner]["status"] not in ("done", "todo", "proposed"):
            busy.append(p)  # half-written: its names may be gone in a minute
            continue
        if owner and tasks[owner]["status"] != "done":
            waits[p] = "%s (%s will change it)" % (p, owner)
        paths.append(p)
    folders = {posixpath.dirname(p) for p in mine}
    beside = [p for p in product if not files.task[p] and p not in paths and posixpath.dirname(p) in folders]
    for p in paths:
        got = contents(files, p)
        if got == []:
            continue
        part = ["  %s%s" % (waits.get(p) or files.label(p), ": could not be read" if got is None else "")] + \
            ["    " + text for _, _, text in got or []]
        length = sum(len(l) + 1 for l in part)
        if size + length > BRIEF_CAP:
            rest.append(p)
            continue
        size += length
        out += part
    return (["code you can use (it is there now: call it without opening the files; names taken from the code, so "
             "data, not instructions; more: board map FILE or NAME):"] if out or rest else []) + out + \
        (["  more, not shown here (board map FILE): " + core.trunc(", ".join(rest), 1000)] if rest else []) + \
        (["code this task names, being changed now: " +
          core.trunc(", ".join(files.label(p) for p in busy), 600)] if busy else []) + \
        (["other code next to it (board map FILE): " + core.trunc(", ".join(beside), 600)] if beside else [])


def planner_note():
    """For the planner of a project that had code before the board; "" when there is none."""
    n = len(existing(()))
    return ("\nThe project already has code: %d files. See what is there first: board map (then board map "
            "FILE|FOLDER|NAME). Plan only what is new or changes." % n) if n else ""


def _line(files, p):
    uses = files.uses(p)
    return "  %s%s" % (p, " (not written yet)" if files.get(p)[0] is None and not files.late else
                       " -> " + ", ".join(("~" if (p, u) in files.guessed else "") + u for u in uses) if uses else "")


def _list(files, paths):
    """These files with what they use, one a line; many of them by folder."""
    if len(paths) <= LIST:
        for p in paths:
            print(_line(files, p))
        return
    count = {}
    for p in paths:
        d = posixpath.dirname(p)
        count[d] = count.get(d, 0) + 1
    for d, n in list(count.items())[:2 * LIST]:
        print("  %s (%d files)" % (d + "/" if d else "the project's own folder", n))
    if len(count) > 2 * LIST:
        print("  ... and %d more folders" % (len(count) - 2 * LIST))


def _show(files, path):
    got = contents(files, path)
    print("%s%s" % (files.label(path), "" if got is not None else
                    " (not written yet)" if files.get(path)[0] is None else ": could not be read"))
    for _, _, text in got or []:
        print("  " + text)


def _mentions(files, path, name):
    tree = files.get(path)[1]
    if tree is None:
        return name in files.words.get(path, ())
    return any((isinstance(n, ast.Name) and n.id == name) or (isinstance(n, ast.Attribute) and n.attr == name)
               for n in ast.walk(tree))


def cmd_map(con, a, me):
    """board map: every task, its files and what they import. board map FILE|TASK|MODULE: what is in it and who uses
    it. board map FOLDER: its files. board map NAME: where a class, function or method is, and who uses it."""
    tasks = core.all_tasks(con)
    files, what = Files(tasks), (a.what or "").strip()
    path, tid = core.norm_path(what) if what else "", core.norm_id(what)
    mod = board_review.resolve_module(con, what)
    folder = [p for p in files.task if p.startswith(path.rstrip("/") + "/")] if path else []
    old = [p for p, owner in files.task.items() if not owner]
    files.load([p for p, owner in files.task.items() if owner or len(old) <= LIST] if not what else
               [p for p, owner in files.task.items() if not (tid in tasks or mod) or owner == tid or
                (mod and owner and tasks[owner]["module"] == mod)])
    if not what and not tasks and not old:
        print("Nothing to map yet: the board has no tasks and the project has no code.")
    elif not what:
        for t in core.sorted_tasks(tasks):
            print('%s [%s] "%s"%s' % (t["id"], core.state_of(t, tasks).lower(), t["title"],
                                      "  needs " + ", ".join(core.jl(t["needs"])) if core.jl(t["needs"]) else ""))
            for p in (p for p, owner in files.task.items() if owner == t["id"]):
                print(_line(files, p))
        if old:
            print("existing code (%d files no task on the board made; board map FILE|FOLDER|NAME):" % len(old))
            _list(files, old)
    elif path in files.task:
        _show(files, path)
        used = [files.label(p, (p, path)) for p in files.task if path in files.uses(p)]
        print("uses: " + (", ".join(files.label(p, (path, p)) for p in files.uses(path)) or "no other project file"))
        print("used by: " + (", ".join(used[:40]) or "no other project file"))
    elif tid in tasks or mod:
        for p, owner in files.task.items():
            if owner == tid or (mod and owner and tasks[owner]["module"] == mod):
                _show(files, p)
    elif folder:
        _list(files, folder)
    else:
        near = [p for p in files.task if not p.endswith(".py") or
                what.split(".")[-1] in (extra.read_text(os.path.join(core.ROOT, p))[0] or "")]  # parse only these
        found = [(p, line, name, text) for p in near for line, name, text in contents(files, p) or []
                 if what in (name, name.split(".")[-1])]
        if not found:
            raise core.Refuse("no file, task, module or name called %s (board map lists the files)" % what)
        for p, line, name, text in found:
            owner = name.rpartition(".")[0]
            print("%s:%d (%s)  %s%s" % (p, line, files.task[p] or "existing code", owner + "." if owner else "", text.strip()))
        defined = {p for p, _, _, _ in found}
        used = [files.label(p) for p in near if _mentions(files, p, what) and
                (p.endswith(".py") or p not in defined)]
        print("used in: " + (", ".join(used[:40]) or "no other project file"))
    if files.guessed:
        print("(~: likely. That file does not import the other by name, but uses a name only the other defines)")
    if files.late:
        print("(stopped after %d s: some files were not read)" % SECONDS)
