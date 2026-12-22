#!/bin/sh
# entrypoint.sh - what the board's container runs at every start.  MIT License (see LICENSE).
#
# Users and code are in the image and the container is read-only: there is nothing to install. Not set up yet: say the one
# command to run, and wait for it. Set up: start the board service, then wait.
set -u
READY=${DMAOS_CONFDIR:-/etc/dmaos}/ready          # the setup container's last step
SETUP=${DMAOS_SETUP:-/opt/dmaos/setup/setup.sh}

if [ ! -f "$READY" ]; then
  [ ! -f /var/lib/dmaos-state/board.env ] || echo "dmaos: this version keeps the token and your switch outside the board. Your board moves over with the command below."
  echo "dmaos: not set up yet. Run once, in the DMAOS folder:  docker compose run --rm setup"
  while [ ! -f "$READY" ]; do [ "${DMAOS_ENTRY_WAIT:-1}" = 0 ] && exit 0; sleep 1; done
fi
sh "$SETUP" start --yes </dev/null

[ "${DMAOS_ENTRY_WAIT:-1}" = 0 ] && exit 0
exec tail -f /dev/null
