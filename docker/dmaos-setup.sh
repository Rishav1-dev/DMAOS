#!/bin/sh
# dmaos-setup - run once after the first `docker compose up -d`:  docker compose exec -it dmaos dmaos-setup
#   1. setup.sh install: git first (repository URL, your git name and email, a push token typed hidden), then the
#      agent users, IDs, the board service and the dashboard. Your owner credential is shown ONCE: keep it.
#   2. setup.sh project-clone: the agents' shared project folder becomes a clone of your repository.
# DMAOS never asks for your AI sign-in: you sign in to Claude Code yourself on your PC.
set -eu
SRC=${DMAOS_SRC:-/opt/dmaos-src}
mkdir -p "${PROJECT:-/workspace/project}" "${BOARD_OUT:-/var/lib/board/out}"
sh "$SRC/setup/setup.sh" install --yes
sh "$SRC/setup/setup.sh" project-clone --yes
echo
echo "Done. Start agents on your PC: copy the agent folder (board agent add help), then run claude there."
