# The `sim` sidecar's image (environment/docker-compose.yaml builds it): its base image, this directory at /srv, and at
# their paths under /srv the files it shares with other tasks, from pinned files-only images (images/<name>/
# FILES.json, scripts/files_image.py). .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:robopaint-0.2.0
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:robopaint-yam-files-0.1.0@sha256:0bcc11d2d5d8de940cccc4bf01e49c2ce7ebe60019bdc552df1714bc214ff00d \
     /rcb_brush.py \
     /rcb_brush_score.py \
     /rcb_brush_strict.py \
     /sidecar/server.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:robopaint-yam-files-0.1.0@sha256:0bcc11d2d5d8de940cccc4bf01e49c2ce7ebe60019bdc552df1714bc214ff00d /robot/ /srv/robot/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.10.1@sha256:88530823e5b6141122a66d9910c877a967db2e0b43c84b41ee6b046fe44d549e \
     /rcb1.py \
     /realtime/rcb_realtime.py \
     /practice/rcb_practice.py \
     /sidecar/rcb_service.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:robopaint-pictures-files-0.1.0@sha256:3ce92526aa79918994ccb934390221e1dd6c3f4364109a40e5746140def6062e /xingshu-nian-i00/target.png /srv/target.png
