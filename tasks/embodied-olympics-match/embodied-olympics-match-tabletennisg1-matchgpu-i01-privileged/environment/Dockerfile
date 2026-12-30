# The privileged twin's development container: the sim service's image (the formal match's Python, MuJoCo 3.3.7 and
# NumPy builds: docs/protocol/invariants.md H.7) with a full copy of the simulator at /opt/fullsim (the sim tree /srv, the seat's robot
# toolkit in sport/seat included, plus tools/g1tt_priv: the formal match's runner) and the rules (the seat's
# /opt/rules/RULES.md, copied from the seat image); and the seat image's GPU training kit: /opt/train, the kit's modules /opt/robot/lib, the twin's model and chain /opt/ro.
# This task's files, laid out with their permissions in a stage of their own: every task of a simulator then runs the same
# image, its base, with only files added (docs/protocol/tasks.md, "One image per suite").
FROM ghcr.io/mll-lab-nu/efe:embodied-olympics-match-tabletennisg1-0.1.1@sha256:4b6adefc7c8be8e548691e2cd7463dc7658d0d0b8e18e049b6aacdcbd29220ec AS laid-out
RUN cp -a /srv /opt/fullsim && mkdir -p /opt/fullsim/tools /app/output
COPY g1tt_priv/ /opt/fullsim/tools/g1tt_priv/
COPY rules/ /opt/rules/
COPY --from=ghcr.io/mll-lab-nu/efe:embodied-olympics-match-tabletennisg1-seat-0.1.2@sha256:139d3d8e81d2ecca35e7ecf28f4e1c1ecacc970163caab87482a1c901698a094 /opt/train /opt/train
COPY --from=ghcr.io/mll-lab-nu/efe:embodied-olympics-match-tabletennisg1-seat-0.1.2@sha256:139d3d8e81d2ecca35e7ecf28f4e1c1ecacc970163caab87482a1c901698a094 /opt/robot /opt/robot
COPY --from=ghcr.io/mll-lab-nu/efe:embodied-olympics-match-tabletennisg1-seat-0.1.2@sha256:139d3d8e81d2ecca35e7ecf28f4e1c1ecacc970163caab87482a1c901698a094 /opt/ro /opt/ro
RUN chmod -R a+rX /opt/fullsim /opt/rules
RUN mkdir -p /stage/opt && mv /opt/fullsim /stage/opt/fullsim && mkdir -p /stage && mv /app /stage/app && mkdir -p /stage/opt && mv /opt/rules /stage/opt/rules

FROM ghcr.io/mll-lab-nu/efe:embodied-olympics-match-tabletennisg1-0.1.1@sha256:4b6adefc7c8be8e548691e2cd7463dc7658d0d0b8e18e049b6aacdcbd29220ec
ENV WARP_CACHE_PATH=/tmp/warp-cache
ENV PYTHONPATH=/opt/fullsim PYTHONDONTWRITEBYTECODE=1 MUJOCO_GL=osmesa PYOPENGL_PLATFORM=osmesa OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
COPY --from=laid-out /stage/ /
WORKDIR /app
