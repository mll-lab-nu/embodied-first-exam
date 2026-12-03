# Tools for porting one RoboARC base to the YAM pair

Run inside the YAM image (`images/roboarc/yam`), tooling (`rcb_topogym.py`, `render_bridge.py`, `nyx_direct.py`) on
`PYTHONPATH`. Steps, in order:

| step | tool | what it gives |
| --- | --- | --- |
| 1 | `trace_reference.py` | the source reference replayed on its own robot: tool pose, gripper command, held part per control row (`<base>.npz`) |
| 2 | `../make_instance.py make-instance ... --simulator-overrides {"robot_id": "yam"}` | a YAM instance of the base at the default mount (only to load the scene) |
| 3 | `plan_mount.py` | where the arm pair stands (x, y, yaw), which arm works, which half turn of the hand: IK of the source tool path inside the joint limits, no robot geometry inside the fixed scene, bases off every object and goal region, scene in front of the pair, fixed cameras not blocked |
| 4 | `../make_instance.py` with `"robot_mount": [x, y, yaw]` | the instance to freeze |
| 5 | `retarget.py` | the YAM reference: the source tool path on one continuous IK branch, a collision-checked approach from home, gripper mapped by opening width, integral correction of the soft drives sag; reports success, tracking error, held rows |
| 6 | `frames.py` | camera frames along the reference, to look at |
| 7 | `measure.py` | the measured facts the task texts state (seconds per control step, fingertip reach) |
| 8 | `../port_task_dir.py` | both task directories |

`yamkin.py`: kinematics and kinematic collision checks on a private copy of the built scene model.
