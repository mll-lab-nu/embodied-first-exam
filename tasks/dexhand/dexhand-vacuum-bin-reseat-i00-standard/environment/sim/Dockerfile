# The `sim` sidecar's image (environment/docker-compose.yaml builds it): its base image, this directory at /srv, and at
# their paths under /srv the files it shares with other tasks, from pinned files-only images (images/<name>/
# FILES.json, scripts/files_image.py). .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:421f4fd15c878fb05ee19d66ae4b72a3cb5a4d880f6ec90e04f717ecf0120210
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.17.0@sha256:e9b7947cd9950ddfebda285d17ae3e5ce232f27d5f407cfd814a8925e8f35a24 \
     /privileged/environment/arm_rig.py \
     /sim/finalize.py \
     /sim/finalize.sh \
     /privileged/environment/hands.py \
     /privileged/environment/luna_rig.py \
     /sim/rcb_dexhand.py \
     /sim/server.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.15.0@sha256:0c83bc5ffd4a6c4b9d94a2e3692847681763147c4c504810062aefd8bfcf5be3 \
     /rcb1.py \
     /blind.py \
     /blind_names.json \
     /rcb_limited.py \
     /run.sh \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.15.0@sha256:0c83bc5ffd4a6c4b9d94a2e3692847681763147c4c504810062aefd8bfcf5be3 /agent_end/rcb_agent_end.py /srv/rcb_agent_end.py
