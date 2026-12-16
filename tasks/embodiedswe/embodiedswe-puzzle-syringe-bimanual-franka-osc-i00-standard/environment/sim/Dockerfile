# The `sim` sidecar: EmbodiedSWE's base image (images/embodiedswe/, built locally: BUILD_ONLY), this directory at /srv
# (the task's instance, grader and text), and at their paths under /srv the shared files, from pinned files-only images.
FROM ghcr.io/mll-lab-nu/efe-private:embodiedswe-0.3.0
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:embodiedswe-files-0.8.0@sha256:23dbcd932e2dc30dbfd02c13d8dcb5d4e010ee848873db58360dd9cd520248e6 \
     /rcb_embodiedswe.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:embodiedswe-files-0.8.0@sha256:23dbcd932e2dc30dbfd02c13d8dcb5d4e010ee848873db58360dd9cd520248e6 \
     /sim/esw_std.py \
     /sim/finalize.sh \
     /sim/server.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.14.0@sha256:4b75224256b20d076e8d8ae6db886d860a5c9145171cd88a93301e3dfededc81 /live_video.py /srv/live_video.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.14.0@sha256:4b75224256b20d076e8d8ae6db886d860a5c9145171cd88a93301e3dfededc81 \
     /rcb1.py \
     /blind.py \
     /blind_names.json \
     /rcb_limited.py \
     /run.sh \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.14.0@sha256:4b75224256b20d076e8d8ae6db886d860a5c9145171cd88a93301e3dfededc81 /agent_end/rcb_agent_end.py /srv/rcb_agent_end.py
