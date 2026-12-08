FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:1d9b50d6c84a2a9cf88c1d637da56d2850ff109dc7125515d4b7e91028523b4f
COPY . /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.12.0@sha256:a9689ed5e49fec79b81a4ac388b862e754dea34d90a7cdecb044ed3c880ac472 /privileged/environment/variants/438e086bab/catalog.json /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/environment/variants/8d16b712c9/replay.py /privileged/environment/variants/5f50554d3d/runtime.py /privileged/environment/variants/e4c112f4aa/scene.py /privileged/environment/variants/e9fea04873/task.json /opt/tools/
ENV PYTHONPATH=/opt/tools
RUN mkdir -p /app/output
WORKDIR /app
