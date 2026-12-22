#!/bin/sh
# dmaos-setup - the owner's side of DMAOS, run on the PC in the DMAOS folder:  docker compose run --rm setup [COMMAND]
#
#   (nothing)       the first setup: repository, your git name and email, the push token (hidden), then the agents, their
#                   IDs and, at the very end, your owner credential. Shown ONCE: keep it.
#   token           the repository's address or the token again (Enter keeps what is saved)
#   project NAME    one more project, with its own repository and token
#   unlock          after a meltdown: the board and the pushes run again
#   meltdown on|off|status     the tripwire's switch
#   owner-id        a new owner credential (the old one stops working at once)
#
# This container lives only for that one command. It is the only one that can write the token, the switch and the owner's
# key; the board, where the agents are, cannot reach any of them. DMAOS never asks for your AI sign-in.
set -eu
CODE=${DMAOS_CODE:-/opt/dmaos}
export PYTHONDONTWRITEBYTECODE=1
case "${1:-}" in
  "")       exec sh "$CODE/setup/setup.sh" install --yes ;;
  token)    exec sh "$CODE/setup/setup.sh" git-setup --yes ;;
  project)  [ $# -ge 2 ] || { echo "usage: docker compose run --rm setup project NAME" >&2; exit 2; }
            shift; exec python3 "$CODE/setup/projects.py" add "$@" --yes ;;
  owner-id) exec sh "$CODE/setup/setup.sh" regen owner --yes ;;
  unlock)   exec python3 "$CODE/setup/meltdown.py" clear ;;
  meltdown) shift; exec python3 "$CODE/setup/meltdown.py" "${1:-status}" ;;
  *)        sed -n '4,11p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
