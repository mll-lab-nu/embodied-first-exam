# The `sim` sidecar's image (environment/docker-compose.yaml builds it): its base image, this directory at /srv, and at
# their paths under /srv the files it shares with other tasks, from pinned files-only images (images/<name>/
# FILES.json, scripts/files_image.py). .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:dexjoco-0.1.2
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:dexjoco-files-0.7.0@sha256:ee793c1cdab95349306ce1a1bbea7cc8516098696f107edf56d27f5f2efb58cf \
     /sim/finalize.sh \
     /privileged/environment/rcb_dexjoco.py \
     /sim/server.py \
     /sim/video.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.10.0@sha256:729d52ec0c9f582e19884fe65c954356951c9e9d33ac8cb7aed4a67cbf2c4e5d \
     /rcb1.py \
     /rcb_limited.py \
     /run.sh \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.10.0@sha256:729d52ec0c9f582e19884fe65c954356951c9e9d33ac8cb7aed4a67cbf2c4e5d /agent_end/rcb_agent_end.py /srv/rcb_agent_end.py
