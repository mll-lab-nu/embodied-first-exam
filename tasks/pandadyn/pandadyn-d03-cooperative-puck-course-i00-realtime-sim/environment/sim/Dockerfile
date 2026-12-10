# The `sim` sidecar's image (environment/docker-compose.yaml builds it): its base image, this directory at /srv, and at
# their paths under /srv the files it shares with other tasks, from pinned files-only images (images/<name>/
# FILES.json, scripts/files_image.py). .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:pandadyn-0.3.1
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.10.1@sha256:88530823e5b6141122a66d9910c877a967db2e0b43c84b41ee6b046fe44d549e \
     /rcb1.py \
     /realtime/rcb_realtime.py \
     /practice/rcb_practice.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:pandadyn-files-0.10.1@sha256:84e5aa60db1cb6bf62262914d0e99506cb3c674e39636075f4e1a255857f4bdc \
     /privileged/environment/rcb_pandadyn.py \
     /srv/
# the shared adapter as /srv/pandadyn_server.py, under its practice wrapper (/srv/server.py, pandadyn-realtime-files)
COPY --from=ghcr.io/mll-lab-nu/efe:pandadyn-files-0.10.1@sha256:84e5aa60db1cb6bf62262914d0e99506cb3c674e39636075f4e1a255857f4bdc /sim/server.py /srv/pandadyn_server.py
COPY --from=ghcr.io/mll-lab-nu/efe:pandadyn-realtime-files-0.1.0@sha256:fcc2ccae7202f7ba1b8e5cf6ca82bbccb9155e5aaa6c232c02b46b7d38d3762c /sim/server.py /srv/server.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.10.1@sha256:88530823e5b6141122a66d9910c877a967db2e0b43c84b41ee6b046fe44d549e /sidecar/rcb_service.py /srv/rcb_service.py
