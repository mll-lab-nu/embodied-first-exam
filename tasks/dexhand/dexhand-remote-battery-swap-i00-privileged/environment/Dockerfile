FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:421f4fd15c878fb05ee19d66ae4b72a3cb5a4d880f6ec90e04f717ecf0120210
COPY . /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.14.0@sha256:742e15fe53956cfd8b989872e070c40f0d7c24b71cfae277a3cec2b377bb2ca7 /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/environment/variants/2f3e9e05fc/catalog.json /privileged/environment/variants/17334c9c50/checker.py /privileged/environment/variants/c03b92cb23/replay.py /privileged/environment/variants/da984cde05/runtime.py /privileged/environment/variants/8c0f377b9f/scene.py /privileged/environment/variants/3af4cec6b7/task.json /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.14.0@sha256:742e15fe53956cfd8b989872e070c40f0d7c24b71cfae277a3cec2b377bb2ca7 /privileged/environment/assets/aa_cell.obj /privileged/environment/assets/battery_door.obj /privileged/environment/assets/variants/36d169133c/manifest.json /privileged/environment/assets/new_aa_wrap.png /privileged/environment/assets/old_aa_wrap.png /privileged/environment/assets/remote_shell.obj /privileged/environment/assets/thumb_pad.obj /opt/tools/assets/
ENV PYTHONPATH=/opt/tools
RUN mkdir -p /app/output
WORKDIR /app
