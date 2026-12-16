# The `sim` sidecar's image (environment/docker-compose.yaml builds it): its base image, this directory at /srv, and at
# their paths under /srv the files it shares with other tasks, from pinned files-only images (images/<name>/
# FILES.json, scripts/files_image.py). .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:roboarc-0.2.0
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:roboarc-files-0.11.0@sha256:e77641898661e10864ea72f4a5c2391adc2463ff00eb34dba57932960c7d2a4e \
     /standard/sim/finalize.sh \
     /nyx_direct.py \
     /rcb_topogym.py \
     /render_bridge.py \
     /standard/sim/replay.py \
     /sim/run.sh \
     /standard/sim/server.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.14.0@sha256:4b75224256b20d076e8d8ae6db886d860a5c9145171cd88a93301e3dfededc81 \
     /rcb1.py \
     /blind.py \
     /blind_names.json \
     /operations/rcb_limited.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.14.0@sha256:4b75224256b20d076e8d8ae6db886d860a5c9145171cd88a93301e3dfededc81 /agent_end/rcb_agent_end.py /srv/rcb_agent_end.py
