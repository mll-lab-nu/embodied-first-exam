FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:421f4fd15c878fb05ee19d66ae4b72a3cb5a4d880f6ec90e04f717ecf0120210
COPY . /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.13.0@sha256:742e15fe53956cfd8b989872e070c40f0d7c24b71cfae277a3cec2b377bb2ca7 /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/environment/variants/30f3278a0d/catalog.json /privileged/environment/variants/19a12120ad/checker.py /privileged/environment/geometry.py /privileged/environment/variants/d39773c9c8/replay.py /privileged/environment/variants/86f235c362/runtime.py /privileged/environment/variants/a37d85ac4b/scene.py /privileged/environment/variants/ff2ec99b2d/task.json /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.13.0@sha256:742e15fe53956cfd8b989872e070c40f0d7c24b71cfae277a3cec2b377bb2ca7 /privileged/environment/assets/blade-0.stl /privileged/environment/assets/blade-1.stl /privileged/environment/assets/blade-2.stl /opt/tools/assets/
ENV PYTHONPATH=/opt/tools
RUN mkdir -p /app/output
WORKDIR /app
