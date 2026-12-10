# The `sim` sidecar's image (environment/docker-compose.yaml builds it): its base image, this directory at /srv, and at
# their paths under /srv the files it shares with other tasks, from pinned files-only images (images/<name>/
# FILES.json, scripts/files_image.py). .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:roboarc-yam-claws-0.1.0
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:roboarc-files-0.9.1@sha256:77d1362a0a09262ab70b2ad695680b0bfcfc2a0fb191375bee28aec74c9f13a2 \
     /nyx_direct.py \
     /rcb_topogym.py \
     /render_bridge.py \
     /realtime/sim/server.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.10.1@sha256:88530823e5b6141122a66d9910c877a967db2e0b43c84b41ee6b046fe44d549e \
     /rcb1.py \
     /realtime/rcb_realtime.py \
     /practice/rcb_practice.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.10.1@sha256:88530823e5b6141122a66d9910c877a967db2e0b43c84b41ee6b046fe44d549e /sidecar/rcb_service.py /srv/rcb_service.py
