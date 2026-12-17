# The `sim` sidecar's image (environment/docker-compose.yaml builds it): its base image, this directory at /srv, and at
# their paths under /srv the files it shares with other tasks, from pinned files-only images (images/<name>/
# FILES.json, scripts/files_image.py). .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:robowits-0.1.1
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.16.0@sha256:311755b2fef8b2f2f80c2ddcda229edae3013eff88a5a0355df6e195c68fb636 \
     /rcb1.py \
     /blind.py \
     /blind_names.json \
     /rcb_limited.py \
     /run.sh \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:robowits-files-0.10.0@sha256:b9ef27b87b1ea6a4c25585fb71d61f906153ec7e5614ab2cdf5f6f41ed02f7b3 \
     /privileged/tests/rcb_robowits.py \
     /sim/server.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.16.0@sha256:311755b2fef8b2f2f80c2ddcda229edae3013eff88a5a0355df6e195c68fb636 /agent_end/rcb_agent_end.py /srv/rcb_agent_end.py
