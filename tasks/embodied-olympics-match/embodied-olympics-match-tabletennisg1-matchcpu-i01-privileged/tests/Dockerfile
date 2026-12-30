# The privileged twin's verifier: the sim service's image; the trusted simulator (root only) and a public read-only
# copy for the program (/opt/dev), both the image's own /srv plus tools/g1tt_priv.
# This task's files, laid out with their permissions in a stage of their own: every task of a simulator then runs the same
# image, its base, with only files added (docs/protocol/tasks.md, "One image per suite").
FROM ghcr.io/mll-lab-nu/efe:embodied-olympics-match-tabletennisg1-0.1.1@sha256:4b6adefc7c8be8e548691e2cd7463dc7658d0d0b8e18e049b6aacdcbd29220ec AS laid-out
RUN mkdir -p /opt/trusted && cp -a /srv /opt/trusted/sim && cp -a /srv /opt/dev && mkdir -p /opt/trusted/sim/tools /opt/dev/tools
COPY g1tt_priv/ /opt/trusted/sim/tools/g1tt_priv/
COPY g1tt_priv/ /opt/dev/tools/g1tt_priv/
COPY formal.py /opt/trusted/formal.py
RUN chmod 700 /opt/trusted && chmod -R a-w,a+rX /opt/dev && mkdir -p /logs/verifier
RUN mkdir -p /stage/opt && mv /opt/trusted /stage/opt/trusted && mkdir -p /stage/opt && mv /opt/dev /stage/opt/dev && mkdir -p /stage && mv /logs /stage/logs

FROM ghcr.io/mll-lab-nu/efe:embodied-olympics-match-tabletennisg1-0.1.1@sha256:4b6adefc7c8be8e548691e2cd7463dc7658d0d0b8e18e049b6aacdcbd29220ec
ENV PYTHONDONTWRITEBYTECODE=1 MUJOCO_GL=osmesa PYOPENGL_PLATFORM=osmesa OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
COPY --from=laid-out /stage/ /
COPY match_instance.json test.sh /tests/
WORKDIR /opt/trusted
# resources (docs/protocol/resources.md) # rcb-monitor
COPY --from=ghcr.io/mll-lab-nu/efe:monitor-0.5.0@sha256:ecc5f24f1516ca11711d7c2d3ac07c89f79cd9220812c1244498ec71e352402a /opt/rcb_monitor/rcb_limits.py /tests/rcb_limits.py
COPY rcb_limits.json /tests/rcb_limits.json
