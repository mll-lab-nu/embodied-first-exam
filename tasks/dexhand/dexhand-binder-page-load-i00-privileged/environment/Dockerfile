FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:421f4fd15c878fb05ee19d66ae4b72a3cb5a4d880f6ec90e04f717ecf0120210
COPY . /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.13.0@sha256:a967045b6a452a50e4879311b6dffe5baa7ee125acfbfbdcbb7c0bd0284c4a3d /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/environment/variants/3594b129fd/catalog.json /privileged/environment/variants/cbf4353688/checker.py /privileged/environment/variants/a095640912/replay.py /privileged/environment/variants/cebe64849c/runtime.py /privileged/environment/variants/a8bc8f44f3/scene.py /privileged/environment/variants/288f6695b1/task.json /opt/tools/
ENV PYTHONPATH=/opt/tools
RUN mkdir -p /app/output
WORKDIR /app
