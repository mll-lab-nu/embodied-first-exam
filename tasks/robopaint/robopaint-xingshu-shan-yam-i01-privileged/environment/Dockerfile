# Base image = ManiSkill 3.0.1 + SAPIEN 3.0.3 + libmypaint 1.6.1 (images/robopaint/). The agent's container holds the scene (the
# agent's copy of the frozen instance), the target picture, its licence notice and the tooling with the I2RT YAM's model
# (robot/: URDF, SRDF, meshes); Session.score() asks the `scorer`.
FROM ghcr.io/mll-lab-nu/efe:robopaint-0.2.0
COPY instance.json NOTICE-exemplar.md /app/
COPY --from=ghcr.io/mll-lab-nu/efe:robopaint-pictures-files-0.1.0@sha256:3ce92526aa79918994ccb934390221e1dd6c3f4364109a40e5746140def6062e /xingshu-shan-i00/target.png /app/target.png
COPY --from=ghcr.io/mll-lab-nu/efe:robopaint-yam-files-0.1.0@sha256:0bcc11d2d5d8de940cccc4bf01e49c2ce7ebe60019bdc552df1714bc214ff00d /rcb_brush.py /opt/tools/rcb_brush.py
COPY --from=ghcr.io/mll-lab-nu/efe:robopaint-yam-files-0.1.0@sha256:0bcc11d2d5d8de940cccc4bf01e49c2ce7ebe60019bdc552df1714bc214ff00d /robot/ /opt/tools/robot/
RUN uv pip uninstall --python /opt/venv/bin/python svgpathtools && mkdir -p /app/output
ENV PYTHONPATH=/opt/tools
WORKDIR /app
