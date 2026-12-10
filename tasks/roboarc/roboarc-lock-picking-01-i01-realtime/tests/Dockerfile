# Separate verifier sandbox: grades the sim service's own artifacts; needs nothing but python (the shared client base).
FROM docker.io/library/python:3.12.14-slim@sha256:f77ac9e44ae96ef2c90b8053ea08c31f8be030f824196b0ae4db6d462c84e51f
COPY test.sh /tests/test.sh
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.10.1@sha256:88530823e5b6141122a66d9910c877a967db2e0b43c84b41ee6b046fe44d549e /sidecar/grade.py /tests/rcb_grade.py
COPY --from=ghcr.io/mll-lab-nu/efe:roboarc-realtime-files-0.1.1@sha256:48cbbbea55e9288fe3d74ba4cd68418792d469347ca6b6e34c80fa1fba9472ba /tests/grade.py /tests/grade.py
RUN chmod +x /tests/test.sh
# resources (docs/protocol/resources.md) # rcb-monitor
COPY --from=ghcr.io/mll-lab-nu/efe:monitor-0.5.0@sha256:ecc5f24f1516ca11711d7c2d3ac07c89f79cd9220812c1244498ec71e352402a /opt/rcb_monitor/rcb_limits.py /tests/rcb_limits.py
COPY rcb_limits.json /tests/rcb_limits.json
