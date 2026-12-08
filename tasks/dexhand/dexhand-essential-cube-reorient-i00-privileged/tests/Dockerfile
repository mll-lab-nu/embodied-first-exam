FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0@sha256:1d9b50d6c84a2a9cf88c1d637da56d2850ff109dc7125515d4b7e91028523b4f
COPY . /tests/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.12.0@sha256:a9689ed5e49fec79b81a4ac388b862e754dea34d90a7cdecb044ed3c880ac472 /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/tests/grade.py /privileged/tests/checked_replay.py /privileged/environment/checker.py /privileged/environment/essential.py /privileged/environment/essential_articulated.py /privileged/environment/essential_held_joystick_scene.py /privileged/environment/essential_inhand.py /privileged/environment/essential_pen_regrasp_scene.py /privileged/environment/essential_rotary_gait_scene.py /privileged/environment/essential_rotary_multi.py /privileged/environment/essential_two_object_scene.py /privileged/environment/essential_visual.py /privileged/environment/replay.py /privileged/environment/runtime.py /privileged/environment/scene.py /privileged/environment/variants/0f649f44f4/catalog.json /tests/
ENV PYTHONPATH=/tests
RUN chmod +x /tests/test.sh
WORKDIR /tests
# resources (docs/protocol/resources.md) # rcb-monitor
COPY --from=ghcr.io/mll-lab-nu/efe:monitor-0.5.0@sha256:ecc5f24f1516ca11711d7c2d3ac07c89f79cd9220812c1244498ec71e352402a /opt/rcb_monitor/rcb_limits.py /tests/rcb_limits.py
COPY rcb_limits.json /tests/rcb_limits.json
