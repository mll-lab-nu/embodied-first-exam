# Base image = ManiSkill 3.0.1 + SAPIEN 3.0.3 + libmypaint 1.6.1 (images/robopaint/). The agent's container holds the scene (the
# agent's copy of the frozen instance), the target picture, its licence notice and the tooling; Session.score() asks the `scorer`.
FROM ghcr.io/mll-lab-nu/efe:robopaint-0.2.0
COPY instance.json NOTICE-exemplar.md ARPHICPL.TXT /app/
COPY --from=ghcr.io/mll-lab-nu/efe:robopaint-pictures-files-0.1.0@sha256:3ce92526aa79918994ccb934390221e1dd6c3f4364109a40e5746140def6062e /kaishu-linfengguilong-i00/target.png /app/target.png
COPY --from=ghcr.io/mll-lab-nu/efe:robopaint-files-0.11.0@sha256:465840c29a3ca0ebec2a049e20a3df6b63a3fdbb0c87d3b050cd7b1f08a9df75 /rcb_brush.py /opt/tools/rcb_brush.py
RUN uv pip uninstall --python /opt/venv/bin/python svgpathtools && mkdir -p /app/output
ENV PYTHONPATH=/opt/tools
WORKDIR /app
