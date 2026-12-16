FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:421f4fd15c878fb05ee19d66ae4b72a3cb5a4d880f6ec90e04f717ecf0120210
COPY . /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.17.0@sha256:e9b7947cd9950ddfebda285d17ae3e5ce232f27d5f407cfd814a8925e8f35a24 /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/environment/variants/2912f135df/catalog.json /privileged/environment/variants/21e3231f76/checker.py /privileged/environment/variants/7366f4ada6/replay.py /privileged/environment/variants/53ac1c1228/runtime.py /privileged/environment/variants/1425052207/scene.py /privileged/environment/variants/d66ba18dd7/task.json /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.17.0@sha256:e9b7947cd9950ddfebda285d17ae3e5ce232f27d5f407cfd814a8925e8f35a24 /privileged/environment/assets/letter.png /opt/tools/assets/letter.png
ENV PYTHONPATH=/opt/tools
RUN mkdir -p /app/output
WORKDIR /app
