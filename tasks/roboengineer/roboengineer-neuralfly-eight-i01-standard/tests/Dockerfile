FROM docker.io/library/python:3.12.14-slim@sha256:f77ac9e44ae96ef2c90b8053ea08c31f8be030f824196b0ae4db6d462c84e51f
LABEL roboengineer.instance_sha256="62d668f157448c6b06a59de6ed3946dd9cba9432fbc7fd367a58e60a09733ae4"
COPY test.sh instance.json /tests/
COPY --from=ghcr.io/mll-lab-nu/efe:roboengineer-files-0.5.0@sha256:ddb7a881884e8c9639e07a62e4b97a117fb6e94282475b6a986b2f04baf06d0e /standard/tests/grade.py /tests/grade.py
RUN echo '62d668f157448c6b06a59de6ed3946dd9cba9432fbc7fd367a58e60a09733ae4  /tests/instance.json' | sha256sum -c - && chmod +x /tests/test.sh
# resources (docs/protocol/resources.md) # rcb-monitor
COPY --from=ghcr.io/mll-lab-nu/efe:monitor-0.5.0@sha256:ecc5f24f1516ca11711d7c2d3ac07c89f79cd9220812c1244498ec71e352402a /opt/rcb_monitor/rcb_limits.py /tests/rcb_limits.py
COPY rcb_limits.json /tests/rcb_limits.json
