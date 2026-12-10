# The `sim` sidecar's image (environment/docker-compose.yaml builds it): its base image, this directory at /srv, and at
# their paths under /srv the files it shares with other tasks, from pinned files-only images (images/<name>/
# FILES.json, scripts/files_image.py). .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:libero-max-0.1.1
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:libero-max-files-0.7.0@sha256:d86ed6487b22d8a3ee255667a7bf9fb53accbf916cc81db2a62c88261269c6b8 \
     /sim/finalize.sh \
     /privileged/environment/lmx_tool.py \
     /sim/server.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.10.0@sha256:729d52ec0c9f582e19884fe65c954356951c9e9d33ac8cb7aed4a67cbf2c4e5d /sidecar/rcb_service.py /srv/rcb_service.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.10.0@sha256:729d52ec0c9f582e19884fe65c954356951c9e9d33ac8cb7aed4a67cbf2c4e5d /rcb1.py /srv/rcb1.py
