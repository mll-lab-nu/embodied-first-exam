FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:421f4fd15c878fb05ee19d66ae4b72a3cb5a4d880f6ec90e04f717ecf0120210
COPY . /tests/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.13.0@sha256:742e15fe53956cfd8b989872e070c40f0d7c24b71cfae277a3cec2b377bb2ca7 /privileged/environment/hands.py /privileged/tests/grade.py /privileged/tests/checked_replay.py /privileged/environment/luna_rig.py /privileged/environment/variants/425a44eda9/catalog.json /privileged/environment/variants/e1d502ffc0/checker.py /privileged/environment/variants/54c7da7dcb/replay.py /privileged/environment/variants/1994aa696b/runtime.py /privileged/environment/variants/3250257c19/scene.py /privileged/environment/variants/c6db16808d/task.json /tests/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.13.0@sha256:742e15fe53956cfd8b989872e070c40f0d7c24b71cfae277a3cec2b377bb2ca7 /privileged/environment/assets/cover.png /privileged/environment/assets/variants/06a814fcf5/manifest.json /privileged/environment/assets/page-01.png /privileged/environment/assets/page-02.png /privileged/environment/assets/page-03.png /privileged/environment/assets/page-04.png /privileged/environment/assets/page-05.png /privileged/environment/assets/page-06.png /privileged/environment/assets/page-07.png /privileged/environment/assets/page-08.png /privileged/environment/assets/page-09.png /privileged/environment/assets/page-10.png /privileged/environment/assets/page-11.png /privileged/environment/assets/page-12.png /privileged/environment/assets/page-13.png /privileged/environment/assets/page-14.png /privileged/environment/assets/page-15.png /privileged/environment/assets/page-16.png /tests/assets/
ENV PYTHONPATH=/tests
RUN chmod +x /tests/test.sh
WORKDIR /tests
# resources (docs/protocol/resources.md) # rcb-monitor
COPY --from=ghcr.io/mll-lab-nu/efe:monitor-0.5.0@sha256:ecc5f24f1516ca11711d7c2d3ac07c89f79cd9220812c1244498ec71e352402a /opt/rcb_monitor/rcb_limits.py /tests/rcb_limits.py
COPY rcb_limits.json /tests/rcb_limits.json
