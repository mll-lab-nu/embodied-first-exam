FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:421f4fd15c878fb05ee19d66ae4b72a3cb5a4d880f6ec90e04f717ecf0120210
COPY . /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.15.0@sha256:cb3b42e9fa60b2f12c325a753e116d380d3ec3596e020c75ceb30a8b3365ec91 /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/environment/arm_rig.py /privileged/environment/variants/ce70b80249/catalog.json /privileged/environment/variants/db62adcc72/checker.py /privileged/environment/variants/a4fed8da05/replay.py /privileged/environment/variants/40dab8e745/runtime.py /privileged/environment/variants/52e2e2ab76/scene.py /privileged/environment/variants/f5ea154164/task.json /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.15.0@sha256:cb3b42e9fa60b2f12c325a753e116d380d3ec3596e020c75ceb30a8b3365ec91 /privileged/environment/assets/vacuum_scene.xml /opt/tools/assets/vacuum_scene.xml
ENV PYTHONPATH=/opt/tools
RUN mkdir -p /app/output
WORKDIR /app
