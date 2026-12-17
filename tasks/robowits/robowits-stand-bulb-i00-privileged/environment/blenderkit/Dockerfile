# The `blenderkit` service's image (environment/docker-compose.yaml builds it): the base image and the task tooling
# (rcb_robowits.py blenderkit-serve) from the pinned files-only image, at the path the service runs it from.
FROM ghcr.io/mll-lab-nu/efe:robowits-0.1.1
COPY --from=ghcr.io/mll-lab-nu/efe:robowits-files-0.10.0@sha256:b9ef27b87b1ea6a4c25585fb71d61f906153ec7e5614ab2cdf5f6f41ed02f7b3 /privileged/tests/rcb_robowits.py /srv/rcb_robowits.py
