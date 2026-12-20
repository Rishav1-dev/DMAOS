#!/bin/sh
# Feature tests for the board: auto-next, automatic diffs, inactivity takeover, commit guard, sub-agent names,
# dashboard server. Uses throwaway databases and a throwaway project folder; touches nothing real.
#   sh tests/test_features.sh
set -u
export BOARD_CLAIM_UNIT=task  # this suite tests single tasks; module claims have their own (test_module_work.sh ...)
HERE="$(cd "$(dirname "$0")" && pwd)"
B="python3 $HERE/../board.py"
T=/tmp/board-feature-tests
FAILS=0
ok() { if printf '%s' "$2" | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | head -14; FAILS=$((FAILS+1)); fi; }
no() { if printf '%s' "$2" | grep -q -- "$3"; then echo "FAIL  $1   (unexpected: $3)"; printf '%s\n' "$2" | head -14; FAILS=$((FAILS+1)); else echo "PASS  $1"; fi; }

rm -rf $T; mkdir -p $T/proj/lib $T/out
export BOARD_DB=$T/b.db BOARD_OUT=$T/out BOARD_ROOT=$T/proj BOARD_CONTAINER_LOG=$T/log.txt BOARD_INACTIVE_MINUTES=0.05
printf 'def a():\n    return 1\n' > $T/proj/lib/a.py
printf 'def b():\n    return 2\n' > $T/proj/lib/b.py
printf 'SECRET=1\n' > $T/proj/lib/.env

echo "== setup"
$B add "Module A" --files lib/a.py,lib/.env --note "in: none, out: 1" --as owner >/dev/null
$B add "Module B" --files lib/b.py --as owner >/dev/null
$B add "Integrate" --needs T1,T2 --files lib/c.py --as owner >/dev/null
$B status --as A2 >/dev/null

echo "== automatic diffs and auto-next"
$B claim T1 --as A1 >/dev/null
printf 'def a2():\n    return 3\n' >> $T/proj/lib/a.py
printf 'SECRET=2\n' >> $T/proj/lib/.env
out=$($B submit T1 --as A1 --how "run lib/a.py" --result "added a2")
ok "submit records the changed files by itself" "$out" "lib/a.py"
ok "submit hands the author its next task" "$out" "CONTINUE: you are on T2"
out=$($B diff T1)
ok "diff stored for the modified file" "$out" "modified"
ok "sensitive file is withheld" "$out" "withheld"
out=$($B diff T1 lib/a.py)
ok "stored diff has the added line" "$out" "+def a2"
n=$(python3 -c "
import sqlite3
c = sqlite3.connect('$T/b.db')
print(c.execute(\"SELECT (SELECT COUNT(*) FROM snapshots WHERE content LIKE '%SECRET%') + (SELECT COUNT(*) FROM diffs WHERE diff LIKE '%SECRET=%')\").fetchone()[0])")
ok "no secret content stored in the database" "$n" "^0$"

echo "== test, pass, close"
out=$($B status --as A2)
ok "A2 is pinged that T1 waits for a test" "$out" "T1"
$B test T1 --as A2 >/dev/null
$B pass T1 --as A2 >/dev/null
$B lock git --as A2 >/dev/null
out=$($B done T1 --as A2 --result "pushed abc123")
ok "tester closes the module" "$out" "DONE T1"
ok "nothing left is reported, not invented" "$out" "NOTHING LEFT FOR YOU"

echo "== inactivity takeover (limit 0.05 min = 3 s)"
printf 'def b2():\n    return 4\n' >> $T/proj/lib/b.py
sleep 6
out=$($B status --as A2)
ok "A2 hears that the board reopened T2" "$out" "board opened T2"
ok "T2 is listed INCOMPLETE" "$out" "INCOMPLETE"
# exactly one option: the status ping hands it over (board takes it)
ok "A2 takes the abandoned task before new work" "$out" "Claimed T2"
ok "takeover instructions are shown" "$out" "TAKEOVER"
out=$($B submit T2 --as A2 --how "x" --result "finished b")
ok "submit adds the takeover comment itself" "$out" "TAKEOVER NOTE for T2"
ok "takeover note written to the file" "$out" "lib/b.py"
ok "comment sits at the end of the file" "$(tail -n 2 $T/proj/lib/b.py)" "board-takeover: T2 completed by A2 while A1 was away"
ok "submit accepted with the note" "$out" "Submitted"

echo "== sub-agent names and worker prompt"
out=$($B prompt --as A1.2)
ok "worker prompt carries the sub-agent name" "$out" "board wait --as A1.2"
$B status --as A1.2 >/dev/null
ok "sub-agent is listed" "$($B status)" "A1.2"

echo "== commit guard (enforced inside the sandbox, or with BOARD_ENFORCE=1)"
G=$T/gitproj; mkdir -p $G
( cd $G && git init -q && git config user.email t@t && git config user.name t && printf 'x\n' > m.txt && printf 'y\n' > other.txt && git add . && git commit -q -m init )
mkdir -p $T/out-g
export BOARD_DB=$T/g.db BOARD_OUT=$T/out-g BOARD_ROOT=$G BOARD_ENFORCE=1
$B add "Module M" --files m.txt --as owner >/dev/null
$B claim T1 --as A1 >/dev/null; printf 'x2\n' >> $G/m.txt
$B submit T1 --as A1 --how "cat m.txt" --result "m" >/dev/null
$B test --as A2 >/dev/null; $B pass T1 --as A2 >/dev/null
( cd $G && git add m.txt )
ok "commit blocked without the git lock" "$($B guard-commit)" "git lock"
$B lock git --as A2 >/dev/null
ok "commit allowed for the passed module" "$($B guard-commit)" "commit allowed"
( cd $G && printf 'z\n' >> other.txt && git add other.txt )
ok "extra staged file is refused" "$($B guard-commit)" "other.txt"
( cd $G && git restore --staged other.txt )
no "enforcement can be switched off (owner's own PC)" "$(BOARD_ENFORCE=0 $B guard-commit)" "blocked"
unset BOARD_ENFORCE

echo "== dashboard server and data files"
export BOARD_DB=$T/b.db BOARD_OUT=$T/out BOARD_ROOT=$T/proj
$B serve --port 4799 > $T/serve.log 2>&1 &
SP=$!
sleep 2
out=$(python3 - <<'PY'
import json, urllib.error, urllib.request
def get(p, method="GET"):
    try:
        r = urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:4799" + p, method=method), timeout=5)
        return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""
s, b = get("/api/state"); st = json.loads(b)
print("state", s, len(st["tasks"]), "tasks", len(st["agents"]), "agents", sorted(set(a["parent"] or a["name"] for a in st["agents"])))
s, b = get("/api/diffs"); print("diffs", s, [t["id"] for t in json.loads(b)["tasks"] if t["files"]])
s, b = get("/api/diff/T1"); print("diff T1", s, len(json.loads(b)["files"]), "files")
print("page", get("/")[0], "diffs page", get("/diffs")[0], "style", get("/style.css")[0])
print("traversal", get("/../board.py")[0], get("/%2e%2e/board.py")[0])
print("post", get("/api/state", "POST")[0])
PY
)
kill $SP 2>/dev/null
echo "$out"
ok "API serves the state" "$out" "state 200 3 tasks"
ok "API lists the diffs" "$out" "diffs 200 \['T1', 'T2'\]"
ok "API serves one task's diff" "$out" "diff T1 200 2 files"
ok "pages are served" "$out" "page 200 diffs page 200 style 200"
ok "path traversal is refused" "$out" "traversal 404 404"
ok "the server is read-only" "$out" "post 501"
ok "static data file written for file:// mode" "$(ls $T/out/dashboard/data 2>&1)" "state.js"

echo "== time zone: UTC unless set"
out=$(env -u BOARD_TZ_NAME -u BOARD_TZ_MINUTES BOARD_DB=$T/tz.db BOARD_OUT=$T/tzout $B status 2>&1 | grep -m1 "^BOARD  ")
ok "the board's clock is UTC by default" "$out" "^BOARD  [0-9][0-9]:[0-9][0-9] UTC"
ok "... and can be set" "$(BOARD_DB=$T/tz2.db BOARD_OUT=$T/tzout2 BOARD_TZ_NAME=XYZ BOARD_TZ_MINUTES=60 $B status 2>&1 | grep -m1 "^BOARD  ")" "^BOARD  [0-9][0-9]:[0-9][0-9] XYZ"

echo
echo "FAILED CHECKS: $FAILS"
[ "$FAILS" -eq 0 ]
