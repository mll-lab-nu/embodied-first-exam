# The `sim` sidecar's image (environment/docker-compose.yaml builds it): the base image (the simulator and the
# benchmark's adapter at /opt/abc-tools), this directory at /srv (the frozen instance and the task's text), and
# the shared layer from the pinned files-only image. .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:abc-sim-0.6.2@sha256:b8c926737eeb9aeefc5b0f90e1df84ded945ca0e594d044d8178876c3c8ac604
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.16.0@sha256:311755b2fef8b2f2f80c2ddcda229edae3013eff88a5a0355df6e195c68fb636 \
     /rcb1.py \
     /blind.py \
     /blind_names.json \
     /rcb_limited.py \
     /run.sh \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.16.0@sha256:311755b2fef8b2f2f80c2ddcda229edae3013eff88a5a0355df6e195c68fb636 /agent_end/rcb_agent_end.py /srv/rcb_agent_end.py
