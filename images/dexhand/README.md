# DexHand simulator image

`ghcr.io/mll-lab-nu/efe:dexhand-<VERSION>` (tag from `VERSION`): Python 3.12 slim with MuJoCo 3.4.0, numpy, scipy,
imageio (ffmpeg), Pillow and PyOpenGL (`requirements.txt`, exact pins), OSMesa and EGL libraries for CPU rendering,
and three pinned asset sets, each checked file by file (sha256 and size) against its manifest:

| Path in the image | Assets | License | Manifest |
|---|---|---|---|
| `/opt/dexhand/hand` (`DEXHAND_ASSET_DIR`) | Sharpa Wave hand (MJCF, meshes, license), [MuJoCo Menagerie](https://github.com/google-deepmind/mujoco_menagerie/tree/0059d4335f8156206f63a35662313385f7ad6d74/sharpa_wave) `0059d4335f8156206f63a35662313385f7ad6d74` | Apache-2.0 | `asset-manifest.json` |
| `/opt/dexhand/wuji_v2_2` (`WUJI_ASSET_DIR`) | Wuji Hand 2.2 (`hand2/hand2_2`) physics subset: MJCF, meshes, license, changelog; [wuji-description](https://github.com/wuji-technology/wuji-description/tree/829c9aa27cb12c3a49d5b8d63c9869dd8f656702) `829c9aa27cb12c3a49d5b8d63c9869dd8f656702` | MIT | `wuji-asset-manifest.json` (installed as `manifest.json`) |
| `/opt/dexhand/tianji` (`TIANJI_ASSET_DIR`, `DEXHAND_TIANJI_DIR`) | Tianji Marvin dual-arm meshes (DexForce `embodichain_data` `TianjiMarvin.zip`; inertias from Genesis `dual_arms_primitives.urdf`), converted by `tianji/tianji_model.py` | Apache-2.0 / MIT (`tianji/NOTICE.md`, `tianji/PROVENANCE.json`) | `tianji-asset-manifest.json` |
| `/opt/dexhand/luna_v3` (`DEXHAND_LUNA_DIR`) | Gento Luna V3.0 (M6S Lite 615, D405GA): the official URDF and the meshes `luna_rig.py` loads, byte-identical members of Gento's official package `Gento Luna_V3.0_M6SLite_615_D405GA_Gripper urdf.rar` (`luna/source-manifest.json`), plus files `luna/luna_model.py` derives from them (base_Link decimation, Head_J2 inertia fix, render-only visual copies) | **none stated in the package** (`luna/NOTICE.md`): no Luna file is committed to this repository | `luna-asset-manifest.json` |

There is no task code, policy, demonstration or reference trajectory in the image: every task directory carries its
own runtime copy (`/opt/tools` in privileged mode, `/srv` in the standard `sim` service), and nothing is downloaded at
run time.

```bash
# prepare_assets.py runs on the host; the Tianji conversion needs these exact versions (tianji/source-manifest.json):
python3 -m pip install -r images/dexhand/requirements-assets.txt   # trimesh==4.11.2 mujoco==3.4.0 numpy==2.3.5 scipy==1.16.3
python3 images/dexhand/prepare_assets.py      # fetch the pinned sources into the git-ignored assets/ and verify them
sudo docker build -t ghcr.io/mll-lab-nu/efe:dexhand-$(cat images/dexhand/VERSION) images/dexhand
```

`DIGEST` holds the manifest digest of `dexhand-0.3.0`, the image this directory builds; the Luna families' `FROM`
lines are pinned to it. The Marvin families are pinned to `dexhand-0.2.0`
(`sha256:0d42994b83d95ab5301c592b35586550c9ee426490115e4b43f3b8cf8cc43350`), built from the same directory before the
Luna files were added.

`prepare_assets.py` reuses files that already match their manifest and rebuilds the Tianji meshes from the pinned
public archives (`tianji/source-manifest.json`) and the Luna files from Gento's official package
(`luna/source-manifest.json`, read with the system libarchive) when no verified copy exists; the conversion must reproduce
`tianji-asset-manifest.json` byte for byte. Local simulator runs outside the image set `DEXHAND_ASSET_DIR`,
`WUJI_ASSET_DIR` and `TIANJI_ASSET_DIR` to the prepared `images/dexhand/assets/{hand,wuji_v2_2,tianji}` and
`MUJOCO_GL=egl` (or `osmesa`). Benchmark notes: [tasks/dexhand/README.md](../../tasks/dexhand/README.md).
