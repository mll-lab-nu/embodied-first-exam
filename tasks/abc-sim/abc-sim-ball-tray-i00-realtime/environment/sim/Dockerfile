# The `sim` sidecar's image (environment/docker-compose.yaml builds it): the base image (the simulator and the
# benchmark's realtime adapter at /opt/abc-tools), this directory at /srv (the frozen instance and the task's text), and
# the shared realtime layer from the pinned files-only image. .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:abc-sim-0.6.0
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.12.0@sha256:432db3838ca899bb1258bddc0407e10a9f20e72535a9ca5ca323bbced44a128f \
     /rcb1.py \
     /blind.py \
     /blind_names.json \
     /realtime/rcb_realtime.py \
     /srv/
