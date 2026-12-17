# The `sim` sidecar's image (environment/docker-compose.yaml builds it): its base image, this directory at /srv, and at
# their paths under /srv the files it shares with other tasks, from pinned files-only images (images/<name>/
# FILES.json, scripts/files_image.py). .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:robotwin-0.1.2
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.14.0@sha256:4b75224256b20d076e8d8ae6db886d860a5c9145171cd88a93301e3dfededc81 /rcb1.py /srv/rcb1.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.14.0@sha256:4b75224256b20d076e8d8ae6db886d860a5c9145171cd88a93301e3dfededc81 /blind.py /srv/blind.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.14.0@sha256:4b75224256b20d076e8d8ae6db886d860a5c9145171cd88a93301e3dfededc81 /blind_names.json /srv/blind_names.json
COPY --from=ghcr.io/mll-lab-nu/efe:robotwin-2-files-0.11.0@sha256:f961bba4d7db549657b255800889a3e1c419ab2b8dec1dec98d7c023353bce1b \
     /sim/rcb_live.py \
     /sim/server.py \
     /srv/
