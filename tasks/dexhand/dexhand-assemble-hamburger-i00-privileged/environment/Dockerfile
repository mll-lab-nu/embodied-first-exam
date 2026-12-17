FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:421f4fd15c878fb05ee19d66ae4b72a3cb5a4d880f6ec90e04f717ecf0120210
COPY . /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.18.0@sha256:beca27e531ad141f382b6e4c8fed20465828094a7a59f59e6627305c861ea170 /privileged/environment/variants/438e086bab/catalog.json /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/environment/variants/8d16b712c9/replay.py /privileged/environment/variants/5f50554d3d/runtime.py /privileged/environment/variants/e4c112f4aa/scene.py /privileged/environment/variants/e9fea04873/task.json /opt/tools/
ENV PYTHONPATH=/opt/tools
RUN mkdir -p /app/output
WORKDIR /app
