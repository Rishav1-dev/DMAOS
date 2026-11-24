#!/bin/sh
# Run once inside the Docker container (and again if the container is ever rebuilt):
#   sh /workspace/oportunity-finder/DMAOS-staging/DMAOS/install.sh
# It installs nothing from the internet. It only makes the "board" command available.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
chmod +x "$DIR/board.py"
ln -sf "$DIR/board.py" /usr/local/bin/board
mkdir -p /var/lib/board
echo "board is ready. Try:  board status"
