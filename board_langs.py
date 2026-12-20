"""board_langs - the code map for files in languages other than Python (used by board_map.py).
MIT License (see LICENSE).

Universal Ctags, when the container has it, says where each class, function and field of a file is (about 130
languages). The inputs and results are then read from the source line itself, the same way for every language. Without
Ctags, or for a language it does not know (Swift, Dart, Scala, Vue, ...), one rule finds the usual declarations.

The files are other agents' work. Ctags is C code, so it runs as its own process in its sandbox mode (it gets the text
on stdin and cannot open a file), without any configuration, with limits on time and memory. A file that crashes or
hangs it loses only its own map. The patterns here are written so that no text can make them slow.
"""
import json
import os
import posixpath
import re
import resource
import subprocess
import time

CTAGS = ("/usr/bin/ctags-universal", "/usr/bin/ctags", "/usr/local/bin/ctags")
DATA = ("JSON", "Yaml", "XML", "HTML", "Markdown", "ReStructuredText", "Asciidoc", "CSS", "SCSS", "SVG", "Iniconf")
ARGS = ["--quiet", "--options=NONE", "--_interactive=sandbox", "--languages=" + ",".join("-" + x for x in DATA),
        "--map-TypeScript=+.tsx", "--map-TypeScript=+.mts", "--map-TypeScript=+.cts", "--map-JavaScript=+.mjs",
        "--map-JavaScript=+.cjs", "--kinds-C=+p", "--kinds-C++=+p", "--fields=+nlsSaif"]
CHUNK = 40        # files given to one Ctags process
ROWS = 300        # names shown of one file
LINE_CAP = 240    # characters of one signature
NOT_CODE = set("json yaml yml xml html htm md rst txt adoc css scss sass less svg csv tsv toml ini cfg conf lock log "
               "env pem key png jpg gif pdf ipynb map".split())
FAMILY = {e: f for f, es in {"js": "js jsx mjs cjs ts tsx mts cts vue svelte", "c": "c h cc cpp cxx hh hpp hxx m mm cu",
                             "jvm": "java kt kts scala groovy", "sh": "sh bash zsh ksh"}.items() for e in es.split()}
HASH = set("rb sh pl pm r ex exs jl nim php ps1 tcl awk cr".split())       # languages with # comments
DASH = set("lua sql hs elm ada adb ads vhd vhdl".split())                  # with -- comments
TYPED = {"C", "C++", "C#", "Java", "D", "CUDA", "ObjectiveC", "Dart"}      # the result stands before the name
QUOTE1 = set("rs hs ml mli vb lisp clj scm el".split())                    # ' is not a string there
IDENT = re.compile(r"[\w$.?!:@-]{1,80}\Z")
WORD = re.compile(r"[A-Za-z_$][\w$]{2,}")
CALL = re.compile(r"func|method|proc|sub|prototype|constructor|rpc|^def$")
TYPE = re.compile(r"class|struct|interface|trait|enum$|union|protocol|^object$|^type|alias|^table$|^view$|^message$|"
                  r"^service$|^record$|^module$|^actor$|^extension$|^mixin$")
FIELD = re.compile(r"field|property|member|accessor|attribute|variable|constant$|getter")
PRIVATE = re.compile(r"\b(?:private|protected|fileprivate)\b")
ARROW = re.compile(r"\s*(?::[^=\n]{0,200})?=\s*(?:async\s+|async(?=\())?(?:function\b\s*\*?\s*\w*\s*)?(?=[(<]|(\w+)\s*=>)")
MODIFIER = re.compile(r"\b(?:public|private|protected|internal|static|final|abstract|virtual|override|async|inline|"
                      r"extern|sealed|partial|synchronized|native|default|readonly|unsafe|new)\b|@\w+(?:\([^)]*\))?")
DECL = re.compile(r"([ \t]*)((?:(?:export|default|public|open|final|abstract|sealed|static|async|override|pub|case|data|"
                  r"inline|implicit|private|protected|fileprivate|internal|mutating|extern|unsafe|const)[ \t]+)*)"
                  r"(func|fun|fn|function|def|defn|proc|sub|class|struct|enum|protocol|interface|trait|object|impl|"
                  r"extension|mixin|actor|record|type|union)[ \t]*\*?[ \t]+([A-Za-z_$][\w$]*)")
DART = re.compile(r"( {0,2})(?:static[ \t]+)?(?!return\b|new\b|else\b|await\b|throw\b|var\b|final\b|const\b)"
                  r"[A-Za-z_][\w<>?,.]*[ \t]+([A-Za-z_]\w*)[ \t]*\(")
METHOD = re.compile(r"([ \t]+)(?:(?:static|async|get|set)[ \t]+)*\*?[ \t]*(?!(?:if|for|while|switch|catch|with|return|function)\b)"
                    r"([A-Za-z_$][\w$]*)[ \t]*\(")
IMPORTS_ALL = {"js", "c", "sh", "dart"}  # languages where a file always names the files it uses
BASES = re.compile(r"\s*(?:extends\s+|:\s*(?!:))([\w.]+)")
QUOTED = re.compile(r"(?:\bfrom|\brequire(?:_relative|_once)?|\binclude(?:_once)?|\bimport|\bsource|\bpart|\bload|@use|"
                    r"\bexport)\s*\(?\s*[\"'<]([^\"'<>\n]{1,200})[\"'>]")
SOURCED = re.compile(r"(?m)^[ \t]*(?:\.|source)[ \t]+[\"']?([\w./-]{1,200})")
GO_IMPORT = re.compile(r"(?m)^[ \t]*(?:import[ \t]+)?(?:[\w.]+[ \t]+)?\"([^\"\n]{1,200})\"[ \t]*$")
DOTTED = re.compile(r"(?m)^[ \t]*(?:pub(?:\([^)\n]*\))?[ \t]+)?(?:import|using|use|mod|open|alias)[ \t]+(?:static[ \t]+)?"
                    r"([A-Za-z_]\w*(?:(?:\.|::|\\)\w+)*)")


def ext(path):
    return posixpath.splitext(path)[1][1:].lower()


def family(path):
    return FAMILY.get(ext(path), ext(path))


def is_code(path):
    return ext(path) not in NOT_CODE


def scrub(text, path):
    """The text without comments, and with long strings as "..." (they could be written to talk to an agent). Lines
    keep their numbers. Every piece of the pattern matches to its end or to the end of the text, so it stays linear."""
    e = ext(path)
    parts = [r"/\*(?:.*?\*/|.*)"] if e not in HASH | DASH or e == "php" else []
    parts += [r'"(?:\\.|[^"\\\n])*"?'] + ([] if e in QUOTE1 else [r"'(?:\\.|[^'\\\n])*'?"])
    parts += [r"`(?:\\.|[^`\\])*`?"] if FAMILY.get(e) == "js" or e == "go" else []
    parts += [r"#[^\n{]*"] if e in HASH else [r"--[^\n]*"] if e in DASH else [r"//[^\n]*"]

    def short(m):
        t = m.group(0)
        if t[0] not in "\"'`":
            return " " + "\n" * t.count("\n")
        return t if len(t) <= 32 and "\n" not in t else t[0] + "..." + t[0] + "\n" * t.count("\n")
    return re.sub("|".join(parts), short, text, flags=re.S)


# --- finding the names ----------------------------------------------------------------------------

def _limits():
    resource.setrlimit(resource.RLIMIT_AS, (1 << 30, 1 << 30))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def _ask(tool, files, seconds):
    """Ctags's answer for [(path, text)]: ([tags of each file it finished], did it finish all of them)."""
    data = b""
    for n, (p, text) in enumerate(files):
        raw = text.encode("utf-8", "replace")
        name = "f%d%s" % (n, posixpath.splitext(p)[1]) if ext(p) else posixpath.basename(p)
        data += json.dumps({"command": "generate-tags", "filename": name, "size": len(raw)}).encode() + b"\n" + raw
    try:
        out = subprocess.run([tool] + ARGS, input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd="/",
                             timeout=seconds, preexec_fn=_limits, env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}).stdout
    except subprocess.TimeoutExpired as e:
        out = e.stdout or b""
    except OSError:
        return [], False
    done, tags = [], []
    for line in out.decode("utf-8", "replace").splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("_type") == "tag":
            tags.append(d)
        elif d.get("_type") == "completed":
            done.append(tags)
            tags = []
    return done, len(done) == len(files)


def _tags(texts, end):
    """{path: tags} from Ctags, for the files it could read; {} without a working, sandboxed Ctags."""
    tool = next((c for c in CTAGS if os.path.isfile(c)), None)
    if not texts or not tool or not _ask(tool, [("a.js", "function f() {}")], 2)[1]:
        return {}
    out, todo = {}, list(texts.items())
    while todo and time.time() < end:
        part, todo = todo[:CHUNK], todo[CHUNK:]
        got, whole = _ask(tool, part, min(3, max(0.5, end - time.time())))
        if not whole:  # one of them broke it: each on its own, so only that one is lost
            got = []
            for f in part:
                one = _ask(tool, [f], min(1, end - time.time()))[0] if time.time() < end else []
                got.append(one[0] if one else None)
        out.update({p: t for (p, _), t in zip(part, got) if t is not None})
    return out


def _declared(path, lines):
    """The same tags from one rule, for files Ctags does not know: `func name`, `class Name`, ..."""
    out, inside = [], []
    for n, line in enumerate(lines, 1):
        m = DECL.match(line[:500])
        d = None if m or ext(path) != "dart" else DART.match(line[:500])
        if not m and family(path) == "js" and any(k == "class" for _, k, _ in inside):
            d = METHOD.match(line[:500])
        if not m and not d:
            continue
        kind, name = (m.group(3), m.group(4)) if m else ("function", d.group(2))
        pad = len((m or d).group(1).expandtabs(4))
        while inside and inside[-1][0] >= pad:
            inside.pop()
        owner = inside[-1] if inside else (0, "", "")
        inside.append((pad, kind, name))
        if kind in ("impl", "extension"):
            continue
        out.append({"kind": "function" if kind in ("fun", "fn", "defn") else kind, "name": name, "line": n,
                    "scope": owner[2], "scopeKind": owner[1], "language": "Dart" if d else ""})
    return out


# --- what a declaration says ----------------------------------------------------------------------

def _closed(s):
    """The length of the bracketed group s starts with, or 0 when it does not close."""
    depth = 0
    for i, c in enumerate(s):
        if c in "([{<":
            depth += 1
        elif c in ")]}" or (c == ">" and s[i - 1] not in "-="):
            depth -= 1
            if depth <= 0:
                return i + 1
    return 0


def _short(s):
    s = re.sub(r",\s*(?=[)\]}])", "", " ".join(s.split()))
    s = re.sub(r"(?<=[(\[])\s+|\s+(?=[)\]])", "", s)
    return s[:LINE_CAP] + ("..." if len(s) > LINE_CAP else "")


def _read(tag, lines, path):
    """(text before the name or None, inputs with brackets or "", result, rest) of a declaration, from its source."""
    n = int(tag["line"])
    first = lines[n - 1] if 0 < n <= len(lines) else ""
    m = re.search(r"(?<![\w$])%s(?![\w$])" % re.escape(tag["name"].lstrip("#")), first[:2000])
    if not m:
        return None, _short(scrub(tag.get("signature") or "", path)), "", ""
    before = re.split(r"[{};]", first[:m.start()])[-1]  # other declarations can stand on the same line
    rest = "\n".join([first[m.end():m.end() + 1500]] + lines[n:n + 30])[:1500]
    arrow = ARROW.match(rest)
    if arrow:
        if arrow.group(1):
            return before, "(%s)" % arrow.group(1), "", ""
        rest = rest[arrow.end():]
    s = rest.lstrip(" \t")
    if s[:1] in ("<", "["):  # type parameters
        s = s[_closed(s):].lstrip()
    if not s.startswith("(") or not _closed(s):
        return before, "", "", s
    size = _closed(s)
    tail = re.split(r"[{;=\n]", s[size:], 1)[0].strip()
    if arrow and not re.match(r"\s*(?::[^{;\n]*)?=>|\s*(?::[^{;\n]*)?\{", s[size:]):
        return before, "", "", s  # a value in brackets, not a function
    good = re.match(r"(?::|->|const\b|throws\b|noexcept\b)", tail) or ext(path) == "go"
    return before, s[:size], tail.rstrip(":") if good and len(tail) < 160 else "", s[size:]


def _hidden(tag, before, path, exported):
    """Is this name private to its file or class?"""
    name, e = tag["name"], ext(path)
    if before is None:  # a line too long to look at: only what Ctags says
        return name[0] in "_#" or tag.get("access") in ("private", "protected")
    before = re.split(r"[,(]", before)[-1]
    top = not tag.get("scope") or tag.get("scopeKind") in ("package", "namespace")
    return (name[0] in "_#" or before.endswith("#") or tag.get("access") in ("private", "protected")
            or bool(PRIVATE.search(before))
            or (e == "go" and name[:1].islower())
            or (e == "rs" and "pub" not in before and tag.get("scopeKind") != "interface" and tag["kind"] != "enumerator")
            or (e in ("c", "cc", "cpp", "cxx") and top and bool(tag.get("file") or re.search(r"\bstatic\b", before)))
            or (top and exported is not None and "export" not in before and name not in exported))


def _exported(clean):
    """The names a JavaScript file exports in a list or by assignment; None when it exports nothing (a plain script)."""
    if re.search(r"(?m)^export\b", clean):
        found = re.findall(r"(?m)^export\s*(?:\{([^}]{0,4000})|default\b([^\n{(]{0,200}))", clean)
        return set(WORD.findall(" ".join(" ".join(x) for x in found)))
    found = re.findall(r"\bmodule\.exports\s*=\s*(?:\{([^}]{0,4000})|([^\n{(]{0,200}))|\bexports\.(\w+)\s*=\s*([\w$]*)", clean)
    if found:  # walk.Walker = Walker, beside module.exports = walk
        found += [(x,) for x in re.findall(r"(?m)^[\w$]+\.[\w$]+[ \t]*=[ \t]*([\w$]+)", clean)]
    return set(WORD.findall(" ".join(" ".join(x) for x in found))) or None


def offers(path, text, tags):
    """[(line, name, text)] of what a file offers other files; members as Owner.name, right under their owner."""
    clean = scrub(text, path)
    lines = clean.split("\n")
    exported = _exported(clean) if FAMILY.get(ext(path)) == "js" and ext(path) not in ("vue", "svelte") else None
    if not tags:
        tags = _declared(path, lines)
    elif family(path) == "js":  # Ctags loses its way in some code without semicolons: add what it missed
        seen = {(t.get("name"), t.get("line")) for t in tags}
        tags = sorted(tags + [t for t in _declared(path, lines) if (t["name"], t["line"]) not in seen],
                      key=lambda t: t.get("line", 0))
    types, order, loose, hidden = {}, [], [], set()
    for t in tags[:20 * ROWS]:
        kind, name = str(t.get("kind", "")), str(t.get("name", ""))
        if not IDENT.match(name) or name.startswith(("anonFunc", "__anon")) or "line" not in t \
                or CALL.search(str(t.get("scopeKind", ""))) or kind == "implementation":
            continue
        owner = re.split(r"\.|::|\\", str(t.get("scope") or ""))[-1]
        if t.get("scopeKind") in ("package", "namespace"):
            owner = ""
        before, takes, gives, rest = _read(t, lines, path)
        made = owner and (name in ("constructor", "__construct", "initialize", owner) or
                          (name == "init" and ext(path) == "swift"))
        private = _hidden(t, "" if made else before, path, exported)
        if CALL.search(kind) or (ARROW.match(_after(lines, t)) and takes):
            if made and owner in types:
                types[owner]["takes"] = takes
            elif not private and owner not in hidden and not made:
                first = " ".join(MODIFIER.sub(" ", before or "").split()) if t.get("language") in TYPED else ""
                first = first + " " if first and re.match(r"[\w<>\[\],.:*&? ]+\Z", first) else ""
                if ext(path) == "rs":
                    takes = re.sub(r"^\(\s*&?(?:'\w+\s+)?(?:mut\s+)?self\s*,?\s*", "(", takes)
                said = _short(first + name + (takes or "()" if FAMILY.get(ext(path)) == "sh" else takes) +
                              ("" if not gives else gives if gives[0] == ":" else " " + gives))
                (types[owner]["calls"] if owner in types else loose).append(
                    (int(t["line"]), (owner + "." if owner else "") + name,
                     said if owner in types or not owner else owner + ": " + said))
        elif TYPE.search(kind):
            if private:
                hidden.add(name)
                continue
            if name not in types:
                base = t.get("inherits") or (BASES.match(re.sub(r"^\([^)]*\)", "", (takes + rest).lstrip())) or [0, ""])[1]
                types[name] = {"line": int(t["line"]), "kind": kind, "takes": takes, "base": str(base), "has": [],
                               "calls": []}
                order.append(name)
        elif owner in types and not private and (FIELD.search(kind) or kind.startswith("enum")):
            types[owner]["has"].append(name)
        elif not owner and not private and re.match(r"const|macro", kind) and re.match(r"[A-Z][A-Z0-9_]*\Z", name):
            loose.append((int(t["line"]), name, name))
    out = []
    for name in order:
        t = types[name]
        if t["kind"] == "module" and not t["calls"]:
            continue
        listed = t["kind"] in ("enum", "table", "view", "message") and t["has"]
        head = "%s %s%s%s" % (t["kind"], name, t["takes"], " < " + t["base"].replace(",", ", ") if t["base"] else "")
        takes = set(re.findall(r"\w+", t["takes"]))
        has = ", ".join(x for x in dict.fromkeys(t["has"]) if x not in takes)
        out.append((t["line"], name, _short(head + (": " + has if listed and has else ""))))
        if has and not listed:
            out.append((t["line"], "", "  has: " + _short(has)))
        out += [(n, full, "  " + said) for n, full, said in t["calls"]]
    out += loose
    if len(out) > ROWS:
        out = out[:ROWS] + [(0, "", "... %d more names" % (len(out) - ROWS))]
    return out


def _after(lines, t):
    """The text right after a tag's name on its line."""
    line = lines[int(t["line"]) - 1][:2000] if 0 < int(t["line"]) <= len(lines) else ""
    at = line.find(t["name"])
    return line[at + len(t["name"]):] if at >= 0 else ""


def read_all(texts, seconds):
    """{path: text} -> ({path: what it offers}, did the time run out)."""
    end = time.time() + seconds
    tags = _tags({p: t for p, t in texts.items() if is_code(p)}, end)
    out = {}
    for p, text in texts.items():
        if time.time() > end:
            return out, True
        out[p] = offers(p, text, tags.get(p)) if is_code(p) else []
    return out, False


# --- which files it uses --------------------------------------------------------------------------

def module(path):
    """The path code imports a file by: src/money.rs -> src/money, web/cart/index.ts -> web/cart."""
    base = posixpath.splitext(path)[0]
    return posixpath.dirname(base) if posixpath.basename(base) in ("index", "mod") and "/" in base else base


def by_end(peers):
    """{last part of the path code imports it by: files}: what links() looks in."""
    ends = {}
    for p in peers:
        ends.setdefault(posixpath.basename(module(p)), []).append(p)
    return ends


def links(path, text, ends, names):
    """The files in ends (by_end of this kind of language) that this file's imports name. names(path) -> its public
    names."""
    out, here, e = [], posixpath.dirname(path), ext(path)

    def find(target, loose):
        base = posixpath.normpath(target)
        stem = posixpath.splitext(base)[0] if ext(base) in FAMILY or ext(base) == e else base
        near = ends.get(posixpath.basename(stem), [])
        hits = [p for p in near if p == base] or [p for p in near if module(p) == stem]
        if not hits and loose:
            hits = [p for p in near if p.endswith("/" + base) or module(p).endswith("/" + stem)]
        exact = [p for p in hits if ext(p) == ext(base)]
        return (exact or hits)[:1] if len(exact or hits) == 1 or not loose else []
    for t in QUOTED.findall(text)[:500] + (SOURCED.findall(text)[:500] if family(path) == "sh" else []):
        t = t.replace("\\", "/")
        if t[:2] in ("@/", "~/"):
            out += find(t[2:], True)
        elif t.startswith("."):
            out += find(posixpath.join(here, t), False)
        elif family(path) != "js":
            out += find(posixpath.join(here, t), False) or find(t, True)
    if e == "go":
        words, peers = set(WORD.findall(text)), [p for ps in ends.values() for p in ps]
        for t in GO_IMPORT.findall(text)[:500]:
            near = [p for p in peers if posixpath.dirname(p) and ("/" + t).endswith("/" + posixpath.dirname(p))]
            out += [p for p in near if words & set(names(p))] or near[:3]
    elif family(path) not in ("js", "sh"):
        for t in DOTTED.findall(text)[:500]:
            parts = re.split(r"\.|::|\\", t)
            while parts and parts[0] in ("crate", "self", "super", "package"):
                parts = parts[1:]
            for p in (parts, parts[:-1]):
                hit = find("/".join(p), True) if p else []
                if hit:
                    out += hit
                    break
    return [p for p in dict.fromkeys(out) if p != path]
