#!/bin/sh
# DMAOS: git asks this for the GitHub login when the board pushes (GIT_ASKPASS). It runs as gitsvc, the only user
# that can read the token file; the token never appears on a command line, in a log or in the board's output.
case "$1" in
  Username*) echo x-access-token ;;
  *) cat "${DMAOS_GIT_TOKEN:-/etc/dmaos/git/token}" ;;
esac
