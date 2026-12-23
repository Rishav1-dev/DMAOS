"""board_audit_code - what the audit's two sides must agree on: which files there are, and where a quoted line stands.
MIT License (see LICENSE).

The board uses it, and so does the auditors' tool in its own container (audit/auditor.py)."""
import hashlib
import os

SKIP = {"node_modules", "vendor", "venv", ".venv", "env", "__pycache__", "site-packages", ".git", ".next"}
MADE = ("package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock", "Cargo.lock", "go.sum", "composer.lock")
BIGGEST = 400000  # characters of one file; more is data or was made by a program


def load(top, path):
    """The text of one file inside the folder, or None: not there, a link, too big, or no text."""
    full = os.path.join(top, path)
    try:
        inside = os.path.realpath(full) == os.path.join(os.path.realpath(top), *path.split("/"))
        if not inside or not os.path.isfile(full) or os.path.getsize(full) > BIGGEST:
            return None
        with open(full, "rb") as f:
            data = f.read(BIGGEST + 1)
    except (OSError, ValueError):
        return None
    return None if b"\0" in data else data.decode("utf-8", "replace").replace("\r\n", "\n")


def mark(text):
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def files(top):
    """-> ({path: text}, [paths left out]): everything a person would read, in a fixed order."""
    out, left = {}, []
    for root, dirs, names in os.walk(top):
        dirs[:] = sorted(d for d in dirs if d not in SKIP)
        for n in names:
            path = os.path.relpath(os.path.join(root, n), top).replace(os.sep, "/")
            text = None if n in MADE or n.endswith((".min.js", ".min.css", ".map", ".svg")) else load(top, path)
            if text is None:
                left.append(path)
            elif text.strip():
                out[path] = text
    return dict(sorted(out.items())), sorted(left)


def share(all_files, part, of):
    """One auditor's part of the files: folders stay together, and every part is about as long as the others."""
    total, done, mine = sum(t.count("\n") + 1 for t in all_files.values()), 0, []
    for path, text in all_files.items():
        lines = text.count("\n") + 1
        if min(of, int((done + lines / 2) * of / total) + 1) == part:
            mine.append(path)
        done += lines
    return mine


def find(text, quote, near=0):
    """The line where these lines of code stand, or 0. Spaces do not count; the place closest to `near` wins."""
    want = [" ".join(x.split()) for x in str(quote).splitlines() if x.strip()]
    have = [(i, " ".join(x.split())) for i, x in enumerate(text.split("\n"), 1) if x.strip()]
    if not want or len("".join(want)) < 4:
        return 0
    hits = [have[i][0] for i in range(len(have) - len(want) + 1) if all(w in have[i + k][1] for k, w in enumerate(want))]
    return min(hits, key=lambda n: abs(n - near)) if hits else 0
