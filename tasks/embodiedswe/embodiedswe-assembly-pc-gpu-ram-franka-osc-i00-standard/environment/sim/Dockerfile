# The `sim` sidecar: EmbodiedSWE's base image (images/embodiedswe/, built locally: BUILD_ONLY), this directory at /srv
# (the task's instance, grader and text), and at their paths under /srv the shared files, from pinned files-only images.
FROM ghcr.io/mll-lab-nu/efe-private:embodiedswe-0.3.0
COPY . /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:embodiedswe-files-0.6.0@sha256:a9c1ca1483f599aab3df9c99cb18c5b935c0c58055e8ec1e86925347ac2121c1 \
     /rcb_embodiedswe.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:embodiedswe-files-0.6.0@sha256:a9c1ca1483f599aab3df9c99cb18c5b935c0c58055e8ec1e86925347ac2121c1 \
     /sim/esw_std.py \
     /sim/finalize.sh \
     /sim/server.py \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.11.0@sha256:eefbc79c202b8daa989fd54b4f99227b00b0f34e09804ac0af29ef6a1658671c /live_video.py /srv/live_video.py
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.11.0@sha256:eefbc79c202b8daa989fd54b4f99227b00b0f34e09804ac0af29ef6a1658671c \
     /rcb1.py \
     /blind.py \
     /blind_names.json \
     /rcb_limited.py \
     /run.sh \
     /srv/
COPY --from=ghcr.io/mll-lab-nu/efe:standard-files-0.11.0@sha256:eefbc79c202b8daa989fd54b4f99227b00b0f34e09804ac0af29ef6a1658671c /agent_end/rcb_agent_end.py /srv/rcb_agent_end.py
