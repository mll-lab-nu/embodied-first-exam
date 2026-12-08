FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0
COPY . /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.12.0@sha256:6f701a8f0874120fb37f1048264fcdfdbf7076e5252183fdcd45b4f8af1389a1 /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/environment/variants/30f3278a0d/catalog.json /privileged/environment/variants/19a12120ad/checker.py /privileged/environment/geometry.py /privileged/environment/variants/d39773c9c8/replay.py /privileged/environment/variants/0c484dfff1/runtime.py /privileged/environment/variants/a37d85ac4b/scene.py /privileged/environment/variants/ff2ec99b2d/task.json /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.12.0@sha256:6f701a8f0874120fb37f1048264fcdfdbf7076e5252183fdcd45b4f8af1389a1 /privileged/environment/assets/blade-0.stl /privileged/environment/assets/blade-1.stl /privileged/environment/assets/blade-2.stl /opt/tools/assets/
ENV PYTHONPATH=/opt/tools
RUN mkdir -p /app/output
WORKDIR /app
