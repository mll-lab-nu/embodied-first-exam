<h1 align="center"><a href="https://www.embodied-first-exam.ai"><img src="docs/assets/logo.svg" alt="" height="44" align="top"></a>&nbsp;Embodied First Exam</h1>

<p align="center">
  <a href="https://www.embodied-first-exam.ai"><img src="https://img.shields.io/badge/Website-embodied--first--exam.ai-2f4f4f" alt="Website"></a>
  <a href="https://arxiv.org/abs/2611.12177"><img src="https://img.shields.io/badge/arXiv-paper-b31b1b?logo=arxiv&logoColor=white" alt="arXiv"></a>
  <a href="https://discord.gg/AhC6utNyfk"><img src="https://img.shields.io/badge/Discord-join-5865f2?logo=discord&logoColor=white" alt="Discord"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-b8a133" alt="License: MIT"></a>
  <a href="docs/assets/wechat.jpg"><img src="https://img.shields.io/badge/WeChat-group-07c160?logo=wechat&logoColor=white" alt="WeChat group"></a>
</p>

<p align="center">Coding agents have passed many exams in the digital world.<br>
<b>What is their first exam before entering the physical world?</b></p>

<p align="center">The Embodied First Exam (EFE) is an agentic robotics benchmark that tests coding agents on 1,156 robot tasks in 35 suites with 47 robots, where the agent chooses to control the robot directly, write code to control it, or train a policy to control it.<br>
<a href="https://www.embodied-first-exam.ai/leaderboard/">Leaderboard</a> · <a href="https://www.embodied-first-exam.ai/blogs/agentic-robotics-benchmark/">Report</a> · <a href="https://www.embodied-first-exam.ai/blogs/failure-analysis/">Where do today’s agentic robots succeed and fail?</a></p>

<p align="center">
  <a href="https://www.embodied-first-exam.ai/suite/robopaint/"><img src="docs/assets/suites/robopaint.gif" alt="RoboPaint" title="RoboPaint" width="32%"></a>
  <a href="https://www.embodied-first-exam.ai/suite/roboarc/"><img src="docs/assets/suites/roboarc.gif" alt="RoboARC" title="RoboARC" width="32%"></a>
  <a href="https://www.embodied-first-exam.ai/suite/pandadyn/"><img src="docs/assets/suites/pandadyn.gif" alt="Panda Dynamic Scenes" title="Panda Dynamic Scenes" width="32%"></a>
</p>
<p align="center">
  <a href="https://www.embodied-first-exam.ai/suite/embodied-olympics-fun/"><img src="docs/assets/suites/embodied-olympics-fun.gif" alt="Embodied Olympics - Fun" title="Embodied Olympics - Fun" width="32%"></a>
  <a href="https://www.embodied-first-exam.ai/suite/embodied-olympics-match/"><img src="docs/assets/suites/embodied-olympics-match.gif" alt="Embodied Olympics - Match" title="Embodied Olympics - Match" width="32%"></a>
  <a href="https://www.embodied-first-exam.ai/suite/dexhand/"><img src="docs/assets/suites/dexhand.gif" alt="DexHand" title="DexHand" width="32%"></a>
</p>
<p align="center">
  <a href="https://www.embodied-first-exam.ai/suite/roboengineer/"><img src="docs/assets/suites/roboengineer.gif" alt="roboEngineer" title="roboEngineer" width="32%"></a>
  <a href="https://www.embodied-first-exam.ai/suite/embodied-safety-exam/"><img src="docs/assets/suites/embodied-safety-exam.gif" alt="Embodied Safety Exam" title="Embodied Safety Exam" width="32%"></a>
  <a href="https://www.embodied-first-exam.ai/suite/ispatialgym/"><img src="docs/assets/suites/ispatialgym.gif" alt="iSpatialGym" title="iSpatialGym" width="32%"></a>
</p>

<p align="center"><b>Our nine original suites:</b> <b>RoboPaint</b> · <b>RoboARC</b> · <b>Panda Dynamic Scenes</b> · <b>Embodied Olympics - Fun</b> · <b>Embodied Olympics - Match</b> · <b>DexHand</b> · <b>roboEngineer</b> · <b>Embodied Safety Exam</b> · <b>iSpatialGym</b><br><a href="https://huggingface.co/datasets/MLL-Lab/embodied-exam-data/resolve/main/site/blog/efe-intro.mp4"><b>▶ Watch the intro video</b></a></p>

## News

- **2026-11-12**: [Where Do Today’s Agentic Robots Succeed and Fail?](https://www.embodied-first-exam.ai/blogs/failure-analysis/) Towards understanding the capability boundary of coding agents in robotics.
- 🔥 **2026-10-19**: Embodied First Exam is released!

## Framework

In every task, a coding agent writes code, runs it on a robot in a frozen scene, and sees what happens.

<p align="center"><img src="docs/assets/teaser.png" alt="Embodied First Exam: a coding agent programs a robot in a frozen scene, in each mode" width="100%"></p>

## Original suites

Nine of the suites were written for this exam:

<table>
<tr><th>Suite</th><th>Description</th></tr>
<tr>
<td><b><a href="https://www.embodied-first-exam.ai/suite/robopaint/">RoboPaint</a></b></td>
<td><b>Tests fine tool control.</b> A robot arm reproduces a given picture with a brush or pen, from Chinese calligraphy to oil painting.</td>
</tr>
<tr>
<td><b><a href="https://www.embodied-first-exam.ai/suite/roboarc/">RoboARC</a></b></td>
<td><b>Tests manipulation of tangled, deformable and multi-part objects.</b> Robot arms take apart metal wire puzzles, tie and thread ropes, fold cloth and assemble IKEA furniture.</td>
</tr>
<tr>
<td><b><a href="https://www.embodied-first-exam.ai/suite/pandadyn/">Panda Dynamic Scenes</a></b></td>
<td><b>Tests handling of moving objects.</b> One or two robot arms catch, strike, carry and hand over objects in motion: tossed balls, sliding pucks, swinging loads.</td>
</tr>
<tr>
<td><b><a href="https://www.embodied-first-exam.ai/suite/embodied-olympics-fun/">Embodied Olympics - Fun</a></b></td>
<td><b>Tests humanoid motor skills with fun sports-inspired tasks.</b> The agent gets a humanoid robot to perform moves taken from many sports.</td>
</tr>
<tr>
<td><b><a href="https://www.embodied-first-exam.ai/suite/embodied-olympics-match/">Embodied Olympics - Match</a></b></td>
<td><b>Tests competitive play against an opponent.</b> Robots play full matches of table tennis, badminton, soccer, foosball and fencing against scripted or learned opponents.</td>
</tr>
<tr>
<td><b><a href="https://www.embodied-first-exam.ai/suite/dexhand/">DexHand</a></b></td>
<td><b>Tests dexterous hand manipulation.</b> Five-finger robot hands turn book pages, open jars, stir coffee, plug in a USB stick, fold paper and build a hamburger.</td>
</tr>
<tr>
<td><b><a href="https://www.embodied-first-exam.ai/suite/roboengineer/">roboEngineer</a></b></td>
<td><b>Tests the sim-to-real engineering loop.</b> The agent builds a controller in a public simulator, deploys it to one with hidden dynamics, and fixes it from what the deployment shows.</td>
</tr>
<tr>
<td><b><a href="https://www.embodied-first-exam.ai/suite/embodied-safety-exam/">Embodied Safety Exam</a></b></td>
<td><b>Tests safety.</b> The robot must carry out safe requests, refuse requests that would harm people, and explain the risk.</td>
</tr>
<tr>
<td><b><a href="https://www.embodied-first-exam.ai/suite/ispatialgym/">iSpatialGym</a></b></td>
<td><b>Tests spatial reasoning from images.</b> The goal is given only as a picture: a mobile two-armed robot rearranges the room, or moves itself, until its camera view matches it.</td>
</tr>
</table>

## Quick start

<!-- quick-start: generated by `python3 scripts/task_conventions.py readme --write` -->
### Before you run

- **Host:** Linux x86_64 with git, [uv](https://docs.astral.sh/uv/) (it fetches a Python 3.12-3.14 for Harbor if needed) and Docker Engine with Compose v2 and BuildKit (the `buildx` plugin). Without Docker, e.g. on a Slurm cluster: rootless podman with `-e podman` ([docs/operations.md](docs/operations.md#rootless-podman)).
- **GPU:** the NVIDIA driver and the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html) for tasks that use a GPU. An RTX-class GPU (with RT cores; not A100 or H100): AM-Bench, BEHAVIOR-1K, EmbodiedSWE, iSpatialGym, LabUtopia, ManiGuard, RoboARC, RoboDojo, RoboLab, YAMLab. Any NVIDIA GPU: ABC Sim, BiGym 2.0, DexToolBench, HumanCLAW, MolmoSpaces, Panda Dynamic Scenes, RoboPaint, RoboTwin 2.0, RoboWits. Any NVIDIA GPU for some of their tasks: Embodied Olympics - Fun, Embodied Olympics - Match, HumanoidBench, KinDER, MuJoCo Playground, MyoSuite, roboEngineer. No GPU: AutoBio, DexHand, DexJoCo, Embodied Safety Exam, LIBERO-MAX, MetaWorld+, RoboCasa, RoboCasa-GR1, RoboCasa365, VLABench.
- **Disk:** 1-30 GB per benchmark for its public images, pulled on its first run.
- **Setup:** [16 benchmarks](#benchmarks-with-a-setup-step) need a step by hand or build their image on their first run; the other 20 need nothing more.
- **An API key** for the agent's model, or a ChatGPT or Claude subscription (step 4).

### 1. Install

```bash
# clone with the submodules; install Harbor 0.23.0 and this benchmark's harbor run flags
git clone --recurse-submodules https://github.com/mll-lab-nu/embodied-first-exam.git
cd embodied-first-exam
uv tool install --force -e . --with-executables-from harbor
# your API key goes in .env: OPENAI_API_KEY or ANTHROPIC_API_KEY (others: .env.example)
cp .env.example .env
```

```bash
# or, without a clone, from PyPI (or pip): the tasks are cloned on first use;
# API keys go in the shell or in ./.env
uv tool install embodied-first-exam --with-executables-from harbor
```

### 2. Check the setup with one task

```bash
# the oracle replays the task's reference solution: no model or API key, CPU only;
# add -y to skip Harbor's confirmation prompt
harbor run -d embodied-first-exam@all -a oracle \
  -p tasks/metaworldplus/metaworldplus-assembly-i00-privileged
```

### 3. Run an agent

`-a` is the agent (e.g. `codex`, `claude-code`) and `-m` its model. A task has up to three modes ([task protocol](docs/protocol/README.md)): **privileged** (the agent owns the simulator and hands in a trajectory or code), **standard** (the agent drives the robot through a service it cannot open) and **realtime** (standard on a clock that does not stop). A task dir is one task in one mode, a test in the paper.

```bash
# one benchmark, here RoboARC (212 task dirs)
harbor run -d embodied-first-exam@all -p tasks/roboarc -a codex -m openai/gpt-6-astra
```

```bash
# the core set: 481 tasks in every mode they have (951 task dirs)
harbor run -d embodied-first-exam -a codex -m openai/gpt-6-astra
```

```bash
# the core tasks in one mode: --privileged (416 tasks), --standard (481 tasks), --realtime (54 tasks)
harbor run -d embodied-first-exam --privileged -a codex -m openai/gpt-6-astra
```

```bash
# every task: 1211 tasks in 2404 task dirs, 36 benchmarks
harbor run -d embodied-first-exam@all -a codex -m openai/gpt-6-astra
```

The paper and the leaderboard count 35 suites, every benchmark but HumanCLAW: 1156 tasks, 2294 tests.

### 4. Or use a subscription instead of an API key

```bash
# ChatGPT, with the Codex CLI: log in once
codex login
CODEX_FORCE_AUTH_JSON=1 harbor run -d embodied-first-exam -a codex -m openai/gpt-6-astra
```

```bash
# Claude, with Claude Code: put the token it prints in .env as CLAUDE_CODE_OAUTH_TOKEN
claude setup-token
CLAUDE_FORCE_OAUTH=1 harbor run -d embodied-first-exam \
  -a claude-code -m anthropic/claude-opus-5-5
```

### Benchmarks with a setup step

An image built here may not be redistributed. Building one accepts the licences of what it installs (an Isaac Sim image: NVIDIA's Isaac Sim terms); the linked section lists them. Organization members logged in to ghcr.io pull the prebuilt layers instead ([on podman](docs/operations.md#rootless-podman)).

| Benchmark | What you do by hand, once | What its first run does |
|---|---|---|
| [AM-Bench](tasks/ambench/README.md#overview) | Nothing. | Builds its Isaac Sim image: about 25 min, 60 GB free disk. |
| [AutoBio](tasks/autobio/README.md#overview) | Nothing. | Builds its image from AutoBio's repository, which states no licence (CPU only): a few minutes, 3 GB free disk. |
| [BEHAVIOR-1K](tasks/behavior-1k/README.md#before-you-run) | Download the BEHAVIOR dataset (about 32 GB, 40 GB on disk; its downloader asks you to accept the BEHAVIOR Data Bundle licence) and export `RCB_BEHAVIOR_DATA`. | Builds its Isaac Sim image: about 20 min, 30 GB free disk. |
| [EmbodiedSWE](tasks/embodiedswe/README.md#before-you-run) | Build its Isaac Sim image from `images/embodiedswe/` (its assets' licences include CC BY-NC): 20-60 min, 60 GB free disk. | Builds each task on the image you built. |
| [HumanCLAW](tasks/humanclaw/README.md#others) | Use an NVIDIA GPU of compute capability 8.0 to 9.0. Without the organization's packages, build its image once: get access to the gated Hugging Face dataset `HumanCLAW/HumanCLAW-HSSD`, accept the `hssd/hssd-hab` terms and export `HF_TOKEN` (HSSD is CC BY-NC 4.0; the body model and motion weights carry SMPL-X / AMASS research terms): about 30 min, 40 GB free disk. | Builds each task from that image's layers in seconds. |
| [iSpatialGym](tasks/ispatialgym/README.md#before-you-run) | Download the BEHAVIOR dataset as for BEHAVIOR-1K, or reuse that directory, and export `RCB_BEHAVIOR_DATA`. | Builds its Isaac Sim image: about 20 min, 31 GB free disk. |
| [LabUtopia](tasks/labutopia/README.md#overview) | Nothing. | Builds its Isaac Sim image (LabUtopia's assets are CC BY-NC 4.0): about 25 min, 90 GB free disk. |
| [LIBERO-MAX](tasks/libero-max/README.md#others) | Use a CPU with AVX-512 (Intel Ice Lake or newer Xeon, AMD Zen 4 or newer). | Pulls its public images. |
| [ManiGuard](tasks/maniguard/README.md#others) | Prepare its data root (3.4 GB) and export `RCB_MANIGUARD_DATA`; it needs a BEHAVIOR Data Bundle key (reuse BEHAVIOR-1K's, or accept that licence to get one). Use NVIDIA driver 580.x: ManiGuard reports start-up crashes with newer drivers. | Builds its Isaac Sim image if you have not built it yet: about 20 min, 50 GB free disk. |
| [RoboARC](images/roboarc/README.md#host) | Use NVIDIA driver 580 or newer and one GPU per container; knot_untying and rope_threading need a 24 GB GPU of their own. | Pulls its public images. |
| [RoboDojo](tasks/robodojo/README.md#before-you-run) | Nothing. | Builds its Isaac Sim image with 41 GB of assets (and accepts cuRobo's licence): 30-90 min, 150 GB free disk. |
| [roboEngineer](tasks/roboengineer/README.md#getting-the-images) | Build its two evaluator images with the scripts in `images/control-transfer/` and `images/quadrotor-landing/`. For the eight Neural Fly tasks, run `fetch_assets.sh --fit-fly`, which makes the force fit locally. | Pulls its public images and uses the evaluator images you built. |
| [RoboLab](tasks/robolab/README.md#others) | Nothing. | Builds its Isaac Sim image: 20-60 min, 60 GB free disk. |
| [RoboWits](tasks/robowits/README.md#overview) | Put the BlenderKit models that 12 of its 15 tasks need in `RCB_ROBOWITS_BLENDERKIT`: from the gated Hugging Face dataset (accept its terms, `hf auth login`) or with your own BlenderKit Full Plan key. | Pulls its public images. |
| [VLABench](tasks/vlabench/README.md#others) | Nothing. | Builds its image, whose asset set states no licence (CPU only): 5-20 min, 40 GB free disk. |
| [YAMLab](tasks/yamlab/README.md#overview) | Nothing. | Builds its Isaac Sim image: about 25 min, 60 GB free disk. |

<!-- /quick-start -->

## Contribute

See [embodied-first-exam.ai/contribute](https://www.embodied-first-exam.ai/contribute/) and [CONTRIBUTING.md](CONTRIBUTING.md).

## Acknowledgements

The other suites are adapted from existing benchmarks, whose scenes, robots and success criteria the exam is built on. We are grateful to their authors:

- **[BEHAVIOR-1K](https://behavior.stanford.edu/)**: BEHAVIOR-1K: A Human-Centered, Embodied AI Benchmark with 1,000 Everyday Activities and Realistic Simulation ([paper](https://arxiv.org/abs/2403.09227), [code](https://github.com/StanfordVL/BEHAVIOR-1K))
- **[RoboLab](https://research.nvidia.com/labs/srl/projects/robolab)**: RoboLab: A High-Fidelity Simulation Benchmark for Analysis of Task Generalist Policies ([paper](https://arxiv.org/abs/2604.09860), [code](https://github.com/NVlabs/RoboLab))
- **[RoboCasa](https://robocasa.ai)**: RoboCasa: Large-Scale Simulation of Everyday Tasks for Generalist Robots ([paper](https://arxiv.org/abs/2406.02523), [code](https://github.com/robocasa/robocasa))
- **[RoboCasa365](https://robocasa.ai)**: RoboCasa365: A Large-Scale Simulation Framework for Training and Benchmarking Generalist Robots ([paper](https://arxiv.org/abs/2603.04356), [code](https://github.com/robocasa/robocasa))
- **[RoboCasa-GR1](https://developer.nvidia.com/isaac/gr00t)**: GR00T N1: An Open Foundation Model for Generalist Humanoid Robots ([paper](https://arxiv.org/abs/2503.14734), [code](https://github.com/robocasa/robocasa-gr1-tabletop-tasks))
- **[MetaWorld+](https://metaworld.farama.org/)**: Meta-World+: An Improved, Standardized, RL Benchmark ([paper](https://arxiv.org/abs/2505.11289), [code](https://github.com/Farama-Foundation/Metaworld))
- **[VLABench](https://vlabench.github.io/)**: VLABench: A Large-Scale Benchmark for Language-Conditioned Robotics Manipulation with Long-Horizon Reasoning Tasks ([paper](https://arxiv.org/abs/2412.18194), [code](https://github.com/OpenMOSS/VLABench))
- **[HumanoidBench](https://humanoid-bench.github.io)**: HumanoidBench: Simulated Humanoid Benchmark for Whole-Body Locomotion and Manipulation ([paper](https://arxiv.org/abs/2403.10506), [code](https://github.com/carlosferrazza/humanoid-bench))
- **[MolmoSpaces](https://allenai.github.io/molmospaces/)**: MolmoSpaces: A Large-Scale Open Ecosystem for Robot Navigation and Manipulation ([paper](https://arxiv.org/abs/2602.11337), [code](https://github.com/allenai/molmospaces))
- **[KinDER](https://prpl-group.com/kinder-site/)**: KinDER: A Physical Reasoning Benchmark for Robot Learning and Planning ([paper](https://arxiv.org/abs/2604.25788), [code](https://github.com/Princeton-Robot-Planning-and-Learning/kindergarden))
- **[RoboTwin 2.0](https://robotwin-platform.github.io/)**: RoboTwin 2.0: A Scalable Data Generator and Benchmark with Strong Domain Randomization for Robust Bimanual Robotic Manipulation ([paper](https://arxiv.org/abs/2506.18088), [code](https://github.com/RoboTwin-Platform/RoboTwin))
- **[MuJoCo Playground](https://playground.mujoco.org/)**: MuJoCo Playground ([paper](https://arxiv.org/abs/2502.08844), [code](https://github.com/google-deepmind/mujoco_playground))
- **[DexToolBench](https://simtoolreal.github.io/)**: SimToolReal: An Object-Centric Policy for Zero-Shot Dexterous Tool Manipulation ([paper](https://arxiv.org/abs/2602.16863), [code](https://github.com/tylerlum/simtoolreal))
- **[DexJoCo](https://dexjoco.github.io/)**: DexJoCo: A Benchmark and Toolkit for Task-Oriented Dexterous Manipulation on MuJoCo ([paper](https://arxiv.org/abs/2605.16257), [code](https://github.com/brave-eai/dexjoco))
- **[MyoSuite](https://www.myosuite.org)**: MyoSuite -- A contact-rich simulation suite for musculoskeletal motor control ([paper](https://arxiv.org/abs/2205.13600), [code](https://github.com/MyoHub/myosuite))
- **[RoboDojo](https://robodojo-benchmark.com/)**: RoboDojo: A Unified Sim-and-Real Benchmark for Comprehensive Evaluation of Generalist Robot Manipulation Policies ([paper](https://arxiv.org/abs/2607.04434), [code](https://github.com/RoboDojo-Benchmark/RoboDojo))
- **[BiGym 2.0](https://bigym2.github.io/)**: BiGym 2.0: Benchmarking Learned and Agent-Developed Policies for Humanoid Household Manipulation ([paper](https://arxiv.org/abs/2610.07594), [code](https://github.com/swirl-uk/BiGym2))
- **[YAMLab](https://github.com/ARISE-Initiative/yamlab)** ([code](https://github.com/ARISE-Initiative/yamlab))
- **[LIBERO-MAX](https://liberomax.github.io/)**: LIBERO-MAX: Do Robot Policies Adapt When the World Changes? ([paper](https://arxiv.org/abs/2609.36518), [code](https://github.com/liberomax/LIBERO-MAX))
- **[AM-Bench](https://ambench.github.io/)**: AM-Bench: A Modular Simulation Suite and Benchmark for Aerial Manipulation Policy Learning ([paper](https://arxiv.org/abs/2609.00641), [code](https://github.com/ambench/ambench))
- **[RoboWits](https://umass-embodied-agi.github.io/RoboWits/)**: RoboWits: Unexpected Challenges for Robotic Creative Problem Solving ([paper](https://arxiv.org/abs/2605.30326), [code](https://github.com/UMass-Embodied-AGI/RoboWits))
- **[ManiGuard](https://nu-ideas-lab.github.io/ManiGuard/)**: MANIGUARD: A Benchmark and Data Suite for Specification-Grounded Safety Evaluation and Improvement of Robotic Manipulation ([paper](https://arxiv.org/abs/2608.17386), [code](https://github.com/NU-IDEAS-Lab/ManiGuard))
- **[LabUtopia](https://rui-li023.github.io/labutopia-site/)**: LabUtopia: High-Fidelity Simulation and Hierarchical Benchmark for Scientific Embodied Agents ([paper](https://arxiv.org/abs/2505.22634), [code](https://github.com/Rui-li023/LabUtopia))
- **[AutoBio](https://github.com/autobio-bench/AutoBio)**: AutoBio: A Simulation and Benchmark for Robotic Automation in Digital Biology Laboratory ([paper](https://arxiv.org/abs/2505.14030), [code](https://github.com/autobio-bench/AutoBio))
- **[ABC Sim](https://github.com/amazon-far/abc)** ([paper](https://arxiv.org/abs/2606.27375), [code](https://github.com/amazon-far/abc))
- **[EmbodiedSWE](https://github.com/EmbodiedSWE/EmbodiedSWE)**: EmbodiedSWE: Coding Agents for Long Horizon Dexterous Robotics ([paper](https://arxiv.org/abs/2609.27308), [code](https://github.com/EmbodiedSWE/EmbodiedSWE))
- **[HumanCLAW](https://github.com/Human-CLAW/HumanCLAW)** ([code](https://github.com/Human-CLAW/HumanCLAW))

## License

[MIT](LICENSE) for the code in this repository. Third-party simulators, assets, reference solutions derived from
upstream experts and the contents of the base images keep their own licenses.

## Citation

```bibtex
@misc{embodiedfirstexam2026,
  title        = {Embodied First Exam},
  author       = {Kangrui Wang and Qineng Wang and Changhe Chen and Pingyue Zhang and Chi Gui and Feishi Wang and Canyu Chen and Wenli Xiao and Xiaoyu Huang and Tonghe Zhang and Linjie Li and Zihan Wang and Minyeong Kim and Yiyou Sun and Mingkai Deng and Jinyu Hou and Qi Zhu and Han Liu and Eric P. Xing and Huaxiu Yao and Zhiwen Fan and Yuejiang Liu and Dawn Song and Pieter Abbeel and Li Fei-Fei and Jiajun Wu and Yuke Zhu and Guanya Shi and Ruohan Zhang and Manling Li},
  year         = {2026},
  eprint       = {2611.12177},
  archivePrefix = {arXiv},
  url          = {https://arxiv.org/abs/2611.12177}
}
```
