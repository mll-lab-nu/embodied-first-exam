FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:421f4fd15c878fb05ee19d66ae4b72a3cb5a4d880f6ec90e04f717ecf0120210
COPY . /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.13.0@sha256:742e15fe53956cfd8b989872e070c40f0d7c24b71cfae277a3cec2b377bb2ca7 /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/environment/variants/59ca25bfd3/replay.py /privileged/environment/variants/e18ca824c9/runtime.py /privileged/environment/variants/6dbb2c559e/scene.py /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.13.0@sha256:742e15fe53956cfd8b989872e070c40f0d7c24b71cfae277a3cec2b377bb2ca7 /privileged/environment/assets/continuous-glass.obj /privileged/environment/assets/label.obj /privileged/environment/assets/label.png /privileged/environment/assets/variants/300aa019ac/manifest.json /opt/tools/assets/
ENV PYTHONPATH=/opt/tools
RUN mkdir -p /app/output
WORKDIR /app
