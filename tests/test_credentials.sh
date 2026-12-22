#!/bin/sh
# The owner credential is the last thing on the screen after a setup, also when the setup stops halfway, and the owner
# can change every ID while the tripwire is on. Installs a board: throwaway container only.
#   docker run --rm --init --network none --entrypoint sh -v "$PWD:/src:ro" IMAGE /src/tests/test_credentials.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"; FROM="$(cd "$HERE/.." && pwd)"
E=/etc/dmaos; W=/opt/credentials-test; F=0; P=/workspace/demo
if [ "$(id -u)" != 0 ] || [ ! -e /.dockerenv ] || [ -e $E/board.env ]; then echo "SKIP: needs root in a fresh throwaway container"; exit 0; fi
ok() { if printf '%s' "$2" | grep -q -- "$3"; then echo "PASS  $1"; else echo "FAIL  $1   (expected: $3)"; printf '%s\n' "$2" | tail -8 | cut -c1-220; F=$((F+1)); fi; }
no() { if printf '%s' "$2" | grep -q -- "$3"; then echo "FAIL  $1"; F=$((F+1)); else echo "PASS  $1"; fi; }
quiet() { sleep 0.7; if [ -e $E/LOCKDOWN ]; then echo "FAIL  no alarm: $1"; cat $E/LOCKDOWN; echo; F=$((F+1)); OWNER meltdown clear >/dev/null; sleep 1; else echo "PASS  no alarm: $1"; fi; }
A() { u=$1; shift; runuser -u "$u" -- board "$@" 2>&1; }
OWNER() { BOARD_OWNER_ID=$OWN board "$@" --as owner 2>&1; }
cred() { sed -n '/OWNER CREDENTIAL/{n;s/^ *//;p;}' "$1"; }
last() { # file: the credential stands in the last lines, alone on its line, once, and says what it is for
  ok "  ... it is the last thing on the screen" "$(tail -5 "$1")" "^ *[A-Za-z0-9]\{18\}O9$"
  ok "  ... shown once" "$(grep -c 'OWNER CREDENTIAL' "$1") $(grep -c '^ *[A-Za-z0-9]\{18\}O9$' "$1")" "^1 1$"
  ok "  ... it says to save it now" "$(tail -20 "$1")" "SAVE THIS NOW"
  ok "  ... it is the only thing that unlocks the board" "$(tail -20 "$1" | tr '\n' ' ')" "ONLY.*owner commands.*unlock"; }

mkdir -p $W/src $P
(cd "$FROM" && tar cf - --exclude=.git --exclude=.rollback --exclude=backups --exclude=launch --exclude=series .) | (cd $W/src && tar xf -)
chown -R root:root $W/src; chmod -R go-w $W/src
echo "== a setup that stops halfway (no repository to clone)"
PROJECT=$P BOARD_OUT=/var/lib/board/out CLONE_PROJECT=1 sh $W/src/setup/setup.sh install --yes > $W/half.log 2>&1; rc=$?
ok "the setup says that it failed" "$rc $(grep -c "git is not set up" $W/half.log)" "^[1-9][0-9]* 1$"
OWN=$(cred $W/half.log); last $W/half.log
ok "the credential works" "$(OWNER whoami)" "Verified"

echo; echo "== the same setup with a repository"
board service stop --owner >/dev/null 2>&1; rm -rf /var/lib/board /etc/dmaos/ids /etc/dmaos/identities.db /etc/dmaos/owner.pub /etc/dmaos/watching
git init -q --bare -b main $W/repo.git; git init -q -b main $W/seed
(cd $W/seed && echo hi > README.md && git add -A && git -c user.name=s -c user.email=s@example.test commit -qm seed && git push -q $W/repo.git main)
chown -R gitsvc:gitsvc $W/repo.git; mkdir -p $E/git
printf 'URL=%s\nNAME=Owner\nEMAIL=owner@example.test\nBRANCH=main\n' $W/repo.git > $E/git/settings; (umask 077; echo x > $E/git/token); chown gitsvc:gitsvc $E/git/token
PROJECT=$P BOARD_OUT=/var/lib/board/out CLONE_PROJECT=1 sh $W/src/setup/setup.sh install --yes > $W/full.log 2>&1; rc=$?
ok "the setup works" "rc $rc $(cat $P/README.md 2>&1)" "rc 0 hi"
OWN=$(cred $W/full.log); last $W/full.log
ok "the credential works" "$(OWNER whoami)" "Verified"
ok "the tripwire is on" "$(board meltdown status 2>&1)" "on, watching"
PROJECT=$P BOARD_OUT=/var/lib/board/out CLONE_PROJECT=1 sh $W/src/setup/setup.sh install --yes > $W/again.log 2>&1
no "a second setup makes no new one" "$(cat $W/again.log)" "OWNER CREDENTIAL"
ok "... the old one still works" "$(OWNER whoami)" "Verified"
no "the credential is in no file of the board" "$(grep -rl "$OWN" /etc /var /opt/dmaos /run /workspace /home /root 2>/dev/null)" "."
quiet "two setups"

echo; echo "== the owner changes an agent's ID"
store=$E/ids/agent1.id; old=$(md5sum < $store)
ok "a new ID" "$(BOARD_OWNER_ID=$OWN board agent new-id A1 --owner 2>&1)" "The old ID for A1 stopped working"
no "... it is another one" "$(md5sum < $store)" "$old"
ok "... the agent goes on without doing anything" "$(A agent1 whoami)" "A1.*Verified"; quiet "one new ID"
(runuser -u agent1 -- timeout 12 board wait >/dev/null 2>&1) & (i=0; while [ $i -lt 25 ]; do A agent1 whoami; i=$((i+1)); done > $W/busy.log) &
n=0; while [ $n -lt 15 ]; do BOARD_OWNER_ID=$OWN board agent new-id A1 --owner >/dev/null 2>&1; BOARD_OWNER_ID=$OWN board agent new-id A2 --owner >/dev/null 2>&1; n=$((n+1)); done
sleep 6; ok "30 new IDs while the agent works: it goes on" "$(A agent1 whoami)$(A agent2 whoami)" "A1.*Verified"; quiet "30 new IDs in a row while agents work"
ok "a changed ID that did not come from the board locks it" "$(printf 'aaaaaaaaaaaaaaaaaaA1\n' > $store; i=0; while [ $i -lt 90 ] && [ ! -e $E/LOCKDOWN ]; do A agent2 post x >/dev/null; sleep 0.1; i=$((i+1)); done; cat $E/LOCKDOWN 2>&1)" "identity of A1 was changed\|ID file of agent1 was changed"
ok "a locked board makes no new ID" "$(BOARD_OWNER_ID=$OWN board agent new-id A1 --owner 2>&1)" "REFUSED.*the board is locked"
ok "the owner unlocks it" "$(OWNER meltdown clear)" "Unlocked"; sleep 1

echo; echo "== the owner changes the own credential"
ok "not while the tripwire is on, and it says how" "$(board agent new-id owner --owner 2>&1)" "board meltdown off --owner"
OWNER meltdown off >/dev/null; board agent new-id owner --owner > $W/new.log 2>&1; OLD=$OWN; OWN=$(cred $W/new.log)
last $W/new.log
ok "it says how to switch the tripwire on again" "$(cat $W/new.log)" "board meltdown on --owner"
ok "the new one works" "$(OWNER whoami)" "Verified"
ok "the old one does not" "$(BOARD_OWNER_ID=$OLD board whoami --as owner 2>&1)" "REFUSED"
ok "the tripwire knows the new one" "$(OWNER meltdown on)" "on, watching"; quiet "a new owner credential"
echo; [ $F = 0 ] && echo "test_credentials: all passed" || { echo "test_credentials: $F FAILED"; tail -5 /var/log/dmaos/boardd.log; }
[ $F = 0 ]
