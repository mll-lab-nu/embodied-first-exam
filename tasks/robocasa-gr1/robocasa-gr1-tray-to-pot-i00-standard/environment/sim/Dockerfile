# The `sim` sidecar's image (environment/docker-compose.yaml builds it): its base image, this directory at /srv, and at
# their paths under /srv the files it shares with other tasks, from pinned files-only images (images/<name>/
# FILES.json, scripts/files_image.py). .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:robocasa-gr1-0.1.0
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:robocasa-files-0.9.0@sha256:5312e51440222d13b7a3cb34e33ddf6f832623f70824a0c9c4187269e450cbc1 /privileged/environment/casa_tool.py /srv/casa_tool.py
COPY --from=ghcr.io/mll-lab-nu/efe:robocasa-files-0.9.0@sha256:5312e51440222d13b7a3cb34e33ddf6f832623f70824a0c9c4187269e450cbc1 \
     /sim/finalize.sh \
     /sim/server_casa.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.13.0@sha256:444dc1dfb5df97fc0a4aa02df90f82e7c1322da229f39007fc755ff789c5ba2d /rcb1.py /srv/rcb1.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.13.0@sha256:444dc1dfb5df97fc0a4aa02df90f82e7c1322da229f39007fc755ff789c5ba2d /blind.py /srv/blind.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.13.0@sha256:444dc1dfb5df97fc0a4aa02df90f82e7c1322da229f39007fc755ff789c5ba2d /blind_names.json /srv/blind_names.json
