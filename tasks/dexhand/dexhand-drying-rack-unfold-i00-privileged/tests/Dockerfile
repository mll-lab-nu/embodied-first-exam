FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0
COPY . /tests/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.12.0@sha256:6f701a8f0874120fb37f1048264fcdfdbf7076e5252183fdcd45b4f8af1389a1 /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/tests/grade.py /privileged/tests/checked_replay.py /privileged/environment/variants/8b2fa07ac4/catalog.json /privileged/environment/variants/fbb9813fd8/checker.py /privileged/environment/variants/cb79537e4c/replay.py /privileged/environment/variants/da018b948f/runtime.py /privileged/environment/variants/0f14d951e1/scene.py /privileged/environment/variants/64dbcaadbc/task.json /tests/
ENV PYTHONPATH=/tests
RUN chmod +x /tests/test.sh
WORKDIR /tests
# resources (docs/protocol/resources.md) # rcb-monitor
COPY --from=ghcr.io/mll-lab-nu/efe:monitor-0.5.0@sha256:ecc5f24f1516ca11711d7c2d3ac07c89f79cd9220812c1244498ec71e352402a /opt/rcb_monitor/rcb_limits.py /tests/rcb_limits.py
COPY rcb_limits.json /tests/rcb_limits.json
