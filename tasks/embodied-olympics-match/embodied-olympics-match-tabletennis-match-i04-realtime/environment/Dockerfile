# The player's container: no simulator, only Python with the standard client pins and the generic `game`
# command of the core (core/game.py, the sport's shortcuts filled in by tools/generate.py).
# The `game` command made executable in a stage of its own: the final image runs no command on a task's file
FROM docker.io/library/python:3.12.14-slim@sha256:f77ac9e44ae96ef2c90b8053ea08c31f8be030f824196b0ae4db6d462c84e51f AS game-command
COPY --from=ghcr.io/mll-lab-nu/efe:embodied-olympics-match-files-0.5.5@sha256:6a2551d3ebc4c521a4e8138c0b085c3b901af9fcacd3fef8537787de43b20246 /standard-realtime/environment/game /usr/local/bin/game
RUN chmod 755 /usr/local/bin/game

FROM docker.io/library/python:3.12.14-slim@sha256:f77ac9e44ae96ef2c90b8053ea08c31f8be030f824196b0ae4db6d462c84e51f
RUN pip install --no-cache-dir certifi==2026.10.18 charset-normalizer==3.5.2 idna==3.20 numpy==2.5.3 pillow==13.0.0 requests==2.34.2 scipy==1.18.1 urllib3==2.8.0
RUN mkdir -p /app/output
COPY --from=game-command /usr/local/bin/game /usr/local/bin/game
# the eai-standard/3.0 client (docs/protocol/eai-standard.md): `from rcb_client import Robot`
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.16.0@sha256:311755b2fef8b2f2f80c2ddcda229edae3013eff88a5a0355df6e195c68fb636 /rcb1.py /realtime/rcb_client.py /opt/tools/
ENV PYTHONPATH=/opt/tools
# the robot's MCP tools (docs/protocol/eai-standard.md "MCP tools"): the server Harbor starts, efe-robot
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.16.0@sha256:311755b2fef8b2f2f80c2ddcda229edae3013eff88a5a0355df6e195c68fb636 /mcp/server.py /mcp/rcb_tools.py /mcp/schema.py /mcp/workspace.py /mcp/suites.py /opt/tools/efe_mcp/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.16.0@sha256:311755b2fef8b2f2f80c2ddcda229edae3013eff88a5a0355df6e195c68fb636 /mcp/schema/tools.json /opt/tools/efe_mcp/schema/
COPY efe_mcp /opt/tools/efe_mcp
# sport.toml [seat] / [seat.high]: the player image's extras for this task
RUN pip install --no-cache-dir certifi==2026.10.18 charset-normalizer==3.5.2 idna==3.20 numpy==2.5.3 pillow==13.0.0 requests==2.34.2 scipy==1.18.1 urllib3==2.8.0 opencv-python-headless==5.0.0.93 && pip check
ENV SEAT=A
ENV SIM_URL=http://localhost:8000
WORKDIR /app
