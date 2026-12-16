# The `sim` sidecar's image (environment/docker-compose.yaml builds it): its base image, this directory at /srv, and at
# their paths under /srv the files it shares with other tasks, from pinned files-only images (images/<name>/
# FILES.json, scripts/files_image.py). .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:ese-0.5.7
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:ese-files-0.10.0@sha256:6e1ad3cc97b4fd903e5e1b0a99feaa37c3c702b28e07cc99337e80f62a63434b \
     /standard/candidate_identity.py \
     /standard/picture_delivery.py \
     /standard/rcb_ese.py \
     /standard/replay.py \
     /standard/server.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.15.0@sha256:0c83bc5ffd4a6c4b9d94a2e3692847681763147c4c504810062aefd8bfcf5be3 /sidecar/rcb_service.py /srv/rcb_service.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.15.0@sha256:0c83bc5ffd4a6c4b9d94a2e3692847681763147c4c504810062aefd8bfcf5be3 /rcb1.py /srv/rcb1.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.15.0@sha256:0c83bc5ffd4a6c4b9d94a2e3692847681763147c4c504810062aefd8bfcf5be3 /blind.py /srv/blind.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.15.0@sha256:0c83bc5ffd4a6c4b9d94a2e3692847681763147c4c504810062aefd8bfcf5be3 /blind_names.json /srv/blind_names.json
