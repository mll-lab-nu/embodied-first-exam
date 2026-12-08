FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0
COPY . /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.12.0@sha256:6f701a8f0874120fb37f1048264fcdfdbf7076e5252183fdcd45b4f8af1389a1 /privileged/environment/variants/438e086bab/catalog.json /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/environment/variants/8d16b712c9/replay.py /privileged/environment/variants/ff33048267/runtime.py /privileged/environment/variants/91329c12ee/scene.py /privileged/environment/variants/e9fea04873/task.json /opt/tools/
ENV PYTHONPATH=/opt/tools
RUN mkdir -p /app/output
WORKDIR /app
