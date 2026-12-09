FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:421f4fd15c878fb05ee19d66ae4b72a3cb5a4d880f6ec90e04f717ecf0120210
COPY . /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.13.0@sha256:742e15fe53956cfd8b989872e070c40f0d7c24b71cfae277a3cec2b377bb2ca7 /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/environment/variants/38e2f4d591/catalog.json /privileged/environment/variants/d834df3fd3/checker.py /privileged/environment/variants/ef6b531732/replay.py /privileged/environment/variants/3e144f7c01/runtime.py /privileged/environment/variants/8f5c7b9ed5/scene.py /privileged/environment/variants/0eb8173d0b/task.json /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.13.0@sha256:742e15fe53956cfd8b989872e070c40f0d7c24b71cfae277a3cec2b377bb2ca7 /privileged/environment/assets/pine-grain.png /opt/tools/assets/pine-grain.png
ENV PYTHONPATH=/opt/tools
RUN mkdir -p /app/output
WORKDIR /app
