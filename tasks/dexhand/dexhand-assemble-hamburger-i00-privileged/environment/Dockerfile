FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:421f4fd15c878fb05ee19d66ae4b72a3cb5a4d880f6ec90e04f717ecf0120210
COPY . /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.14.0@sha256:742e15fe53956cfd8b989872e070c40f0d7c24b71cfae277a3cec2b377bb2ca7 /privileged/environment/variants/438e086bab/catalog.json /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/environment/variants/8d16b712c9/replay.py /privileged/environment/variants/5f50554d3d/runtime.py /privileged/environment/variants/e4c112f4aa/scene.py /privileged/environment/variants/e9fea04873/task.json /opt/tools/
ENV PYTHONPATH=/opt/tools
RUN mkdir -p /app/output
WORKDIR /app
