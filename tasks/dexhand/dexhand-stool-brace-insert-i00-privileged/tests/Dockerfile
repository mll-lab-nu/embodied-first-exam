FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:421f4fd15c878fb05ee19d66ae4b72a3cb5a4d880f6ec90e04f717ecf0120210
# this directory: the grader and test.sh (executable in the repository, so the image runs no chmod)
COPY . /tests/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.18.0@sha256:beca27e531ad141f382b6e4c8fed20465828094a7a59f59e6627305c861ea170 /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/tests/grade.py /privileged/tests/checked_replay.py /privileged/environment/variants/38e2f4d591/catalog.json /privileged/environment/variants/d834df3fd3/checker.py /privileged/environment/variants/ef6b531732/replay.py /privileged/environment/variants/3e144f7c01/runtime.py /privileged/environment/variants/8f5c7b9ed5/scene.py /privileged/environment/variants/0eb8173d0b/task.json /tests/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.18.0@sha256:beca27e531ad141f382b6e4c8fed20465828094a7a59f59e6627305c861ea170 /privileged/environment/assets/pine-grain.png /tests/assets/pine-grain.png
ENV PYTHONPATH=/tests
WORKDIR /tests
# resources (docs/protocol/resources.md) # rcb-monitor
COPY --from=ghcr.io/mll-lab-nu/efe:monitor-0.5.0@sha256:ecc5f24f1516ca11711d7c2d3ac07c89f79cd9220812c1244498ec71e352402a /opt/rcb_monitor/rcb_limits.py /tests/rcb_limits.py
COPY rcb_limits.json /tests/rcb_limits.json
