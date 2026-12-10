# Base image = TopoGym's simulator (see images/topogym/). Everything task-specific is copied here.
FROM ghcr.io/mll-lab-nu/efe:roboarc-yam-claws-0.1.0
# MuJoCo task: numpy / OpenBLAS SIMD masking, so every CPU class generates the frozen bytes
ENV NPY_DISABLE_CPU_FEATURES=AVX512F,AVX512CD,AVX512_SKX,AVX512_CLX,AVX512_CNL,AVX512_ICL,AVX512_SPR OPENBLAS_CORETYPE=Haswell
COPY runtime_binding.json /app/runtime_binding.json
RUN python /opt/robotangle/stage_instance.py interlocked-claws-03-i01 /app --purge   # the frozen instance, from the image (images/roboarc/yam/claws/instances/), checked against runtime_binding.json
COPY --from=ghcr.io/mll-lab-nu/efe:roboarc-files-0.9.0@sha256:8cf0d4497abe83771cb5ebd5547c3ac5ed8ea55e5fa92888f3d01cd808e7ff4b /rcb_topogym.py /opt/tools/rcb_topogym.py
COPY --from=ghcr.io/mll-lab-nu/efe:roboarc-files-0.9.0@sha256:8cf0d4497abe83771cb5ebd5547c3ac5ed8ea55e5fa92888f3d01cd808e7ff4b /render_bridge.py /opt/tools/render_bridge.py
COPY --from=ghcr.io/mll-lab-nu/efe:roboarc-files-0.9.0@sha256:8cf0d4497abe83771cb5ebd5547c3ac5ed8ea55e5fa92888f3d01cd808e7ff4b /nyx_direct.py /opt/tools/nyx_direct.py
ENV PYTHONPATH=/opt/tools:/opt/topogym
# the longest trajectory the verifier replays within its timeout
ENV RCB_MAX_STEPS=192000
RUN mkdir -p /app/output
WORKDIR /app
