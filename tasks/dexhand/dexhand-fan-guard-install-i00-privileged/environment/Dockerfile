FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:1d9b50d6c84a2a9cf88c1d637da56d2850ff109dc7125515d4b7e91028523b4f
COPY . /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.12.0@sha256:a9689ed5e49fec79b81a4ac388b862e754dea34d90a7cdecb044ed3c880ac472 /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/environment/variants/30f3278a0d/catalog.json /privileged/environment/variants/19a12120ad/checker.py /privileged/environment/geometry.py /privileged/environment/variants/d39773c9c8/replay.py /privileged/environment/variants/86f235c362/runtime.py /privileged/environment/variants/a37d85ac4b/scene.py /privileged/environment/variants/ff2ec99b2d/task.json /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.12.0@sha256:a9689ed5e49fec79b81a4ac388b862e754dea34d90a7cdecb044ed3c880ac472 /privileged/environment/assets/blade-0.stl /privileged/environment/assets/blade-1.stl /privileged/environment/assets/blade-2.stl /opt/tools/assets/
ENV PYTHONPATH=/opt/tools
RUN mkdir -p /app/output
WORKDIR /app
