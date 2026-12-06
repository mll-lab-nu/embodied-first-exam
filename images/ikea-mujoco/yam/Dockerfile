# ikea-mujoco-yam: the ikea-mujoco image (efe:ikea-mujoco-0.3.0, pinned by digest) with the scenes of assets.json "tasks"
# replaced by their YAM version: the same parts, mechanism, success.py and task.json, the two arms are I2RT YAM arms on
# the YAMLab station (README.md here). Everything else is the base image, byte for byte: MuJoCo 3.14.0 with the EPA
# patch, numpy, the other eleven scenes. The scene keeps its name (/opt/ikea/scenes/ikea365).
# install_scene.py takes the code from scenes/<task>/ here, keeps the part meshes of the base image, downloads the YAM
# meshes from the MuJoCo Menagerie commit of assets.json (or takes them from scenes/<task>/assets/yam/ when staged there)
# and checks every file against assets.json.
# Tag = ghcr.io/mll-lab-nu/efe:ikea-mujoco-yam-<images/ikea-mujoco/yam/VERSION>; the build context is this directory
# (scripts/images.sh builds it as the sub-image ikea-mujoco-yam):
#   docker build -t ghcr.io/mll-lab-nu/efe:ikea-mujoco-yam-$(cat images/ikea-mujoco/yam/VERSION) images/ikea-mujoco/yam
ARG BASE=ghcr.io/mll-lab-nu/efe:ikea-mujoco-0.3.0@sha256:909e06d2d66680c2c298083dac3de41529bcc8368a0306ad78793fb46a34f8c5
FROM ${BASE}
RUN --mount=type=bind,source=.,target=/tmp/yam \
    python /tmp/yam/install_scene.py install /tmp/yam --root /opt/ikea/scenes --pins-out /opt/ikea/assets.json \
 && chmod -R a+rX,go-w /opt/ikea
