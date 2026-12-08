FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0
COPY . /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.12.0@sha256:6f701a8f0874120fb37f1048264fcdfdbf7076e5252183fdcd45b4f8af1389a1 /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/environment/variants/775bb666f5/catalog.json /privileged/environment/variants/cbf4353688/checker.py /privileged/environment/variants/a095640912/replay.py /privileged/environment/variants/1e747bd748/runtime.py /privileged/environment/variants/7f7dc0d3df/scene.py /privileged/environment/variants/4b094c4892/task.json /opt/tools/
ENV PYTHONPATH=/opt/tools
RUN mkdir -p /app/output
WORKDIR /app
