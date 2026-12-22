#!/bin/sh
# dmaos-setup - run once after the first `docker compose up -d`:  docker compose exec -it dmaos dmaos-setup
#   1. setup.sh install: git first (repository URL, your git name and email, a push token typed hidden), then the
#      agent users, IDs, the board service and the dashboard.
#   2. setup.sh project-clone: the agents' shared project folder becomes a clone of your repository.
#   3. Your owner credential, shown ONCE, at the very end: keep it.
# DMAOS never asks for your AI sign-in: you sign in to Claude Code yourself on your PC.
set -eu
SRC=${DMAOS_SRC:-/opt/dmaos-src}
mkdir -p "${PROJECT:-/workspace/project}" "${BOARD_OUT:-/var/lib/board/out}"
CLONE_PROJECT=1 sh "$SRC/setup/setup.sh" install --yes
