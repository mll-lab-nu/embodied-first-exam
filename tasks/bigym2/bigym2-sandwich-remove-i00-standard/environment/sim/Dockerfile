# The `sim` sidecar's image (environment/docker-compose.yaml builds it): its base image, this directory at /srv, and at
# their paths under /srv the files it shares with other tasks, from pinned files-only images (images/<name>/
# FILES.json, scripts/files_image.py). .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:bigym2-0.1.1
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.13.0@sha256:444dc1dfb5df97fc0a4aa02df90f82e7c1322da229f39007fc755ff789c5ba2d /rcb1.py /srv/rcb1.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.13.0@sha256:444dc1dfb5df97fc0a4aa02df90f82e7c1322da229f39007fc755ff789c5ba2d /blind.py /srv/blind.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.13.0@sha256:444dc1dfb5df97fc0a4aa02df90f82e7c1322da229f39007fc755ff789c5ba2d /blind_names.json /srv/blind_names.json
COPY --from=ghcr.io/mll-lab-nu/efe:bigym2-files-0.10.0@sha256:adef9b4fae72d3d4c8d5fc844cd120bb7f3b0d60cba085bb19730f4707143962 \
     /privileged/environment/rcb_bigym2.py \
     /sim/server.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.13.0@sha256:444dc1dfb5df97fc0a4aa02df90f82e7c1322da229f39007fc755ff789c5ba2d /sidecar/rcb_service.py /srv/rcb_service.py
