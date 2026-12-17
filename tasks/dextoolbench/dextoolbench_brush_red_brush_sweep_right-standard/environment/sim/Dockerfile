# The `sim` sidecar's image (environment/docker-compose.yaml builds it): its base image, this directory at /srv, and at
# their paths under /srv the files it shares with other tasks, from pinned files-only images (images/<name>/
# FILES.json, scripts/files_image.py). .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:mujoco-0.1.2
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.15.0@sha256:0c83bc5ffd4a6c4b9d94a2e3692847681763147c4c504810062aefd8bfcf5be3 /rcb1.py /srv/rcb1.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.15.0@sha256:0c83bc5ffd4a6c4b9d94a2e3692847681763147c4c504810062aefd8bfcf5be3 /blind.py /srv/blind.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.15.0@sha256:0c83bc5ffd4a6c4b9d94a2e3692847681763147c4c504810062aefd8bfcf5be3 /blind_names.json /srv/blind_names.json
COPY --from=ghcr.io/mll-lab-nu/efe:dextoolbench-files-0.11.0@sha256:27a0e9c76d8d9e73c67213005141a63d412031d7699196cb6968c97b1c94ef9f \
     /privileged/environment/rcb_dtb.py \
     /sim/server_mj.py \
     /srv/
