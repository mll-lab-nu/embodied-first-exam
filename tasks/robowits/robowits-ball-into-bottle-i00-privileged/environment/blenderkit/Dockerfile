# The `blenderkit` service's image (environment/docker-compose.yaml builds it): the base image and the task tooling
# (rcb_robowits.py blenderkit-serve) from the pinned files-only image, at the path the service runs it from.
FROM ghcr.io/mll-lab-nu/efe:robowits-0.1.1
COPY --from=ghcr.io/mll-lab-nu/efe:robowits-files-0.9.0@sha256:847da8c0d0eda29c7dd52dc1c11d7ef35e6405700df328a586f4881854c715f6 /privileged/tests/rcb_robowits.py /srv/rcb_robowits.py
