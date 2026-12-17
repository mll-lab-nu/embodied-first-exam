# Base image = plain MuJoCo 3.14.0 and the IKEA scenes (images/ikea-mujoco/). Everything task-specific is copied here.
FROM ghcr.io/mll-lab-nu/efe:ikea-mujoco-0.4.0
COPY --from=ghcr.io/mll-lab-nu/efe:ikea-mujoco-files-0.10.0@sha256:232455ff90fbdfb3d01c54e1a0a1aec744d692d7341a70a4bd811bc4b5d764a8 /privileged/environment/rcb_ikea.py /opt/tools/rcb_ikea.py
ENV PYTHONPATH=/opt/tools
RUN mkdir -p /app/output
WORKDIR /app
