FROM ghcr.io/mll-lab-nu/efe:dexhand-0.3.0
COPY . /tests/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.12.0@sha256:6f701a8f0874120fb37f1048264fcdfdbf7076e5252183fdcd45b4f8af1389a1 /privileged/environment/hands.py /privileged/environment/luna_rig.py /privileged/tests/grade.py /privileged/tests/checked_replay.py /privileged/environment/checker.py /privileged/environment/essential.py /privileged/environment/essential_articulated.py /privileged/environment/essential_held_joystick_scene.py /privileged/environment/essential_inhand.py /privileged/environment/essential_pen_regrasp_scene.py /privileged/environment/essential_rotary_gait_scene.py /privileged/environment/essential_rotary_multi.py /privileged/environment/essential_two_object_scene.py /privileged/environment/essential_visual.py /privileged/environment/replay.py /privileged/environment/runtime.py /privileged/environment/scene.py /privileged/environment/variants/c008f7f217/catalog.json /privileged/environment/variants/14a2b04dc9/wuji_reset.json /tests/
COPY --from=ghcr.io/mll-lab-nu/efe:dexhand-files-0.12.0@sha256:6f701a8f0874120fb37f1048264fcdfdbf7076e5252183fdcd45b4f8af1389a1 /privileged/environment/object_assets/essential_pen_regrasp/pen_base_color.png /privileged/environment/object_assets/essential_pen_regrasp/pen_body.obj /privileged/environment/object_assets/essential_pen_regrasp/pen_normal.png /privileged/environment/object_assets/essential_pen_regrasp/pen_orm.png /privileged/environment/object_assets/essential_pen_regrasp/pen_tail_collision.obj /privileged/environment/object_assets/essential_pen_regrasp/pen_tip_collision.obj /tests/object_assets/essential_pen_regrasp/
ENV PYTHONPATH=/tests
RUN chmod +x /tests/test.sh
WORKDIR /tests
# resources (docs/protocol/resources.md) # rcb-monitor
COPY --from=ghcr.io/mll-lab-nu/efe:monitor-0.5.0@sha256:ecc5f24f1516ca11711d7c2d3ac07c89f79cd9220812c1244498ec71e352402a /opt/rcb_monitor/rcb_limits.py /tests/rcb_limits.py
COPY rcb_limits.json /tests/rcb_limits.json
