# The player's container: no simulator, only Python with the standard client pins and the generic `game`
# command of the core (core/game.py, the sport's shortcuts filled in by tools/generate.py).
FROM docker.io/library/python:3.12.14-slim@sha256:f77ac9e44ae96ef2c90b8053ea08c31f8be030f824196b0ae4db6d462c84e51f
COPY client-requirements.txt /opt/client-requirements.txt
RUN pip install --no-cache-dir -r /opt/client-requirements.txt
COPY --from=ghcr.io/mll-lab-nu/efe:embodied-olympics-match-files-0.5.2@sha256:9ddd7d2bdf7763a903fb7cb1d23862ab8cc7ebb2f81f582d9ba5b49a4e4e49e8 /standard-realtime/environment/game /usr/local/bin/game
RUN chmod +x /usr/local/bin/game && mkdir -p /app/output
# the eai-standard/3.0 client (docs/protocol/eai-standard.md): `from rcb_client import Robot`
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.12.0@sha256:432db3838ca899bb1258bddc0407e10a9f20e72535a9ca5ca323bbced44a128f /rcb1.py /realtime/rcb_client.py /opt/tools/
ENV PYTHONPATH=/opt/tools
# the robot's MCP tools (docs/protocol/eai-standard.md "MCP tools"): the server Harbor starts, efe-robot
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.12.0@sha256:432db3838ca899bb1258bddc0407e10a9f20e72535a9ca5ca323bbced44a128f /mcp/server.py /mcp/rcb_tools.py /mcp/schema.py /mcp/workspace.py /mcp/suites.py /opt/tools/efe_mcp/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.12.0@sha256:432db3838ca899bb1258bddc0407e10a9f20e72535a9ca5ca323bbced44a128f /mcp/schema/tools.json /opt/tools/efe_mcp/schema/
COPY efe_mcp /opt/tools/efe_mcp
# sport.toml [seat] / [seat.high]: the player image's extras for this task
RUN pip install --no-cache-dir -c /opt/client-requirements.txt opencv-python-headless==5.0.0.93 && pip check
ENV SEAT=A
ENV SIM_URL=http://localhost:8000
WORKDIR /app
