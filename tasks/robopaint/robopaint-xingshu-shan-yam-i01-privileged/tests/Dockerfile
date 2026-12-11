# Separate verifier sandbox (docs/protocol/tasks.md#grading): the same simulator image with the verifier's own copies of the tooling and the graders'
# frozen instance (+ the target picture and its licence) baked in. Nothing the agent did in its container reaches this one — Harbor
# uploads only the declared artifacts (/app/output/), so a patched scorer or a swapped interpreter cannot influence the verdict.
FROM ghcr.io/mll-lab-nu/efe:robopaint-0.2.0
COPY instance.json test.sh NOTICE-exemplar.md /tests/
COPY --from=ghcr.io/mll-lab-nu/efe:robopaint-pictures-files-0.1.0@sha256:3ce92526aa79918994ccb934390221e1dd6c3f4364109a40e5746140def6062e /xingshu-shan-i00/target.png /tests/target.png
COPY --from=ghcr.io/mll-lab-nu/efe:robopaint-yam-files-0.1.0@sha256:0bcc11d2d5d8de940cccc4bf01e49c2ce7ebe60019bdc552df1714bc214ff00d /privileged/grade.py /tests/grade.py
COPY --from=ghcr.io/mll-lab-nu/efe:robopaint-yam-files-0.1.0@sha256:0bcc11d2d5d8de940cccc4bf01e49c2ce7ebe60019bdc552df1714bc214ff00d /rcb_brush.py /tests/rcb_brush.py
COPY --from=ghcr.io/mll-lab-nu/efe:robopaint-yam-files-0.1.0@sha256:0bcc11d2d5d8de940cccc4bf01e49c2ce7ebe60019bdc552df1714bc214ff00d /rcb_brush_score.py /tests/rcb_brush_score.py
COPY --from=ghcr.io/mll-lab-nu/efe:robopaint-yam-files-0.1.0@sha256:0bcc11d2d5d8de940cccc4bf01e49c2ce7ebe60019bdc552df1714bc214ff00d /rcb_brush_strict.py /tests/rcb_brush_strict.py
COPY --from=ghcr.io/mll-lab-nu/efe:robopaint-yam-files-0.1.0@sha256:0bcc11d2d5d8de940cccc4bf01e49c2ce7ebe60019bdc552df1714bc214ff00d /robot/ /tests/robot/
RUN chmod +x /tests/test.sh && mkdir -p /app/output /logs/verifier
ENV PYTHONPATH=/tests
WORKDIR /tests
# resources (docs/protocol/resources.md) # rcb-monitor
COPY --from=ghcr.io/mll-lab-nu/efe:monitor-0.5.0@sha256:ecc5f24f1516ca11711d7c2d3ac07c89f79cd9220812c1244498ec71e352402a /opt/rcb_monitor/rcb_limits.py /tests/rcb_limits.py
COPY rcb_limits.json /tests/rcb_limits.json
