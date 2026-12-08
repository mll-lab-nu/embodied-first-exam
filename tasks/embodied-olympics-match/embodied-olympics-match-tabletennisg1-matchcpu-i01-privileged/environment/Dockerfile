# The privileged twin's development container: the sim service's image (the formal match's Python, MuJoCo 3.3.7 and
# NumPy builds: docs/protocol/invariants.md H.7) with a full copy of the simulator at /opt/fullsim (the sim tree /srv, the seat's robot
# toolkit in sport/seat included, plus tools/g1tt_priv: the formal match's runner) and the rules (the seat's
# /opt/rules/RULES.md, copied from the seat image).
FROM ghcr.io/mll-lab-nu/efe:embodied-olympics-match-tabletennisg1-0.1.1@sha256:4b6adefc7c8be8e548691e2cd7463dc7658d0d0b8e18e049b6aacdcbd29220ec
RUN cp -a /srv /opt/fullsim && mkdir -p /opt/fullsim/tools /app/output
COPY g1tt_priv/ /opt/fullsim/tools/g1tt_priv/
COPY rules/ /opt/rules/
ENV PYTHONPATH=/opt/fullsim PYTHONDONTWRITEBYTECODE=1 MUJOCO_GL=osmesa PYOPENGL_PLATFORM=osmesa OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
RUN chmod -R a+rX /opt/fullsim /opt/rules
WORKDIR /app
