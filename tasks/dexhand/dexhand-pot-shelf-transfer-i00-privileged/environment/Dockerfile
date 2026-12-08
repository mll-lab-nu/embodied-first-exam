FROM ghcr.io/mll-lab-nu/efe:dexhand-0.2.0@sha256:0d42994b83d95ab5301c592b35586550c9ee426490115e4b43f3b8cf8cc43350
COPY . /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.12.0@sha256:a9689ed5e49fec79b81a4ac388b862e754dea34d90a7cdecb044ed3c880ac472 /privileged/environment/hands.py /privileged/environment/variants/c655c8f528/catalog.json /privileged/environment/variants/224ae0a903/replay.py /privileged/environment/variants/c8196a34ef/runtime.py /privileged/environment/variants/daacb059fc/task.json /opt/tools/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.12.0@sha256:a9689ed5e49fec79b81a4ac388b862e754dea34d90a7cdecb044ed3c880ac472 /privileged/environment/assets/variants/c3c6de27f8/manifest.json /privileged/environment/assets/pot_sharpa.xml /privileged/environment/assets/reset.json /opt/tools/assets/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.12.0@sha256:a9689ed5e49fec79b81a4ac388b862e754dea34d90a7cdecb044ed3c880ac472 /privileged/environment/assets/pot/pot_0.stl /privileged/environment/assets/pot/pot_1.stl /privileged/environment/assets/pot/pot_4.stl /privileged/environment/assets/pot/pot_5.stl /privileged/environment/assets/pot/pot_6.stl /opt/tools/assets/pot/
ENV PYTHONPATH=/opt/tools
RUN mkdir -p /app/output
WORKDIR /app
