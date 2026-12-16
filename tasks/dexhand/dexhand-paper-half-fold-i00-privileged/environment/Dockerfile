FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:421f4fd15c878fb05ee19d66ae4b72a3cb5a4d880f6ec90e04f717ecf0120210
COPY . /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.16.0@sha256:5ccd86c85be977adfc4931ff72642c44432d00137f9b1001916074bc5b7cf67b /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/environment/variants/c6dfbef49e/catalog.json /privileged/environment/variants/b07fb1f7c2/replay.py /privileged/environment/variants/1b42064423/runtime.py /privileged/environment/scene_sharpa.xml /privileged/environment/shell.py /opt/tools/
ENV PYTHONPATH=/opt/tools
RUN mkdir -p /app/output
WORKDIR /app
