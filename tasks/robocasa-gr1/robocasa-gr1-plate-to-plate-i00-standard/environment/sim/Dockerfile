# The `sim` sidecar's image (environment/docker-compose.yaml builds it): its base image, this directory at /srv, and at
# their paths under /srv the files it shares with other tasks, from pinned files-only images (images/<name>/
# FILES.json, scripts/files_image.py). .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:robocasa-gr1-0.1.0
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:robocasa-files-0.10.0@sha256:259d15d71a16c900b2cbed181a2fa056c56c6c22f3e649cc7d6777adddc264d3 /privileged/environment/casa_tool.py /srv/casa_tool.py
COPY --from=ghcr.io/mll-lab-nu/efe:robocasa-files-0.10.0@sha256:259d15d71a16c900b2cbed181a2fa056c56c6c22f3e649cc7d6777adddc264d3 \
     /sim/finalize.sh \
     /sim/server_casa.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.12.0@sha256:432db3838ca899bb1258bddc0407e10a9f20e72535a9ca5ca323bbced44a128f /rcb1.py /srv/rcb1.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.12.0@sha256:432db3838ca899bb1258bddc0407e10a9f20e72535a9ca5ca323bbced44a128f /blind.py /srv/blind.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.12.0@sha256:432db3838ca899bb1258bddc0407e10a9f20e72535a9ca5ca323bbced44a128f /blind_names.json /srv/blind_names.json
