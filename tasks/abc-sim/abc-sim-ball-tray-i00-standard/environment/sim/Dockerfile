# The `sim` sidecar's image (environment/docker-compose.yaml builds it): the base image (the simulator and the
# benchmark's adapter at /opt/abc-tools), this directory at /srv (the frozen instance and the task's text), and
# the shared layer from the pinned files-only image. .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:abc-sim-0.6.0
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.14.0@sha256:4b75224256b20d076e8d8ae6db886d860a5c9145171cd88a93301e3dfededc81 \
     /rcb1.py \
     /blind.py \
     /blind_names.json \
     /rcb_limited.py \
     /run.sh \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.14.0@sha256:4b75224256b20d076e8d8ae6db886d860a5c9145171cd88a93301e3dfededc81 /agent_end/rcb_agent_end.py /srv/rcb_agent_end.py
