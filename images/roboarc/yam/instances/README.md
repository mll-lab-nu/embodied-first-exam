# Frozen YAM instances

One directory per ported task base, `<base>/instance.json` + `<base>/instance_assets/`, written by
`images/roboarc/yam/port_task_dir.py`. The image build copies each over the base's instance in
`/opt/robotangle/instances/`, where the task images stage it from (`images/roboarc/stage_instance.py`).
