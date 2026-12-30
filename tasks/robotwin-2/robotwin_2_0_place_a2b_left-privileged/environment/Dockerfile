# Base image = RoboTwin 2.0 environment (see images/robotwin/). Everything task-specific is copied here.
FROM ghcr.io/mll-lab-nu/efe:robotwin-0.1.2
RUN mkdir -p /app/output
COPY instance.json /app/instance.json
COPY rcb_traj.py /opt/tools/rcb_traj.py
ENV PYTHONPATH=/opt/tools:/opt/RoboTwin
WORKDIR /app
