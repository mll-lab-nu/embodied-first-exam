# The player's container: no simulator, only Python with the standard client pins and the generic `game`
# command of the core (core/game.py, the sport's shortcuts filled in by tools/generate.py).
FROM docker.io/library/python:3.12.14-slim@sha256:f77ac9e44ae96ef2c90b8053ea08c31f8be030f824196b0ae4db6d462c84e51f
RUN pip install --no-cache-dir certifi==2026.10.18 charset-normalizer==3.5.2 idna==3.20 numpy==2.5.3 pillow==13.0.0 requests==2.34.2 scipy==1.18.1 urllib3==2.8.0
COPY --chmod=755 game /usr/local/bin/game
RUN mkdir -p /app/output
# sport.toml [seat] / [seat.low]: the player image's extras for this task
COPY --from=ghcr.io/mll-lab-nu/efe:embodied-olympics-match-files-0.5.5@sha256:6a2551d3ebc4c521a4e8138c0b085c3b901af9fcacd3fef8537787de43b20246 /shared/environment/fullsim/sports/badminton/presentation/assets/LICENSE.franka_emika_panda /opt/robot/assets/LICENSE.menagerie-franka
COPY --from=ghcr.io/mll-lab-nu/efe:embodied-olympics-match-files-0.5.5@sha256:6a2551d3ebc4c521a4e8138c0b085c3b901af9fcacd3fef8537787de43b20246 /shared/environment/fullsim/sports/badminton/sim/scene/assets/link0.stl /shared/environment/fullsim/sports/badminton/sim/scene/assets/link1.stl /shared/environment/fullsim/sports/badminton/sim/scene/assets/link2.stl /shared/environment/fullsim/sports/badminton/sim/scene/assets/link3.stl /shared/environment/fullsim/sports/badminton/sim/scene/assets/link4.stl /shared/environment/fullsim/sports/badminton/sim/scene/assets/link5_collision_0.obj /shared/environment/fullsim/sports/badminton/sim/scene/assets/link5_collision_1.obj /shared/environment/fullsim/sports/badminton/sim/scene/assets/link5_collision_2.obj /shared/environment/fullsim/sports/badminton/sim/scene/assets/link6.stl /shared/environment/fullsim/sports/badminton/sim/scene/assets/link7.stl /opt/robot/assets/
COPY seat_files/opt/robot/hit_cases_public.jsonl /opt/robot/hit_cases_public.jsonl
COPY --from=ghcr.io/mll-lab-nu/efe:embodied-olympics-match-files-0.5.5@sha256:6a2551d3ebc4c521a4e8138c0b085c3b901af9fcacd3fef8537787de43b20246 /shared/environment/fullsim/sports/tabletennis/seat/lib/tt_kinematics.py /opt/robot/lib/tt_kinematics.py
COPY --from=ghcr.io/mll-lab-nu/efe:embodied-olympics-match-files-0.5.5@sha256:6a2551d3ebc4c521a4e8138c0b085c3b901af9fcacd3fef8537787de43b20246 /shared/environment/fullsim/sports/tabletennis/seat/lib/tt_servo.py /opt/robot/lib/tt_servo.py
COPY --from=ghcr.io/mll-lab-nu/efe:embodied-olympics-match-files-0.5.5@sha256:6a2551d3ebc4c521a4e8138c0b085c3b901af9fcacd3fef8537787de43b20246 /shared/environment/fullsim/sports/tabletennis/seat/robot_only.xml /opt/robot/robot_only.xml
COPY --from=ghcr.io/mll-lab-nu/efe:embodied-olympics-match-files-0.5.5@sha256:6a2551d3ebc4c521a4e8138c0b085c3b901af9fcacd3fef8537787de43b20246 /shared/environment/fullsim/sports/tabletennis/seat/toolkit.toml /opt/robot/toolkit.toml
RUN pip install --no-cache-dir certifi==2026.10.18 charset-normalizer==3.5.2 idna==3.20 numpy==2.5.3 pillow==13.0.0 requests==2.34.2 scipy==1.18.1 urllib3==2.8.0 opencv-python-headless==5.0.0.93 mujoco==3.3.7 absl-py==2.5.0 etils==1.14.0 fsspec==2026.9.0 glfw==2.10.2 PyOpenGL==3.1.10 typing_extensions==4.16.0 zipp==4.1.0 && pip check
RUN python -c "import mujoco; m = mujoco.MjModel.from_xml_path('/opt/robot/robot_only.xml'); assert (m.nbody, m.njnt, m.nu) == (11, 9, 9)"
RUN python -c "import sys; sys.path.insert(0, '/opt/robot/lib'); import tt_kinematics as t, tt_servo; K = t.PaddleKinematics(); q, e = K.solve([0.0, -1.3, 0.3], normal=[0, 1, 0], q0=[0.286, 0.415, -0.906, -2.167, 1.277, 0.98, -1.048], base=[0.0, -1.75]); assert e < 1e-3, e; tt_servo.RobotSim()"
ENV SEAT=A
ENV SIM_URL=http://localhost:8000
# core 0.2.34: your skill server (game skill serve) and its port on the loopback the sim shares
COPY --from=ghcr.io/mll-lab-nu/efe:embodied-olympics-match-files-0.5.5@sha256:6a2551d3ebc4c521a4e8138c0b085c3b901af9fcacd3fef8537787de43b20246 /shared/environment/fullsim/skilleval/host.py /standard-realtime/environment/skillkit/sandbox.py /standard-realtime/environment/skillkit/skillhost.py /opt/skillkit/
ENV RCB_SKILL_PORT=8765 RCB_SKILLKIT=/opt/skillkit/skillhost.py
WORKDIR /app
