# The `sim` sidecar's image (environment/docker-compose.yaml builds it): the base image (the simulator and the
# benchmark's realtime adapter at /opt/abc-tools), this directory at /srv (the frozen instance and the task's text), and
# the shared realtime layer from the pinned files-only image. .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:abc-sim-0.6.1@sha256:fe930b2d76cc42e6f8239ccc80cf2c8e51f5f6da8362ad307e17a6de62e9cdcf
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.15.0@sha256:0c83bc5ffd4a6c4b9d94a2e3692847681763147c4c504810062aefd8bfcf5be3 \
     /rcb1.py \
     /blind.py \
     /blind_names.json \
     /realtime/rcb_realtime.py \
     /srv/
# the sidecar service as the shared layer has it (blind replies): ahead of the base image's copy on the import path
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.15.0@sha256:0c83bc5ffd4a6c4b9d94a2e3692847681763147c4c504810062aefd8bfcf5be3 /sidecar/rcb_service.py /srv/rcb_service.py
