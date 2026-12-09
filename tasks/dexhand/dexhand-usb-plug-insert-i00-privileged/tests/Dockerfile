FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:421f4fd15c878fb05ee19d66ae4b72a3cb5a4d880f6ec90e04f717ecf0120210
COPY . /tests/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.13.0@sha256:a967045b6a452a50e4879311b6dffe5baa7ee125acfbfbdcbb7c0bd0284c4a3d /privileged/environment/hands.py /privileged/tests/grade.py /privileged/tests/checked_replay.py /privileged/environment/luna_rig.py /privileged/environment/variants/0f75895231/catalog.json /privileged/environment/variants/112500031b/checker.py /privileged/environment/variants/6e5f22b48c/replay.py /privileged/environment/variants/4b30501d99/runtime.py /privileged/environment/variants/e893d23529/scene.py /privileged/environment/variants/8b67052c4c/task.json /tests/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.13.0@sha256:a967045b6a452a50e4879311b6dffe5baa7ee125acfbfbdcbb7c0bd0284c4a3d /privileged/environment/assets/usb_scene.json /tests/assets/usb_scene.json
ENV PYTHONPATH=/tests
RUN chmod +x /tests/test.sh
WORKDIR /tests
# resources (docs/protocol/resources.md) # rcb-monitor
COPY --from=ghcr.io/mll-lab-nu/efe:monitor-0.5.0@sha256:ecc5f24f1516ca11711d7c2d3ac07c89f79cd9220812c1244498ec71e352402a /opt/rcb_monitor/rcb_limits.py /tests/rcb_limits.py
COPY rcb_limits.json /tests/rcb_limits.json
