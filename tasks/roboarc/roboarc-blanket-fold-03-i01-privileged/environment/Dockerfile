# Base image = TopoGym's simulator (see images/topogym/). Everything task-specific is copied here.
# The task's own frozen instance, from the image (images/roboarc/assets.json), checked against runtime_binding.json
FROM ghcr.io/mll-lab-nu/efe:roboarc-0.2.0 AS instance
COPY runtime_binding.json /app/runtime_binding.json
RUN python /opt/robotangle/stage_instance.py blanket-fold-03-i01 /app

# Every RoboARC task runs this image: the instances of all tasks are removed, then this task's own is copied in
FROM ghcr.io/mll-lab-nu/efe:roboarc-0.2.0
RUN rm -rf /opt/robotangle/instances
RUN mkdir -p /app/output
COPY --from=instance /app/ /app/
# MuJoCo task: numpy / OpenBLAS SIMD masking, so every CPU class generates the frozen bytes
ENV NPY_DISABLE_CPU_FEATURES=AVX512F,AVX512CD,AVX512_SKX,AVX512_CLX,AVX512_CNL,AVX512_ICL,AVX512_SPR OPENBLAS_CORETYPE=Haswell
COPY --from=ghcr.io/mll-lab-nu/efe:roboarc-files-0.11.0@sha256:e77641898661e10864ea72f4a5c2391adc2463ff00eb34dba57932960c7d2a4e /rcb_topogym.py /opt/tools/rcb_topogym.py
COPY --from=ghcr.io/mll-lab-nu/efe:roboarc-files-0.11.0@sha256:e77641898661e10864ea72f4a5c2391adc2463ff00eb34dba57932960c7d2a4e /render_bridge.py /opt/tools/render_bridge.py
COPY --from=ghcr.io/mll-lab-nu/efe:roboarc-files-0.11.0@sha256:e77641898661e10864ea72f4a5c2391adc2463ff00eb34dba57932960c7d2a4e /nyx_direct.py /opt/tools/nyx_direct.py
ENV PYTHONPATH=/opt/tools:/opt/topogym
# the longest trajectory the verifier replays within its timeout
ENV RCB_MAX_STEPS=37000
COPY goal/ /app/goal/
WORKDIR /app
