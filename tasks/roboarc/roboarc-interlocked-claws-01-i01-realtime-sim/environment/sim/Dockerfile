# The `sim` sidecar's image (environment/docker-compose.yaml builds it): its base image, this directory at /srv, and at
# their paths under /srv the files it shares with other tasks, from pinned files-only images (images/<name>/
# FILES.json, scripts/files_image.py). .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:roboarc-yam-claws-0.1.0
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:roboarc-files-0.9.0@sha256:8cf0d4497abe83771cb5ebd5547c3ac5ed8ea55e5fa92888f3d01cd808e7ff4b \
     /nyx_direct.py \
     /rcb_topogym.py \
     /render_bridge.py \
     /realtime/sim/server.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.10.0@sha256:729d52ec0c9f582e19884fe65c954356951c9e9d33ac8cb7aed4a67cbf2c4e5d \
     /rcb1.py \
     /realtime/rcb_realtime.py \
     /practice/rcb_practice.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.10.0@sha256:729d52ec0c9f582e19884fe65c954356951c9e9d33ac8cb7aed4a67cbf2c4e5d /sidecar/rcb_service.py /srv/rcb_service.py
