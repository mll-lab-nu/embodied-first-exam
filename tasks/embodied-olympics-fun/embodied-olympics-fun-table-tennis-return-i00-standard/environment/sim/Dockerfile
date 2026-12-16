# The `sim` sidecar's image (environment/docker-compose.yaml builds it): its base image, this directory at /srv, and at
# their paths under /srv the files it shares with other tasks, from pinned files-only images (images/<name>/
# FILES.json, scripts/files_image.py). .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:embodied-olympics-fun-0.2.1
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:embodied-olympics-fun-files-0.9.0@sha256:8b712117229d90de4a609d46ac72466d8df043993dfa520ee51cf790008541ef /rfo/tasks/table_tennis_return.py /srv/rfo_task.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.15.0@sha256:0c83bc5ffd4a6c4b9d94a2e3692847681763147c4c504810062aefd8bfcf5be3 /rcb1.py /srv/rcb1.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.15.0@sha256:0c83bc5ffd4a6c4b9d94a2e3692847681763147c4c504810062aefd8bfcf5be3 /blind.py /srv/blind.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.15.0@sha256:0c83bc5ffd4a6c4b9d94a2e3692847681763147c4c504810062aefd8bfcf5be3 /blind_names.json /srv/blind_names.json
COPY --from=ghcr.io/mll-lab-nu/efe:embodied-olympics-fun-files-0.9.0@sha256:8b712117229d90de4a609d46ac72466d8df043993dfa520ee51cf790008541ef \
     /rcb_rfo.py \
     /standard/server.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.15.0@sha256:0c83bc5ffd4a6c4b9d94a2e3692847681763147c4c504810062aefd8bfcf5be3 /sidecar/rcb_service.py /srv/rcb_service.py
COPY --from=ghcr.io/mll-lab-nu/efe:embodied-olympics-fun-files-0.9.0@sha256:8b712117229d90de4a609d46ac72466d8df043993dfa520ee51cf790008541ef \
     /rfo/__init__.py \
     /rfo/looks.py \
     /rfo/realhand.py \
     /rfo/referee.py \
     /rfo/scene.py \
     /rfo/task.py \
     /rfo/world.py \
     /srv/rfo/
