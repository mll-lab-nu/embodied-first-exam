# The `sim` sidecar's image (environment/docker-compose.yaml builds it): its base image, this directory at /srv, and at
# their paths under /srv the files it shares with other tasks, from pinned files-only images (images/<name>/
# FILES.json, scripts/files_image.py). .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:bigym2-0.1.1
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.11.0@sha256:eefbc79c202b8daa989fd54b4f99227b00b0f34e09804ac0af29ef6a1658671c /rcb1.py /srv/rcb1.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.11.0@sha256:eefbc79c202b8daa989fd54b4f99227b00b0f34e09804ac0af29ef6a1658671c /blind.py /srv/blind.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.11.0@sha256:eefbc79c202b8daa989fd54b4f99227b00b0f34e09804ac0af29ef6a1658671c /blind_names.json /srv/blind_names.json
COPY --from=ghcr.io/mll-lab-nu/efe:bigym2-files-0.9.0@sha256:6902eb214db12e2912e37a7661bac5af571bc9d9fd00f14e47c59a6230a26689 \
     /privileged/environment/rcb_bigym2.py \
     /sim/server.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.11.0@sha256:eefbc79c202b8daa989fd54b4f99227b00b0f34e09804ac0af29ef6a1658671c /sidecar/rcb_service.py /srv/rcb_service.py
