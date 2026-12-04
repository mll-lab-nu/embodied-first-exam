# roboarc-yam: RoboARC's release image with the I2RT YAM arm pair added to its simulator (robot `yam`, next to `aloha`
# and `panda_robotiq`). Everything else is the base image, byte for byte: MuJoCo 3.14.0, the dependencies, both libuipc
# builds, Nyx, the Warp kernel cache.
#   - topogym/: the simulator source overlay, the new and the changed files at their paths under /opt/topogym/topogym
#     (images/roboarc/yam/README.md lists them). overlay.py checks that the base tree is the one OVERLAY.json names,
#     copies the files and writes /opt/topogym/SOURCE.json, the source identity every YAM task's runtime binding names.
#   - robots/i2rt_yam/: the robot model (MuJoCo Menagerie i2rt_yam, MIT) -> /opt/topogym-assets/robots/i2rt_yam.
#   - instances/: the frozen YAM instance of every ported task base; each replaces the base's instance in
#     /opt/robotangle/instances/, where task images stage it from (images/roboarc/stage_instance.py).
#   - make_instance.py: the authoring entry for YAM instances (/opt/robotangle/yam/).
# The tasks that were not ported keep efe:roboarc-<images/roboarc/VERSION>: this image has another source identity.
# Tag = ghcr.io/mll-lab-nu/efe:roboarc-yam-<images/roboarc/yam/VERSION>; the build context is this directory:
#   docker build -f images/roboarc/yam/Dockerfile -t ghcr.io/mll-lab-nu/efe:roboarc-yam-$(cat images/roboarc/yam/VERSION) images/roboarc/yam
ARG BASE=ghcr.io/mll-lab-nu/efe:roboarc-0.2.0@sha256:5088669de27b8ee9bb7b35b76d8611118c9e8d01d5cd526a96803d5b18eac1a7
FROM ${BASE}
RUN --mount=type=bind,source=.,target=/tmp/yam \
    python /tmp/yam/overlay.py apply /tmp/yam /opt/topogym && chmod -R a+rX /opt/topogym
COPY robots/i2rt_yam/ /opt/topogym-assets/robots/i2rt_yam/
COPY make_instance.py /opt/robotangle/yam/make_instance.py
RUN chmod -R a+rX /opt/topogym-assets/robots/i2rt_yam /opt/robotangle/yam
RUN --mount=type=bind,source=instances,target=/tmp/yam-instances \
    set -e; for d in /tmp/yam-instances/*/; do [ -d "$d" ] || continue; b=$(basename "$d"); test -f "$d/instance.json"; \
      python -c "import json, sys; s = json.load(open(sys.argv[1]))['simulator']; assert (s['physics_engine'], s['robot_id']) == ('mujoco', 'yam'), s['robot_id']" "$d/instance.json"; \
      test -d "/opt/robotangle/instances/$b"; rm -rf "/opt/robotangle/instances/$b"; cp -a "$d" "/opt/robotangle/instances/$b"; \
      chmod -R a+rX "/opt/robotangle/instances/$b"; echo "YAM instance $b"; done
# the installed runtime is the one OVERLAY.json promises (the files are hashed again, as every session does)
RUN --mount=type=bind,source=OVERLAY.json,target=/tmp/OVERLAY.json \
    python -c "import json; from topogym.simulator.frozen_binding import installed_runtime as r; got = r()['source']; want = json.load(open('/tmp/OVERLAY.json'))['result']; assert got == want, (got, want); import topogym.robot.yam.description; print('roboarc-yam source', got); from topogym.robot.yam.station import check_asset; print('station', check_asset())"
