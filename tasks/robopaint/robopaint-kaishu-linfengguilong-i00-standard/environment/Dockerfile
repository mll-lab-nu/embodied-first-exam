# Standard mode: the agent container has NO simulator, no brush model and no tooling — only Python, the client, the target picture
# (target.png) and its licence notice. Base image and pip pins: the one client base of every standard task
# (embodied_first_exam/standard/client.env, client-requirements.txt; written by the generator).
FROM docker.io/library/python:3.12.14-slim@sha256:f77ac9e44ae96ef2c90b8053ea08c31f8be030f824196b0ae4db6d462c84e51f
RUN pip install --no-cache-dir certifi==2026.7.22 charset-normalizer==3.5.2 idna==3.20 numpy==2.5.3 pillow==12.3.0 requests==2.34.2 scipy==1.18.1 urllib3==2.8.0
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.10.1@sha256:88530823e5b6141122a66d9910c877a967db2e0b43c84b41ee6b046fe44d549e /rcb_client.py /rcb1.py /opt/tools/
COPY ARPHICPL.TXT NOTICE-exemplar.md /app/
COPY --from=ghcr.io/mll-lab-nu/efe:robopaint-pictures-files-0.1.0@sha256:3ce92526aa79918994ccb934390221e1dd6c3f4364109a40e5746140def6062e /kaishu-linfengguilong-i00/target.png /app/target.png
ENV PYTHONPATH=/opt/tools
# the robot's MCP tools (docs/protocol/eai-standard.md "MCP tools"): the server Harbor starts, efe-robot
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.10.1@sha256:88530823e5b6141122a66d9910c877a967db2e0b43c84b41ee6b046fe44d549e /mcp/server.py /mcp/rcb_tools.py /mcp/schema.py /mcp/workspace.py /opt/tools/efe_mcp/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.10.1@sha256:88530823e5b6141122a66d9910c877a967db2e0b43c84b41ee6b046fe44d549e /mcp/schema/tools.json /opt/tools/efe_mcp/schema/
COPY efe_mcp /opt/tools/efe_mcp
RUN mkdir -p /app/output
WORKDIR /app
