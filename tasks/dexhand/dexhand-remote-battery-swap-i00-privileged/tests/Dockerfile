FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:421f4fd15c878fb05ee19d66ae4b72a3cb5a4d880f6ec90e04f717ecf0120210
# this directory: the grader and test.sh (executable in the repository, so the image runs no chmod)
COPY . /tests/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.18.0@sha256:beca27e531ad141f382b6e4c8fed20465828094a7a59f59e6627305c861ea170 /privileged/environment/hands.py /privileged/tests/grade.py /privileged/tests/checked_replay.py /privileged/environment/luna_rig.py /privileged/environment/variants/2f3e9e05fc/catalog.json /privileged/environment/variants/17334c9c50/checker.py /privileged/environment/variants/c03b92cb23/replay.py /privileged/environment/variants/da984cde05/runtime.py /privileged/environment/variants/8c0f377b9f/scene.py /privileged/environment/variants/3af4cec6b7/task.json /tests/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.18.0@sha256:beca27e531ad141f382b6e4c8fed20465828094a7a59f59e6627305c861ea170 /privileged/environment/assets/aa_cell.obj /privileged/environment/assets/battery_door.obj /privileged/environment/assets/variants/36d169133c/manifest.json /privileged/environment/assets/new_aa_wrap.png /privileged/environment/assets/old_aa_wrap.png /privileged/environment/assets/remote_shell.obj /privileged/environment/assets/thumb_pad.obj /tests/assets/
ENV PYTHONPATH=/tests
WORKDIR /tests
# resources (docs/protocol/resources.md) # rcb-monitor
COPY --from=ghcr.io/mll-lab-nu/efe:monitor-0.5.0@sha256:ecc5f24f1516ca11711d7c2d3ac07c89f79cd9220812c1244498ec71e352402a /opt/rcb_monitor/rcb_limits.py /tests/rcb_limits.py
COPY rcb_limits.json /tests/rcb_limits.json
