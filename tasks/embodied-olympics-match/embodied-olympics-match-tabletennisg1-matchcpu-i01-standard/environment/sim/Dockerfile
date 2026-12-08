# The `sim` sidecar's image (environment/docker-compose.yaml builds it; the practice service and the practice player
# run from it too): the sport's image (Embodied Olympics' generated sim, practice world and practice player of
# tabletennis_g1, g1tt-10+core-0.5), then this directory at /srv (Embodied First Exam's patches of core/, listed in
# ci_checks/benchmarks/embodied-olympics-match/exported.toml). .dockerignore keeps the build's own two files out of /srv.
FROM ghcr.io/mll-lab-nu/efe:embodied-olympics-match-tabletennisg1-0.1.1@sha256:4b6adefc7c8be8e548691e2cd7463dc7658d0d0b8e18e049b6aacdcbd29220ec
COPY . /srv/
