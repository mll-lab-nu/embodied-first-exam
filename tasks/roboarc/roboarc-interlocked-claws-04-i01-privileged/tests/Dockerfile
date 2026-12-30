# Separate verifier sandbox (docs/protocol/tasks.md#grading): the same simulator image with the verifier's own copies of the
# tooling and the frozen instance baked in. Nothing the agent did in its container reaches this one — Harbor
# uploads only the declared artifacts (/app/output/), so a patched success check or a swapped interpreter in
# the agent container cannot influence the verdict.
# The task's own frozen instance, from the image (images/roboarc/assets.json), checked against runtime_binding.json
FROM ghcr.io/mll-lab-nu/efe:roboarc-0.2.0 AS instance
COPY runtime_binding.json /tests/runtime_binding.json
RUN python /opt/robotangle/stage_instance.py interlocked-claws-04-i01 /tests

# Every RoboARC task runs this image: the instances of all tasks are removed, then this task's own is copied in
FROM ghcr.io/mll-lab-nu/efe:roboarc-0.2.0
RUN rm -rf /opt/robotangle/instances
RUN mkdir -p /app/output /logs/verifier
COPY --from=instance /tests/ /tests/
# MuJoCo task: numpy / OpenBLAS SIMD masking, so every CPU class generates the frozen bytes
ENV NPY_DISABLE_CPU_FEATURES=AVX512F,AVX512CD,AVX512_SKX,AVX512_CLX,AVX512_CNL,AVX512_ICL,AVX512_SPR OPENBLAS_CORETYPE=Haswell
COPY grade.py test.sh /tests/
COPY --from=ghcr.io/mll-lab-nu/efe:roboarc-files-0.11.0@sha256:e77641898661e10864ea72f4a5c2391adc2463ff00eb34dba57932960c7d2a4e /rcb_topogym.py /tests/rcb_topogym.py
COPY --from=ghcr.io/mll-lab-nu/efe:roboarc-files-0.11.0@sha256:e77641898661e10864ea72f4a5c2391adc2463ff00eb34dba57932960c7d2a4e /render_bridge.py /tests/render_bridge.py
COPY --from=ghcr.io/mll-lab-nu/efe:roboarc-files-0.11.0@sha256:e77641898661e10864ea72f4a5c2391adc2463ff00eb34dba57932960c7d2a4e /nyx_direct.py /tests/nyx_direct.py
ENV PYTHONPATH=/tests:/opt/topogym
# the longest trajectory the verifier replays within its timeout
ENV RCB_MAX_STEPS=200000 RCB_VERIFIER_BUDGET_S=45000
WORKDIR /tests
# resources (docs/protocol/resources.md) # rcb-monitor
COPY --from=ghcr.io/mll-lab-nu/efe:monitor-0.5.0@sha256:ecc5f24f1516ca11711d7c2d3ac07c89f79cd9220812c1244498ec71e352402a /opt/rcb_monitor/rcb_limits.py /tests/rcb_limits.py
COPY rcb_limits.json /tests/rcb_limits.json
