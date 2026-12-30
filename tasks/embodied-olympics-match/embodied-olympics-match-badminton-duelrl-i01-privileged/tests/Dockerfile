# The image the realtime twin's sim service runs (the same Python, MuJoCo and NumPy builds): the privileged
# twin replays the same frozen instance on the same simulator binaries (docs/protocol/invariants.md H.7).
# This task's files, laid out with their permissions in a stage of their own: every task of a simulator then runs the same
# image, its base, with only files added (docs/protocol/tasks.md, "One image per suite").
FROM ghcr.io/mll-lab-nu/efe:embodied-olympics-match-0.1.0@sha256:99255569bf68bcf27f4e4867b58bad55c1d54fe73281920882e97c310836b6c7 AS laid-out
COPY trusted/ /opt/trusted/
COPY dev/ /opt/dev/
RUN chmod 700 /opt/trusted && chmod -R a-w /opt/dev && chmod -R a+rX /opt/dev \
    && mkdir -p /logs/verifier && chmod 700 /logs/verifier
RUN mkdir -p /stage/opt && mv /opt/trusted /stage/opt/trusted && mkdir -p /stage/opt && mv /opt/dev /stage/opt/dev && mkdir -p /stage && mv /logs /stage/logs

FROM ghcr.io/mll-lab-nu/efe:embodied-olympics-match-0.1.0@sha256:99255569bf68bcf27f4e4867b58bad55c1d54fe73281920882e97c310836b6c7
ENV MUJOCO_GL=disable PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
COPY --from=laid-out /stage/ /
COPY match_instance.json test.sh grade.py /tests/
COPY --from=ghcr.io/mll-lab-nu/efe:embodied-olympics-match-files-0.5.5@sha256:6a2551d3ebc4c521a4e8138c0b085c3b901af9fcacd3fef8537787de43b20246 /privileged/tests/grade.py /tests/grade_generic.py
WORKDIR /opt/trusted
# resources (docs/protocol/resources.md) # rcb-monitor
COPY --from=ghcr.io/mll-lab-nu/efe:monitor-0.5.0@sha256:ecc5f24f1516ca11711d7c2d3ac07c89f79cd9220812c1244498ec71e352402a /opt/rcb_monitor/rcb_limits.py /tests/rcb_limits.py
COPY rcb_limits.json /tests/rcb_limits.json
