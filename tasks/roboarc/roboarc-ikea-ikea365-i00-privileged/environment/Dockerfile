# Base image = plain MuJoCo 3.14.0 and the IKEA scenes (images/ikea-mujoco/). Everything task-specific is copied here.
FROM ghcr.io/mll-lab-nu/efe:ikea-mujoco-yam-0.1.0@sha256:119313e739db7472e7ef42cd2db0a2bb7fa9ea943e5402dd9a3b49d85f4e2384
COPY --from=ghcr.io/mll-lab-nu/efe:ikea-mujoco-files-0.9.0@sha256:f87de91ca30f2e8a2acd5fa71834dbb923b70c14bd239f71a7fce8be50e3b403 /privileged/environment/rcb_ikea.py /opt/tools/rcb_ikea.py
ENV PYTHONPATH=/opt/tools
RUN mkdir -p /app/output
WORKDIR /app
