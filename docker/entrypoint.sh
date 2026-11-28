#!/bin/sh
# entrypoint.sh - what the dmaos container runs at every start.  MIT License (see LICENSE).
#
# Not set up yet: say the one command to run, then wait.
# Set up: install the board code from the image (a refresh, or a full reinstall when the container was recreated:
# users, code and links live in the image, everything else in the volumes), start the board service, then wait.
set -u
CONFDIR=${DMAOS_CONFDIR:-/etc/dmaos}
SRC=${DMAOS_SRC:-/opt/dmaos-src}
SETUP="$SRC/setup/setup.sh"

if [ ! -f "$CONFDIR/board.env" ]; then
  echo "dmaos: not set up yet. Run once:  docker compose exec -it dmaos dmaos-setup"
else
  CODE=$(sed -n 's/^CODE=//p' "$CONFDIR/board.env")
  AGENTS=$(sed -n 's/^AGENTS=//p' "$CONFDIR/board.env")
  export AGENTS  # every agent it had, also the ones that joined later
  if [ -n "$CODE" ] && [ -d "$CODE" ]; then
    echo "dmaos: installing the board code from the image"
    sh "$SETUP" update --yes </dev/null
  else
    echo "dmaos: new container: reinstalling from the volumes (git settings, IDs and the board are kept)"
    sh "$SETUP" install --yes </dev/null
  fi
  sh "$SETUP" start --yes </dev/null
fi

[ "${DMAOS_ENTRY_WAIT:-1}" = 0 ] && exit 0
exec tail -f /dev/null
