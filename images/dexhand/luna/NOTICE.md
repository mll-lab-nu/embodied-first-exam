# Gento Luna V3.0 model files (DexHand image, /opt/dexhand/luna_v3)

The robot body of the DexHand families that run on Gento's Luna (luna_rig.py) is Gento Robotics' official simulation
model "Gento Luna_V3.0_M6SLite_615_D405GA_Gripper urdf.rar", listed at https://docs.gentorobotics.ai/resources/downloads/
(Luna; Simulation models (URDF): V3.0 x 615 arm x D405GA x Gripper), pinned by sha256 in source-manifest.json.

**Licence: the package carries no licence statement** (no LICENSE, COPYING or README in the archive; checked
2026-12-02 and 2026-12-07). Its redistribution terms are unknown. The repository therefore holds no Luna file: the
image build (`prepare_assets.py`) downloads the package from Gento's link, checks its sha256 and the sha256 of every
member it uses, and derives the remaining files by script (luna_model.py). Do not publish an image that contains these
files before the licence question is resolved with Gento.

Files in /opt/dexhand/luna_v3 (luna-asset-manifest.json):
- official/: the URDF and the meshes the rig loads, byte-identical to the archive members;
- derived/base_Link_decimated.stl: base_Link.STL (more faces than MuJoCo 3.4 reads per STL) clustered on a 2 mm
  grid, visual and collision;
- derived/inertia_fixes.json: Head_J2_Link's official centre of mass lies outside its own mesh (export error): the
  mesh-volume centre of mass is used, official mass and inertia tensor kept;
- derived/visual/: render-only vertex-clustered copies (<= 2000 faces each) for the visual geoms; collision geoms load
  the official meshes;
- derived/luna_template.xml: the MJCF template luna_rig.py reads, written by luna_model.py from the official URDF at
  image build time (the repository holds none of the robot's numbers);
- NOTICE.md, PROVENANCE.json: these committed texts.
