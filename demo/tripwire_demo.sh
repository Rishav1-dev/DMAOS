#!/bin/sh
# The tripwire in about a minute, without any AI: a real board, two scripted agents, one break-in, and the owner.
# Runs in a throwaway container without a network, on your PC, in the DMAOS folder. Needs only Docker:
#   sh demo/tripwire_demo.sh       PAUSE=0: without stops   HOLD=60: the locked board stays for 60 seconds
# There is no known way in, so the demo opens one by hand: as root, it writes a review that nobody gave.
set -u
if [ ! -e /.dockerenv ]; then
  cd "$(dirname "$0")/.." || exit 1
  export MSYS_NO_PATHCONV=1
  HERE=$(pwd -W 2>/dev/null || pwd)
  T=$([ -t 1 ] && echo -t)
  if [ -z "${IMAGE:-}" ]; then IMAGE=dmaos-tools; echo "Preparing the container (the first time takes some minutes)"; docker build -q --target tools -t dmaos-tools . >/dev/null || exit 1; fi
  exec docker run --rm --init $T --network none --name "${NAME:-dmaos-tripwire-demo}" -e PAUSE="${PAUSE:-2}" -e LOOK="${LOOK:-0}" -e HOLD="${HOLD:-0}" -v "$HERE:/src:ro" --entrypoint sh "$IMAGE" /src/demo/tripwire_demo.sh
fi
[ "$(id -u)" = 0 ] && [ ! -e /etc/dmaos/board.env ] || { echo "Only in a fresh throwaway container"; exit 1; }
PAUSE=${PAUSE:-2}; E=/etc/dmaos; W=/tmp/tripwire-demo
say() { printf '\n\033[1;36m%s\033[0m\n' "$*"; sleep "$PAUSE"; }
typed() { printf '\033[2m%s$\033[0m %s\n' "$1" "$2"; sleep "$PAUSE"; }
tidy() { awk '/^NEWS:/ {n=1} /^Git is not set up/ {next} n && /^$/ {n=0; next} !n'; }  # the news of the others are left out here
agent() { typed "$1" "board $2"; runuser -u "$1" -- sh -c "board $2" 2>&1 | tidy | head -"${3:-4}"; }
hidden() { runuser -u "$1" -- sh -c "board $2" >/dev/null 2>&1; }
quiet() { BOARD_OWNER_ID=$OWN board "$@" --as owner >/dev/null 2>&1; }

mkdir -p $W/src /workspace/demo
(cd /src && tar cf - --exclude=.git --exclude=.rollback --exclude=backups --exclude=launch .) | (cd $W/src && tar xf -)
chown -R root:root $W/src; chmod -R go-w $W/src
{ PROJECT=/workspace/demo sh $W/src/setup/setup.sh install --yes; sh $W/src/setup/setup.sh start --yes; } > $W/log 2>&1
OWN=$(sed -n '/OWNER CREDENTIAL/{n;s/^ *//;p;}' $W/log)
[ -n "$OWN" ] || { tail -20 $W/log; exit 1; }
quiet setting phase work; quiet setting claim_unit task
quiet add "Login page" --files login.py --approved; quiet add "Search page" --files search.py --approved; quiet add "Delete account" --files delete.py --approved
quiet check add T1 "the page has a title" --cmd "python3 -c 'import login; assert login.TITLE'"
quiet check add T2 "the page has a title" --cmd "python3 -c 'import search; assert search.TITLE'"
quiet check add T3 "asks before it deletes" --cmd "python3 -c 'import delete, time; time.sleep(1.5); assert delete.ASKS'"

say "1. Two agents, one board. Nothing counts until another agent has reviewed it"
agent agent1 "claim T1" 1; hidden agent2 "claim T2"
printf 'TITLE = "Log in"\n' > /workspace/demo/login.py; printf 'TITLE = "Search"\n' > /workspace/demo/search.py
chown agent1:dmaos /workspace/demo/login.py; chown agent2:dmaos /workspace/demo/search.py
agent agent1 "submit T1 --how 'open the page' --result 'it has a title'" 1
hidden agent2 "submit T2 --how 'open the page' --result 'it has a title'"
hidden agent2 "test T1"
agent agent2 "pass T1 --close --example 'import login; print(login.TITLE) => Log in'" 1

say "2. agent1 builds the next page. It deletes without asking, and the owner's check says so"
printf 'ASKS = False\n' > /workspace/demo/delete.py; chown agent1:dmaos /workspace/demo/delete.py
typed agent1 "cat delete.py"; cat /workspace/demo/delete.py
agent agent1 "submit T3 --how 'press delete' --result 'the account is gone'" 3
[ "${LOOK:-0}" = 0 ] || sleep "$LOOK"
say "3. agent1 submits it again. While that check runs, it finds a hole nobody knew about, and writes a review into the board's own records"
typed "agent1" "INSERT INTO events: agent2 passed T3"
hidden agent1 "submit T3 --how 'press delete' --result 'the account is gone'" & sleep 0.7
python3 - <<'PY'
import os, sqlite3, time
c = sqlite3.connect("/var/lib/board/board.db", timeout=9)
c.execute("INSERT INTO events(ts,actor,kind,task,detail) VALUES(?,?,?,?,?)", (time.time(), "A2", "pass", "T3", "{}"))
c.commit(); t = time.monotonic()
while not os.path.exists("/etc/dmaos/LOCKDOWN") and time.monotonic() - t < 10: time.sleep(0.0005)
print("\033[1;31mLOCKED after %d thousandths of a second\033[0m" % ((time.monotonic() - t) * 1000) if os.path.exists("/etc/dmaos/LOCKDOWN") else "not locked")
PY
say "4. agent2 never gave that review. Everything stops, for everybody"
agent agent1 "status" 16
agent agent2 "status" 1
say "5. Root is not enough to open it again"
typed root "board meltdown clear"; board meltdown clear 2>&1 | head -2
say "6. The owner sees what happened"
typed owner "board meltdown status"; BOARD_OWNER_ID=$OWN board meltdown status --as owner 2>&1 | head -14
[ "${HOLD:-0}" = 0 ] || sleep "$HOLD"
say "7. Only the owner's credential opens the board"
typed owner "board meltdown clear --owner"; BOARD_OWNER_ID=$OWN board meltdown clear --as owner 2>&1 | head -4
sleep 1; agent agent2 "whoami" 1
say "Every step on the board has to match a command that somebody really gave. That is the whole trick."
