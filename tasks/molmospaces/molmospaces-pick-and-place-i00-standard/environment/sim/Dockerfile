# The `sim` sidecar's image (environment/docker-compose.yaml builds it): its base image, this directory at /srv, and at
# their paths under /srv the files it shares with other tasks, from pinned files-only images (images/<name>/
# FILES.json, scripts/files_image.py). .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:molmospaces-0.2.5
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:molmospaces-files-0.9.0@sha256:1d5daac819792fac7af692770b155e5882f759faf62aaedb3a80498d46c931a7 \
     /sim/finalize.sh \
     /privileged/environment/rcb_molmospaces.py \
     /sim/server.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.13.0@sha256:444dc1dfb5df97fc0a4aa02df90f82e7c1322da229f39007fc755ff789c5ba2d \
     /rcb1.py \
     /blind.py \
     /blind_names.json \
     /rcb_limited.py \
     /run.sh \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.13.0@sha256:444dc1dfb5df97fc0a4aa02df90f82e7c1322da229f39007fc755ff789c5ba2d /agent_end/rcb_agent_end.py /srv/rcb_agent_end.py
