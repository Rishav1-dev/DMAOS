# DMAOS image: the board, its service and the agents' workspace tools. Built by compose.yaml.
FROM debian:bookworm-slim

# The board's tools, plus Node for JavaScript projects. More with: DMAOS_EXTRA_PACKAGES="build-essential ..."
ARG EXTRA_PACKAGES=""
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 git ca-certificates procps passwd util-linux universal-ctags nodejs npm $EXTRA_PACKAGES \
 && rm -rf /var/lib/apt/lists/*

# The board code (only what runs the board: see .dockerignore). Root only, so agents cannot read it.
COPY . /opt/dmaos-src
COPY docker/entrypoint.sh /usr/local/sbin/dmaos-entrypoint
COPY docker/dmaos-setup.sh /usr/local/sbin/dmaos-setup
RUN chmod -R go-rwx /opt/dmaos-src \
 && chmod 0700 /usr/local/sbin/dmaos-entrypoint /usr/local/sbin/dmaos-setup \
 && mkdir -p /workspace/project

WORKDIR /workspace
ENTRYPOINT ["/usr/local/sbin/dmaos-entrypoint"]
