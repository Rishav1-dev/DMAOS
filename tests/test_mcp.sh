#!/bin/sh
# Tests for the MCP server agents connect through (setup/mcp_server.py) and dmaos-connect (setup/dmaos_connect.py).
# Throwaway folders under /tmp only; a fake board command; never the live board.
#   sh tests/test_mcp.sh [server|connect|agentdir]
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/.." && pwd)"
T=/tmp/board-mcp-tests
PART=${1:-all}
FAILS=0
ok() { if printf '%s' "$2" | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | head -8; FAILS=$((FAILS+1)); fi; }
no() { if printf '%s' "$2" | grep -q -- "$3"; then echo "FAIL  $1   (unexpected: $3)"; printf '%s\n' "$2" | head -8; FAILS=$((FAILS+1)); else echo "PASS  $1"; fi; }
want() { [ "$PART" = all ] || [ "$PART" = "$1" ]; }
D() { python3 $HERE/mcp_drv.py "$1" 2>&1; }
INIT='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"t","version":"1"}}}'
INITED='{"jsonrpc":"2.0","method":"notifications/initialized"}'
call() { printf '{"jsonrpc":"2.0","id":%s,"method":"tools/call","params":{"name":"%s","arguments":%s}}' "$1" "$2" "$3"; }

if want server; then
  echo "== server: the MCP handshake, five tools, each tool, errors"
  rm -rf $T; mkdir -p $T/proj $T/bin
  chmod 755 $T $T/proj $T/bin
  printf '#!/bin/sh\nif [ "$1" = prompt ]; then echo "You are a worker agent called A9 on a shared project."; exit 0; fi\necho "BOARD $*"; exit 3\n' > $T/bin/board
  chmod 755 $T/bin/board
  export DMAOS_PROJECT=$T/proj DMAOS_BOARD_CMD=$T/bin/board
  out=$(D "[$INIT]")
  ok "initialize answers with the protocol version" "$out" '"protocolVersion": *"2025-06-18"'
  ok "... names the server" "$out" '"name": *"dmaos"'
  ok "... and gives the worker prompt as instructions" "$out" 'worker agent called A9'
  ok "... and says it has tools" "$out" '"tools"'
  out=$(D "[$INIT, $INITED, {\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/list\"}]")
  ok "a notification gets no answer (two answers for two requests)" "$(printf '%s\n' "$out" | wc -l)" "^2$"
  ok "tools/list has exactly five tools" "$(printf '%s\n' "$out" | tail -1 | python3 -c 'import sys,json; print(sorted(t["name"] for t in json.load(sys.stdin)["result"]["tools"]))')" "^\['board', 'edit_file', 'read_file', 'shell', 'write_file'\]$"
  ok "every tool has an input schema" "$(printf '%s\n' "$out" | tail -1 | python3 -c 'import sys,json; print(all(t["inputSchema"]["type"]=="object" for t in json.load(sys.stdin)["result"]["tools"]))')" "^True$"
  out=$(D "[$INIT, $(call 3 board '{"args":"claim TA1 --result \"two words\""}')]")
  ok "board runs the board command with the arguments" "$out" 'BOARD claim TA1 --result two words'
  ok "... and reports its exit code" "$out" 'exit code 3'
  out=$(D "[$INIT, $(call 4 write_file '{"path":"a/b.txt","content":"one\ntwo\n"}')]")
  ok "write_file writes inside the project (folders made)" "$(cat $T/proj/a/b.txt 2>&1)" "^one$"
  ok "new files are group-writable (other agents of the project can edit them)" "$(stat -c %A $T/proj/a/b.txt)" "^-rw-rw-"
  out=$(DMAOS_SHELL_FD=99 D "[$INIT, $(call 5 shell '{"command":"echo RAN-AS-AGENT > ran.txt; echo RAN-AS-AGENT"}')]")
  ok "shell with its helper gone: an error, never run as the agent itself" "$out" "shell helper"
  no "... and the command did not run" "$out" "RAN-AS-AGENT"
  ok "... (no file written)" "$(ls $T/proj/ran.txt 2>&1)" "No such file"
  ok "... and so are new folders" "$(stat -c %A $T/proj/a)" "^drwxrwx"
  out=$(D "[$INIT, $(call 5 read_file '{"path":"a/b.txt"}')]")
  ok "read_file reads it back" "$out" 'one\\ntwo'
  out=$(D "[$INIT, $(call 6 read_file '{"path":"a/b.txt","offset":1,"limit":1}')]")
  ok "read_file offset/limit" "$out" '"text": *"two'
  out=$(D "[$INIT, $(call 7 edit_file '{"path":"a/b.txt","old":"two","new":"TWO"}')]")
  ok "edit_file replaces one exact match" "$(cat $T/proj/a/b.txt)" "TWO"
  out=$(D "[$INIT, $(call 8 edit_file '{"path":"a/b.txt","old":"nope","new":"x"}')]")
  ok "edit_file with no match is an error" "$out" '"isError": *true'
  printf 'x\nx\n' > $T/proj/dup.txt
  out=$(D "[$INIT, $(call 9 edit_file '{"path":"dup.txt","old":"x","new":"y"}')]")
  ok "edit_file with two matches is an error" "$out" 'found 2 times'
  out=$(D "[$INIT, $(call 10 shell '{"command":"pwd; echo hi >&2; exit 4"}')]")
  ok "shell runs in the project folder" "$out" "$T/proj"
  ok "... with stderr" "$out" 'hi'
  ok "... and the exit code" "$out" 'exit code 4'
  out=$(D "[$INIT, $(call 11 shell '{"command":"sleep 5","timeout":1}')]")
  ok "shell stops at its timeout" "$out" 'timed out after 1 s'
  out=$(D "[$INIT, $(call 12 shell '{"command":"head -c 100000 /dev/zero | tr \"\\\\0\" a"}')]")
  ok "long output is cut, with a note" "$out" 'output cut'
  out=$(D "[$INIT, $(call 13 nosuch '{}')]")
  ok "an unknown tool is an error" "$out" 'unknown tool'
  out=$(D '[{"jsonrpc":"2.0","id":14,"method":"no/such"}]')
  ok "an unknown method is a JSON-RPC error" "$out" '"code": *-32601'
  out=$(D '[{"jsonrpc":"2.0","id":15,"method":"ping"}]')
  ok "ping answers" "$out" '"result": *{}'
  echo root-only > $T/secret; chmod 600 $T/secret
  out=$(DRV_PREFIX="runuser -u nobody --" D "[$INIT, $(call 16 read_file "{\"path\":\"$T/secret\"}")]")
  ok "the OS walls hold: another user's file is refused" "$out" 'Permission denied'
  no "... and its content is not shown" "$out" 'root-only'
  ok "the server has no credential code" "$(grep -ciE 'oauth|api[_-]?key|token|password' $SRC/setup/mcp_server.py)" "^0$"
  echo "== server: during a review the shell runs in the review copy and the project is read-only (R9)"
  cat > $T/bin/board <<EOB
#!/bin/sh
case "\$1" in
  prompt) echo "worker agent";;
  review-status) if [ -e $T/reviewing ]; then echo "REVIEWING A: TA1. Your shell runs in a review copy"; else echo "not reviewing"; fi;;
  review-shell) if [ -e $T/ended ]; then echo "REFUSED: you are not reviewing anything"; exit 1; fi; echo "REVIEW-SHELL \$*";;
  pass) rm -f $T/reviewing; echo "PASSED";;
  *) echo "BOARD \$*";;
esac
EOB
  echo keep > $T/proj/r.txt; touch $T/reviewing
  out=$(D "[$INIT, $(call 20 shell '{"command":"echo IN-PROJECT > rv.txt"}')]")
  ok "while reviewing, the shell goes to board review-shell" "$out" "REVIEW-SHELL review-shell --timeout 120 -- echo IN-PROJECT > rv.txt"
  ok "... and nothing ran in the project" "$(ls $T/proj/rv.txt 2>&1)" "No such file"
  out=$(D "[$INIT, $(call 21 shell '{"command":"--help"}')]")
  ok "... a command that looks like an option is still the command" "$out" "REVIEW-SHELL review-shell --timeout 120 -- --help"
  out=$(D "[$INIT, $(call 22 write_file '{"path":"r.txt","content":"HACK"}')]")
  ok "write_file is refused while reviewing" "$out" "you are reviewing A"
  ok "... and the file is unchanged" "$(cat $T/proj/r.txt)" "^keep$"
  out=$(D "[$INIT, $(call 23 edit_file '{"path":"r.txt","old":"keep","new":"HACK"}')]")
  ok "edit_file is refused while reviewing" "$out" "read-only for you until you pass or fail"
  ok "... and the file is unchanged" "$(cat $T/proj/r.txt)" "^keep$"
  ok "read_file still works" "$(D "[$INIT, $(call 24 read_file '{"path":"r.txt"}')]")" "keep"
  out=$(D "[$INIT, $(call 25 shell '{"command":"true"}'), $(call 26 board '{"args":"pass A --close"}'), $(call 27 shell '{"command":"echo NORMAL > rv2.txt; echo NORMAL"}')]")
  ok "after pass the shell is the normal shell again (same session)" "$(cat $T/proj/rv2.txt 2>&1)" "^NORMAL$"
  touch $T/reviewing $T/ended
  out=$(D "[$INIT, $(call 28 shell '{"command":"echo AFTER-SWEEP"}')]")
  ok "a review the board already ended: the normal shell" "$out" "AFTER-SWEEP"
  no "... without a refusal shown" "$out" "REFUSED"
  rm -f $T/reviewing $T/ended
  out=$(D "[$INIT, $(call 29 write_file '{"path":"r.txt","content":"new"}')]")
  ok "not reviewing: write_file works" "$(cat $T/proj/r.txt)" "^new$"
fi

if want connect; then
  echo "== connect: every session its own agent; a dropped agent holding work comes back as itself"
  PS() { python3 -c "import sys; sys.path.insert(0, '$SRC/setup'); import dmaos_connect as d; $1" 2>&1; }
  ok "free slot first" "$(PS 'print(d.pick_slot(["agent1","agent2"], set(), {}, 9))')" "('agent1', 'free')"
  ok "a live slot is never given twice" "$(PS 'print(d.pick_slot(["agent1","agent2"], {"agent1"}, {}, 9))')" "('agent2', 'free')"
  ok "a dropped agent holding work comes back first" "$(PS 'print(d.pick_slot(["agent1","agent2"], set(), {"agent2": 5.0}, 9))')" "('agent2', 'resume')"
  ok "... the one waiting longest" "$(PS 'print(d.pick_slot(["agent1","agent2"], set(), {"agent1": 9.0, "agent2": 5.0}, 9))')" "('agent2', 'resume')"
  ok "... but never one that is live" "$(PS 'print(d.pick_slot(["agent1","agent2"], {"agent2"}, {"agent2": 5.0}, 9))')" "('agent1', 'free')"
  ok "all live: a new agent with the next number" "$(PS 'print(d.pick_slot(["agent1","agent2"], {"agent1","agent2"}, {}, 9))')" "('agent3', 'new')"
  ok "... filling a gap first" "$(PS 'print(d.pick_slot(["agent1","agent3"], {"agent1","agent3"}, {}, 9))')" "('agent2', 'new')"
  ok "the cap stops new agents" "$(PS 'print(d.pick_slot(["agent1","agent2"], {"agent1","agent2"}, {}, 2))')" "(None, 'full')"
  ok "a chosen agent that is free" "$(PS 'print(d.pick_slot(["agent1","agent2"], set(), {}, 9, want="agent2"))')" "('agent2', 'chosen')"
  ok "a chosen agent that is live is refused" "$(PS 'print(d.pick_slot(["agent1","agent2"], {"agent2"}, {}, 9, want="agent2"))')" "(None, 'busy')"
  ok "the label of a user" "$(PS 'print(d.label("agent7"))')" "^A7$"

  # a throwaway board, project and run folder; the real agent1/agent2 users are only dropped to
  C=$T/c; rm -rf $C; mkdir -p $C/proj $C/db $C/out $C/run $C/etc $C/bin
  chmod 777 $C; chgrp dmaos $C/proj 2>/dev/null; setpriv --regid dmaos --clear-groups -- chmod 2777 $C/proj 2>/dev/null || chmod 777 $C/proj   # like a real project: group dmaos, setgid (as group dmaos: no CAP_FSETID)
  printf '#!/bin/sh\nif [ "$1" = prompt ]; then echo "worker agent called $(id -un)"; exit 0; fi\necho "BOARD $*"\n' > $C/bin/board
  chmod 755 $C/bin $C/bin/board
  cat > $C/board.env <<EOC
PROJECT=$C/proj
CODE=$SRC
BOARD_DB=$C/db/b.db
BOARD_OUT=$C/out
RUN_DIR=$C/run
ID_DIR=$C/etc/ids
LOG=$C/log
AGENTS=agent1 agent2
PROJECTS_CONF=$C/etc/projects
ACTIVE_FILE=$C/etc/active
PROJECTS_DATA=$C/lib/projects
PROJECTS_GIT=$C/gitdata
SWITCH_NOTICE=$C/notice.json
SERVICE_USER=root
MCP_SERVER=$SRC/setup/mcp_server.py
BOARD_CMD=$C/bin/board
EOC
  B="env BOARD_DB=$C/db/b.db BOARD_OUT=$C/out BOARD_ROOT=$C/proj python3 $SRC/board.py"
  $B setting phase work --as owner >/dev/null
  CX() { DMAOS_CONF=$C/board.env DRV_CMD="python3 $SRC/setup/dmaos_connect.py $*" python3 $HERE/mcp_drv.py "[$INIT]" 2>&1; }
  out=$(CX)
  ok "a session gets the first free agent, as that Linux user" "$out" "worker agent called agent1"
  SH() { DMAOS_CONF=$C/board.env DRV_CMD="python3 $SRC/setup/dmaos_connect.py --agent A1" python3 $HERE/mcp_drv.py "[$INIT, $1]" 2>&1; }
  out=$(SH "$(call 2 shell '{"command":"id -un; id -nG; echo x > by-shell.txt"}')")
  ok "the shell runs as the agent's run user, never as the agent (code cannot act as A1 on the board)" "$out" "agent1-run"
  no "... which is not in boardusers (it cannot reach the board socket)" "$out" "boardusers"
  ok "... and is in the project group" "$out" "dmaos"
  ok "files the shell makes are group-writable" "$(stat -c %A $C/proj/by-shell.txt 2>&1)" "^-rw-rw-"
  ok "the agent's edit_file can edit what the shell made" "$(SH "$(call 3 edit_file '{"path":"by-shell.txt","old":"x","new":"y"}')")" "edited by-shell.txt"
  SH "$(call 4 write_file '{"path":"by-agent.txt","content":"a\n"}')" >/dev/null
  SH "$(call 5 shell '{"command":"echo b >> by-agent.txt"}')" >/dev/null
  ok "the shell can edit what write_file made" "$(tr '\n' ' ' < $C/proj/by-agent.txt)" "^a b $"
  out=$(SH "$(call 6 shell '{"command":"sleep 30 & sleep 30","timeout":2}')")
  ok "a shell timeout is reported" "$out" "timed out after 2"
  sleep 1
  ok "... and kills the whole command, background jobs too" "$(pgrep -u agent1-run sleep | wc -l)" "^0$"
  ok "the shell helper ends with the session" "$(pgrep -u agent1-run | wc -l)" "^0$"
  out=$(DMAOS_CONF=$C/board.env DRV_CMD="python3 $SRC/setup/dmaos_connect.py" python3 $HERE/mcp_drv.py "[$INIT]" 2>/dev/null)
  ok "... and stdout carries only the MCP answer" "$out" '^{"jsonrpc"'
  ok "the board heard that A1 joined" "$($B status --as owner --recent 5 2>&1)" "A1 joined"
  # two sessions at once: the first stays open
  ( sleep 4 ) | DMAOS_CONF=$C/board.env python3 $SRC/setup/dmaos_connect.py >/dev/null 2>&1 &
  sleep 1.5
  ok "a second session while the first is open gets another agent" "$(CX)" "worker agent called agent2"
  wait
  $B add "held work" --files h.txt --as owner >/dev/null 2>&1
  $B claim T1 --as A2 >/dev/null 2>&1
  out=$(CX)
  ok "a dropped agent holding work comes back as itself" "$out" "worker agent called agent2"
  ok "... and the board says it came back" "$($B status --as owner --recent 5 2>&1)" "A2 came back"
  ( sleep 4 ) | DMAOS_CONF=$C/board.env python3 $SRC/setup/dmaos_connect.py >/dev/null 2>&1 &
  sleep 1.5
  ok "choosing an agent that is live is refused" "$(CX --agent A2)" "A2 is connected already"
  ok "choosing a free agent works" "$(CX --agent A1)" "worker agent called agent1"
  wait
  out=$(runuser -u nobody -- env DMAOS_CONF=$C/board.env python3 $SRC/setup/dmaos_connect.py </dev/null 2>&1)
  ok "not root: refused" "$out" "dmaos-connect runs as root"
  ok "dmaos-connect has no credential code" "$(grep -ciE 'oauth|api[_-]?key|password' $SRC/setup/dmaos_connect.py)" "^0$"
  $B status --as A1 >/dev/null 2>&1
  CX >/dev/null
  out=$($B status --as A1 2>&1)
  ok "... (A1 still gets its news)" "$out" "BOARD"
  no "agents are not told about joins in their news (no extra tokens)" "$out" "joined\|came back"
  ok "the owner is told in its news" "$($B status --as owner 2>&1)" "joined\|came back"
fi

if want race; then
  echo "== race: two sessions starting at the same moment never get the same agent"
  C=$T/r; rm -rf $C; mkdir -p $C/proj $C/db $C/out $C/run $C/etc $C/bin
  chmod 777 $C $C/proj
  printf '#!/bin/sh\nif [ "$1" = prompt ]; then echo "worker agent called $(id -un)"; exit 0; fi\necho "BOARD $*"\n' > $C/bin/board
  chmod 755 $C/bin $C/bin/board
  cat > $C/board.env <<EOC
PROJECT=$C/proj
CODE=$SRC
BOARD_DB=$C/db/b.db
BOARD_OUT=$C/out
RUN_DIR=$C/run
ID_DIR=$C/etc/ids
LOG=$C/log
AGENTS=agent1 agent2
PROJECTS_CONF=$C/etc/projects
ACTIVE_FILE=$C/etc/active
PROJECTS_DATA=$C/lib/projects
PROJECTS_GIT=$C/gitdata
SWITCH_NOTICE=$C/notice.json
SERVICE_USER=root
MCP_SERVER=$SRC/setup/mcp_server.py
BOARD_CMD=$C/bin/board
EOC
  env BOARD_DB=$C/db/b.db BOARD_OUT=$C/out BOARD_ROOT=$C/proj python3 $SRC/board.py setting phase work --as owner >/dev/null
  for i in $(seq 1 ${RACE_ROUNDS:-3}); do
    rm -f $C/run/sessions/agent*
    ( sleep 10 ) | DMAOS_CONF=$C/board.env python3 $SRC/setup/dmaos_connect.py >/dev/null 2>&1 &
    ( sleep 10 ) | DMAOS_CONF=$C/board.env python3 $SRC/setup/dmaos_connect.py >/dev/null 2>&1 &
    n=0; while [ $n -lt 16 ] && [ "$(ls $C/run/sessions 2>/dev/null | grep -c agent)" -lt 2 ]; do sleep 0.5; n=$((n+1)); done
    ok "round $i: both agents are in use, once each" "$(ls $C/run/sessions | grep agent | tr '\n' ' ')" "^agent1 agent2 $"
    wait
  done
  # The live failure (2026-12-04): Linux frees the slot lock in the middle of the first session's exec, before its
  # command line is filled in; the second session read an empty command line and took agent1 as well. A root
  # process whose command line is not (yet) the MCP server stands in for that instant.
  rm -f $C/run/sessions/agent*
  sleep 30 & sp=$!
  st=$(python3 -c "import sys; print(open('/proc/%s/stat' % sys.argv[1]).read().rsplit(')', 1)[1].split()[19])" $sp)
  printf '%s %s' $sp "$st" > $C/run/sessions/agent1
  out=$( (sleep 2) | DMAOS_CONF=$C/board.env python3 $SRC/setup/dmaos_connect.py 2>&1 >/dev/null)
  ok "a session caught between execs (no MCP command line yet) still holds its agent" "$out" "this session is A2"
  printf '%s %s' $sp 12345 > $C/run/sessions/agent1
  rm -f $C/run/sessions/agent2
  out=$( (sleep 2) | DMAOS_CONF=$C/board.env python3 $SRC/setup/dmaos_connect.py 2>&1 >/dev/null)
  ok "... but a lease whose process started at another time (a reused pid) frees the agent" "$out" "this session is A1"
  kill $sp 2>/dev/null
  wait
fi

if want agentdir; then
  echo "== agent/: the folder a user starts Claude Code in (connects to DMAOS; the PC tools are off)"
  J() { python3 -c "import json,sys; d=json.load(open('$SRC/agent/$1')); print($2)" 2>&1; }
  ok "agent/.mcp.json is valid and names one server, dmaos" "$(J .mcp.json 'sorted(d["mcpServers"])')" "^\['dmaos'\]$"
  ok "... started with docker exec -i into the container" "$(J .mcp.json 'd["mcpServers"]["dmaos"]["command"], d["mcpServers"]["dmaos"]["args"][:2]')" "^docker \['exec', '-i'\]$"
  ok "... running dmaos-connect for a claude session" "$(J .mcp.json 'd["mcpServers"]["dmaos"]["args"][-2:]')" "^\['dmaos-connect', 'claude'\]$"
  for tool in Bash Read Edit Write NotebookEdit Glob Grep; do
    ok "settings deny the PC tool $tool" "$(J .claude/settings.json '"'$tool'" in d["permissions"]["deny"]')" "^True$"
  done
  ok "settings name only tools Claude Code has (no MultiEdit, no LS: it warns)" "$(J .claude/settings.json 'sorted(set(d["permissions"]["deny"]) & {"MultiEdit", "LS"})')" "^\[\]$"
  ok "settings allow only the dmaos tools" "$(J .claude/settings.json 'd["permissions"]["allow"]')" "^\['mcp__dmaos__\*'\]$"
  ok "settings enable the dmaos server of this folder" "$(J .claude/settings.json 'd["enabledMcpjsonServers"]')" "^\['dmaos'\]$"
  ok "no paths and no credentials in agent/" "$(cat $SRC/agent/.mcp.json $SRC/agent/.claude/settings.json | grep -ciE '/workspace|/home|c:\\\\|oauth|api[_-]?key|token|password')" "^0$"
fi

if want install; then
  echo "== install: setup.sh puts dmaos-connect (root only) and the MCP server (readable by agents) in place"
  S=$(cat $SRC/setup/setup.sh)
  ok "the code copy includes both new files" "$(sed -n '/^stage_code()/,/^}/p' $SRC/setup/setup.sh)" "dmaos_connect.py.*mcp_server.py\|mcp_server.py.*dmaos_connect.py"
  ok "dmaos-connect is installed to /usr/local/sbin (from the installed, root-owned copy, not SRC again)" "$S" 'cp "$CODE/setup/dmaos_connect.py" "$CONNECT"'
  ok "... root only (0700)" "$S" 'chmod 0700 "$CONNECT"'
  ok "the MCP server is installed for agents to run (0644)" "$S" 'chmod 0644 "$MCPSERVER"'
  ok "install runs it" "$(grep -n 'install_client; ' $SRC/setup/setup.sh)" "install_connect"
  ok "update refreshes it too" "$(sed -n '/remember the source folder/,+4p' $SRC/setup/setup.sh)" "install_connect"
  ok "dmaos-connect finds the board code from the config, not a fixed path" "$(PS2=$(python3 -c "import sys; sys.path.insert(0, '$SRC/setup'); import dmaos_connect as d; print(d.code_dir('$T/c/board.env'))" 2>&1); echo "$PS2")" "^$SRC$"
fi

echo "$FAILS failed"
[ $FAILS = 0 ]
