FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:421f4fd15c878fb05ee19d66ae4b72a3cb5a4d880f6ec90e04f717ecf0120210
COPY . /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.18.0@sha256:beca27e531ad141f382b6e4c8fed20465828094a7a59f59e6627305c861ea170 /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/environment/variants/27398cdb37/catalog.json /privileged/environment/variants/bd227f1806/checker.py /privileged/environment/variants/bdf238e7c5/replay.py /privileged/environment/variants/1cf8b45191/runtime.py /privileged/environment/variants/4f9bf3f4ee/scene.py /privileged/environment/variants/e7bd011fcc/task.json /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.18.0@sha256:beca27e531ad141f382b6e4c8fed20465828094a7a59f59e6627305c861ea170 /privileged/environment/assets/sharpa_bimanual_hands.xml /privileged/environment/assets/t48_tray_glasses.xml /opt/tools/assets/
ENV PYTHONPATH=/opt/tools
RUN mkdir -p /app/output
WORKDIR /app
