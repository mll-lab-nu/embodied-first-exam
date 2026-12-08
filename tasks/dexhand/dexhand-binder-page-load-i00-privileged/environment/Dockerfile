FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:1d9b50d6c84a2a9cf88c1d637da56d2850ff109dc7125515d4b7e91028523b4f
COPY . /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.12.0@sha256:a9689ed5e49fec79b81a4ac388b862e754dea34d90a7cdecb044ed3c880ac472 /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/environment/variants/775bb666f5/catalog.json /privileged/environment/variants/cbf4353688/checker.py /privileged/environment/variants/a095640912/replay.py /privileged/environment/variants/cebe64849c/runtime.py /privileged/environment/variants/356ac36394/scene.py /privileged/environment/variants/4b094c4892/task.json /opt/tools/
ENV PYTHONPATH=/opt/tools
RUN mkdir -p /app/output
WORKDIR /app
