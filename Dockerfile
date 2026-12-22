# DMAOS image, used by all its containers: the board, the push container, the dashboard and the one-time setup.
# Built by compose.yaml.
FROM debian:bookworm-slim AS tools

# The board's tools, plus Node for JavaScript projects. More with: DMAOS_EXTRA_PACKAGES="build-essential ..."
ARG EXTRA_PACKAGES=""
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 git ca-certificates procps passwd util-linux universal-ctags nodejs npm $EXTRA_PACKAGES \
 && rm -rf /var/lib/apt/lists/*

FROM tools
# The users and the board code (only what runs the board: see .dockerignore) become part of the image. The containers run
# read-only, so not even root in them can change the code; an update is a new image.
COPY --chmod=0755 docker/entrypoint.sh /usr/local/sbin/dmaos-entrypoint
COPY --chmod=0755 docker/dmaos-setup.sh /usr/local/sbin/dmaos-setup
RUN --mount=type=bind,target=/src sh /src/setup/setup.sh image

WORKDIR /workspace
ENTRYPOINT ["/usr/local/sbin/dmaos-entrypoint"]
