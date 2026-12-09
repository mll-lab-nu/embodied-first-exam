FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:421f4fd15c878fb05ee19d66ae4b72a3cb5a4d880f6ec90e04f717ecf0120210
COPY . /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.15.0@sha256:cb3b42e9fa60b2f12c325a753e116d380d3ec3596e020c75ceb30a8b3365ec91 /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/environment/variants/3594b129fd/catalog.json /privileged/environment/variants/cbf4353688/checker.py /privileged/environment/variants/a095640912/replay.py /privileged/environment/variants/cebe64849c/runtime.py /privileged/environment/variants/a8bc8f44f3/scene.py /privileged/environment/variants/288f6695b1/task.json /opt/tools/
ENV PYTHONPATH=/opt/tools
RUN mkdir -p /app/output
WORKDIR /app
