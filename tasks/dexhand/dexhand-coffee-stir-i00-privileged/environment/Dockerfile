FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:421f4fd15c878fb05ee19d66ae4b72a3cb5a4d880f6ec90e04f717ecf0120210
COPY . /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.16.0@sha256:5ccd86c85be977adfc4931ff72642c44432d00137f9b1001916074bc5b7cf67b /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/environment/variants/66d3888c72/catalog.json /privileged/environment/variants/264b8c2a82/checker.py /privileged/environment/variants/733e206b6d/replay.py /privileged/environment/variants/ac065ff4a4/runtime.py /privileged/environment/variants/e1a46c4fc7/scene.py /privileged/environment/variants/a3bc0e41db/task.json /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.16.0@sha256:5ccd86c85be977adfc4931ff72642c44432d00137f9b1001916074bc5b7cf67b /privileged/environment/assets/cup.obj /privileged/environment/assets/spoon.obj /opt/tools/assets/
ENV PYTHONPATH=/opt/tools
RUN mkdir -p /app/output
WORKDIR /app
