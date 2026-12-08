FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:421f4fd15c878fb05ee19d66ae4b72a3cb5a4d880f6ec90e04f717ecf0120210
COPY . /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.12.0@sha256:a967045b6a452a50e4879311b6dffe5baa7ee125acfbfbdcbb7c0bd0284c4a3d /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/environment/variants/8b2fa07ac4/catalog.json /privileged/environment/variants/fbb9813fd8/checker.py /privileged/environment/variants/cb79537e4c/replay.py /privileged/environment/variants/44f1f88ee5/runtime.py /privileged/environment/variants/1422a1f3b2/scene.py /privileged/environment/variants/64dbcaadbc/task.json /opt/tools/
ENV PYTHONPATH=/opt/tools
RUN mkdir -p /app/output
WORKDIR /app
