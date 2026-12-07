# The `blenderkit` service's image (environment/docker-compose.yaml builds it): the base image and the task tooling
# (rcb_robowits.py blenderkit-serve) from the pinned files-only image, at the path the service runs it from.
FROM ghcr.io/mll-lab-nu/efe:robowits-0.1.1
COPY --from=ghcr.io/mll-lab-nu/efe:robowits-files-0.8.1@sha256:f9f364e6f732b15655bf97e1dc95ef98f4d9c9015ab575aad5a4e2e703306f93 /privileged/tests/rcb_robowits.py /srv/rcb_robowits.py
