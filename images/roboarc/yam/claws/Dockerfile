# roboarc-yam-claws: the YAM image (efe:roboarc-yam-<VERSION>) plus a second, small source overlay for the families whose
# hands start closed on the pieces (interlocked_claws, cast_keyhole_double_maze): claws/topogym/ (claws/OVERLAY.json lists
# the files; topogym/robot/yam/pregrasp.py says what changes). Robot "yam" only; every other code path is the YAM image's.
# This image has its own source identity (claws/OVERLAY.json "result"); the tasks ported on the YAM image keep that image
# and its identity unchanged. Instances: claws/instances/<base>/ replace the base's instance in /opt/robotangle/instances/.
# Tag = ghcr.io/mll-lab-nu/efe:roboarc-yam-claws-<claws/VERSION>; the build context is images/roboarc/yam:
#   docker build -f images/roboarc/yam/claws/Dockerfile -t ghcr.io/mll-lab-nu/efe:roboarc-yam-claws-$(cat images/roboarc/yam/claws/VERSION) images/roboarc/yam
ARG BASE=ghcr.io/mll-lab-nu/efe:roboarc-yam-0.1.0@sha256:75aca02d27d8e3e975f7f0ed1ed520993cb036044f2babaa3d63a9b3da679553
FROM ${BASE}
RUN --mount=type=bind,source=.,target=/tmp/yam \
    python /tmp/yam/overlay.py apply /tmp/yam/claws /opt/topogym && chmod -R a+rX /opt/topogym
COPY make_instance.py /opt/robotangle/yam/make_instance.py
RUN chmod a+rX /opt/robotangle/yam/make_instance.py
RUN --mount=type=bind,source=claws/instances,target=/tmp/yam-instances \
    set -e; for d in /tmp/yam-instances/*/; do [ -d "$d" ] || continue; b=$(basename "$d"); test -f "$d/instance.json"; \
      python -c "import json, sys; s = json.load(open(sys.argv[1]))['simulator']; assert (s['physics_engine'], s['robot_id']) == ('mujoco', 'yam'), s['robot_id']" "$d/instance.json"; \
      test -d "/opt/robotangle/instances/$b"; rm -rf "/opt/robotangle/instances/$b"; cp -a "$d" "/opt/robotangle/instances/$b"; \
      chmod -R a+rX "/opt/robotangle/instances/$b"; echo "YAM instance $b"; done
# the installed runtime is the one claws/OVERLAY.json promises (the files are hashed again, as every session does)
RUN --mount=type=bind,source=claws/OVERLAY.json,target=/tmp/OVERLAY.json \
    python -c "import json; from topogym.simulator.frozen_binding import installed_runtime as r; got = r()['source']; want = json.load(open('/tmp/OVERLAY.json'))['result']; assert got == want, (got, want); import topogym.robot.yam.pregrasp; print('roboarc-yam-claws source', got)"
