# The `sim` sidecar's image (environment/docker-compose.yaml builds it): its base image, this directory at /srv, and at
# their paths under /srv the files it shares with other tasks, from pinned files-only images (images/<name>/
# FILES.json, scripts/files_image.py). .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:roboarc-yam-claws-0.1.0
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:roboarc-files-0.8.0@sha256:a28792ad62a26ce226de71861d1ef8cce2de61c1e7e3fc08f13e6d5f8d4685be \
     /nyx_direct.py \
     /rcb_topogym.py \
     /render_bridge.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:roboarc-realtime-files-0.1.1@sha256:48cbbbea55e9288fe3d74ba4cd68418792d469347ca6b6e34c80fa1fba9472ba /sim/server.py /srv/server.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.10.1@sha256:88530823e5b6141122a66d9910c877a967db2e0b43c84b41ee6b046fe44d549e \
     /rcb1.py \
     /realtime/rcb_realtime.py \
     /practice/rcb_practice.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.10.1@sha256:88530823e5b6141122a66d9910c877a967db2e0b43c84b41ee6b046fe44d549e /sidecar/rcb_service.py /srv/rcb_service.py
