FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:421f4fd15c878fb05ee19d66ae4b72a3cb5a4d880f6ec90e04f717ecf0120210
COPY . /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.15.0@sha256:cb3b42e9fa60b2f12c325a753e116d380d3ec3596e020c75ceb30a8b3365ec91 /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/environment/variants/5c81134fa8/catalog.json /privileged/environment/variants/7e6a0f0e2c/checker.py /privileged/environment/variants/31d997b9fa/replay.py /privileged/environment/variants/782ace114c/runtime.py /privileged/environment/variants/12d1aa1da3/scene.py /privileged/environment/variants/085bd35705/task.json /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.15.0@sha256:cb3b42e9fa60b2f12c325a753e116d380d3ec3596e020c75ceb30a8b3365ec91 /privileged/environment/assets/rosle-bowl-original.obj /privileged/environment/assets/rosle-whisk-wires-original.obj /opt/tools/assets/
ENV PYTHONPATH=/opt/tools
RUN mkdir -p /app/output
WORKDIR /app
