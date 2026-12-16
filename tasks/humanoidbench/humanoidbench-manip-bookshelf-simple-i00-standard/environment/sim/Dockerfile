# The `sim` sidecar's image (environment/docker-compose.yaml builds it): its base image, this directory at /srv, and at
# their paths under /srv the files it shares with other tasks, from pinned files-only images (images/<name>/
# FILES.json, scripts/files_image.py). .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:humanoidbench-0.2.0
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.13.0@sha256:444dc1dfb5df97fc0a4aa02df90f82e7c1322da229f39007fc755ff789c5ba2d /rcb1.py /srv/rcb1.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.13.0@sha256:444dc1dfb5df97fc0a4aa02df90f82e7c1322da229f39007fc755ff789c5ba2d /blind.py /srv/blind.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.13.0@sha256:444dc1dfb5df97fc0a4aa02df90f82e7c1322da229f39007fc755ff789c5ba2d /blind_names.json /srv/blind_names.json
COPY --from=ghcr.io/mll-lab-nu/efe:humanoidbench-files-0.8.0@sha256:a449da2632e5ae3f41f164f7572a41f5422e8e37a5a300fae3c75010a584637a \
     /privileged/environment/rcb_hb.py \
     /privileged/tests/rcb_rewards.py \
     /sim/server.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.13.0@sha256:444dc1dfb5df97fc0a4aa02df90f82e7c1322da229f39007fc755ff789c5ba2d /sidecar/rcb_service.py /srv/rcb_service.py
