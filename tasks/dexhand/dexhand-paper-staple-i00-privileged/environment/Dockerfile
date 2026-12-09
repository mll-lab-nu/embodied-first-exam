FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:421f4fd15c878fb05ee19d66ae4b72a3cb5a4d880f6ec90e04f717ecf0120210
COPY . /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.15.0@sha256:cb3b42e9fa60b2f12c325a753e116d380d3ec3596e020c75ceb30a8b3365ec91 /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/environment/variants/c9cac0626c/catalog.json /privileged/environment/variants/a56051b1f3/checker.py /privileged/environment/variants/07358891b9/replay.py /privileged/environment/variants/156a7e18e3/runtime.py /privileged/environment/variants/fe81d9be06/scene.py /privileged/environment/variants/0e8bf25b97/task.json /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.15.0@sha256:cb3b42e9fa60b2f12c325a753e116d380d3ec3596e020c75ceb30a8b3365ec91 /privileged/environment/assets/stapler_base_shell.obj /privileged/environment/assets/stapler_handle_shell.obj /opt/tools/assets/
ENV PYTHONPATH=/opt/tools
RUN mkdir -p /app/output
WORKDIR /app
