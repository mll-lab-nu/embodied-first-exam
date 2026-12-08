FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:1d9b50d6c84a2a9cf88c1d637da56d2850ff109dc7125515d4b7e91028523b4f
COPY . /tests/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.12.0@sha256:a9689ed5e49fec79b81a4ac388b862e754dea34d90a7cdecb044ed3c880ac472 /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/tests/grade.py /privileged/tests/checked_replay.py /privileged/environment/variants/27398cdb37/catalog.json /privileged/environment/variants/bd227f1806/checker.py /privileged/environment/variants/bdf238e7c5/replay.py /privileged/environment/variants/1cf8b45191/runtime.py /privileged/environment/variants/4f9bf3f4ee/scene.py /privileged/environment/variants/e7bd011fcc/task.json /tests/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.12.0@sha256:a9689ed5e49fec79b81a4ac388b862e754dea34d90a7cdecb044ed3c880ac472 /privileged/environment/assets/sharpa_bimanual_hands.xml /privileged/environment/assets/t48_tray_glasses.xml /tests/assets/
ENV PYTHONPATH=/tests
RUN chmod +x /tests/test.sh
WORKDIR /tests
# resources (docs/protocol/resources.md) # rcb-monitor
COPY --from=ghcr.io/mll-lab-nu/efe:monitor-0.5.0@sha256:ecc5f24f1516ca11711d7c2d3ac07c89f79cd9220812c1244498ec71e352402a /opt/rcb_monitor/rcb_limits.py /tests/rcb_limits.py
COPY rcb_limits.json /tests/rcb_limits.json
