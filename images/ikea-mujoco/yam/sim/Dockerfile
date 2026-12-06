# ikea-mujoco-yam-sim: the standard tasks' sidecar image (efe:ikea-mujoco-sim-0.4.0, pinned by digest: ikea-mujoco 0.3.0
# + Nyx, Vulkan / EGL, imageio, Pillow) with the same scene replacement as images/ikea-mujoco/yam/Dockerfile, so the
# sim service and the privileged image build the same YAM scene (one assets.json, one install_scene.py).
# Tag = ghcr.io/mll-lab-nu/efe:ikea-mujoco-yam-sim-<images/ikea-mujoco/yam/sim/VERSION>; the build context is the
# parent directory, images/ikea-mujoco/yam (scripts/images.sh does not build this one):
#   docker build -f images/ikea-mujoco/yam/sim/Dockerfile \
#     -t ghcr.io/mll-lab-nu/efe:ikea-mujoco-yam-sim-$(cat images/ikea-mujoco/yam/sim/VERSION) images/ikea-mujoco/yam
ARG BASE=ghcr.io/mll-lab-nu/efe:ikea-mujoco-sim-0.4.0@sha256:ff766b8164cf9d94315830c667d4fdb02d8dbbdb7acefdab29bad737e254ffc9
FROM ${BASE}
RUN --mount=type=bind,source=.,target=/tmp/yam \
    python /tmp/yam/install_scene.py install /tmp/yam --root /opt/ikea/scenes --pins-out /opt/ikea/assets.json \
 && chmod -R a+rX,go-w /opt/ikea
