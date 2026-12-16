FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:421f4fd15c878fb05ee19d66ae4b72a3cb5a4d880f6ec90e04f717ecf0120210
COPY . /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.17.0@sha256:e9b7947cd9950ddfebda285d17ae3e5ce232f27d5f407cfd814a8925e8f35a24 /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/environment/variants/c608162acb/catalog.json /privileged/environment/variants/1b473adc5f/checker.py /privileged/environment/variants/59edc96ed1/replay.py /privileged/environment/variants/6df7815d03/runtime.py /privileged/environment/variants/6410ba8ed1/scene.py /privileged/environment/variants/a44617465c/task.json /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.17.0@sha256:e9b7947cd9950ddfebda285d17ae3e5ce232f27d5f407cfd814a8925e8f35a24 /privileged/environment/assets/usb_scene.json /opt/tools/assets/usb_scene.json
ENV PYTHONPATH=/opt/tools
RUN mkdir -p /app/output
WORKDIR /app
