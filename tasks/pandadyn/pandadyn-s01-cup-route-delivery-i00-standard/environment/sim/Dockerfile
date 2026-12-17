# The `sim` sidecar's image (environment/docker-compose.yaml builds it): its base image, this directory at /srv, and at
# their paths under /srv the files it shares with other tasks, from pinned files-only images (images/<name>/
# FILES.json, scripts/files_image.py). .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:pandadyn-0.2.0
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.16.0@sha256:311755b2fef8b2f2f80c2ddcda229edae3013eff88a5a0355df6e195c68fb636 /rcb1.py /srv/rcb1.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.16.0@sha256:311755b2fef8b2f2f80c2ddcda229edae3013eff88a5a0355df6e195c68fb636 /blind.py /srv/blind.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.16.0@sha256:311755b2fef8b2f2f80c2ddcda229edae3013eff88a5a0355df6e195c68fb636 /blind_names.json /srv/blind_names.json
COPY --from=ghcr.io/mll-lab-nu/efe:pandadyn-files-0.8.0@sha256:4ef22683df701991d883767a61bc30c2aee31bab58da90ffd47db9a97f15161e \
     /privileged/environment/rcb_pandadyn.py \
     /sim/server.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.16.0@sha256:311755b2fef8b2f2f80c2ddcda229edae3013eff88a5a0355df6e195c68fb636 /sidecar/rcb_service.py /srv/rcb_service.py
