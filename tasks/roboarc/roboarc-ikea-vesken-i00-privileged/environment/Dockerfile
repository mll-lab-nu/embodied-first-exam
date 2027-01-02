# Base image = plain MuJoCo 3.14.0 and the IKEA scenes (images/ikea-mujoco/). Everything task-specific is copied here.
FROM ghcr.io/mll-lab-nu/efe:ikea-mujoco-0.4.0
RUN mkdir -p /app/output
COPY --from=ghcr.io/mll-lab-nu/efe:ikea-mujoco-files-0.10.1@sha256:86e4239a3c74dc961f8419519b667d8d78f5e986c6d05dccf3f52ca50a8d4b96 /privileged/environment/rcb_ikea.py /opt/tools/rcb_ikea.py
ENV PYTHONPATH=/opt/tools
WORKDIR /app
