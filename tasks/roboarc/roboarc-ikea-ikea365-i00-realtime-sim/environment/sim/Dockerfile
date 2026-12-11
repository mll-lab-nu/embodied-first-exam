# The `sim` sidecar's image (environment/docker-compose.yaml builds it): its base image, this directory at /srv, and at
# their paths under /srv the files it shares with other tasks, from pinned files-only images (images/<name>/
# FILES.json, scripts/files_image.py). .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:ikea-mujoco-yam-sim-0.1.0@sha256:287d78899efbca9281fb4efe8b9b75146c110df6ffb3db83f7d91500d1729e3d
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:ikea-mujoco-files-0.9.0@sha256:f87de91ca30f2e8a2acd5fa71834dbb923b70c14bd239f71a7fce8be50e3b403 \
     /sim/ikea_nyx.py \
     /sim/ikea_rig.py \
     /privileged/environment/rcb_ikea.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:ikea-realtime-files-0.1.1@sha256:f07b585cf237474e87dd5f4c74123cbb73725d878ad016e0436f0c413ad68670 /sim/server.py /srv/server.py
COPY --from=ghcr.io/mll-lab-nu/efe:roboarc-files-0.8.0@sha256:a28792ad62a26ce226de71861d1ef8cce2de61c1e7e3fc08f13e6d5f8d4685be /nyx_direct.py /srv/nyx_direct.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.10.1@sha256:88530823e5b6141122a66d9910c877a967db2e0b43c84b41ee6b046fe44d549e \
     /rcb1.py \
     /realtime/rcb_realtime.py \
     /practice/rcb_practice.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.10.1@sha256:88530823e5b6141122a66d9910c877a967db2e0b43c84b41ee6b046fe44d549e /sidecar/rcb_service.py /srv/rcb_service.py
