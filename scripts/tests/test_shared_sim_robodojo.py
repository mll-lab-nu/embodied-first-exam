#!/usr/bin/env python3
"""embodied_first_exam/shared_sim/plugins/robodojo.py: a reused env gets one new set of render products, and a seed reset
whose start state, lights or first images differ from the fresh build's is replaced, within the same session, by a fresh env build
(no Isaac: a stand-in adapter module and state reader; needs numpy)."""
import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

SRC = Path(__file__).resolve().parents[2] / "embodied_first_exam" / "shared_sim" / "plugins" / "robodojo.py"


class Env:
    num_envs = 1

    def __init__(self, x):
        self.x, self.closed, self.broken, self.lights = x, False, False, [["RectLight", 15000.0, [0, 0, 2]]]
        self.image = np.full((480, 640, 3), 100, np.uint8)

    def close(self):
        self.closed = True


def adapter(built):
    """The parts of rcb_robodojo the plugin touches; a build puts the body at 0."""
    M = types.ModuleType("rcb_robodojo")
    M._APP, M.STEP_LIMIT, M.MAX_ACTIONS, M.AGENT_END = None, None, 15000, False

    class Session:
        def __init__(self, task, instance):
            self.task, self.inst, self.depth_enabled, self.physx = task, instance, False, {}
            self.env = self._make_env(0)
            self.reset()
            self.instance_sha = self.state_sha()
            self.instance_exact = self.instance_sha == instance["state_sha"]

        def _make_env(self, seed):
            self.robodojo_step_lim = 200
            built.append(Env(0.0))
            return built[-1]

        def reset(self):
            if getattr(self, "_pristine", False):
                return
            self._pristine = True
            if self.env.broken:
                raise AttributeError("object not found")

        def observe(self):
            return {"vision": {"cam_head": {"rgb": self.env.image}}}

        def state_sha(self):
            raise AssertionError("replaced by the plugin")

    M.Session = Session
    return M


class RefusedReset(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = Path(d.name)
        spec = importlib.util.spec_from_file_location("rd_plugin", SRC)
        self.p = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.p)
        self.p.REF_DIR = str(self.tmp / "refs")
        self.p._gpu = lambda: "gpu"
        self.p._state_parts = lambda S: {"bodies": {"/World/coin_0_1": ([S.env.x, 0, 0], [1, 0, 0, 0])}, "particles": [],
                                         "joints": [], "lights": S.env.lights, "sha": f"x={S.env.x}", "sha_active": f"x={S.env.x}"}
        self.holder, self.built, self.n = {}, [], 0
        on = mock.patch.dict("os.environ", {"EFE_SEED_RESET": "1"})       # the default (off) has its own test
        on.start()
        self.addCleanup(on.stop)

    def session(self, **inst):
        self.n += 1
        data = self.tmp / f"data{self.n}"
        data.mkdir()
        M = adapter(self.built)
        with mock.patch.dict(sys.modules, {"rcb_robodojo": M}):
            self.p.before_session(self.holder, {"RCB_DATA": str(data)})
            S = M.Session("deposit_coin", {"layout": {}, "state_sha": "x=0.0", **inst})
        return S, json.loads((data / "reuse_check.json").read_text())

    def test_an_identical_reset_is_reused(self):
        self.session()
        S, rec = self.session()
        self.assertEqual(len(self.built), 1)
        self.assertTrue(rec["reused"] and rec["ok"] and S.instance_exact)

    def test_by_default_every_session_is_built_fresh(self):
        with mock.patch.dict("os.environ"):
            del os.environ["EFE_SEED_RESET"]
            self.session()
            S, rec = self.session()
        self.assertEqual(len(self.built), 2)
        self.assertTrue(self.built[0].closed)
        self.assertTrue(S.instance_exact and not rec["reused"] and "refused_reset" not in rec)

    def test_a_reset_within_tolerance_but_not_identical_is_refused(self):
        self.session()
        self.built[0].x = 1e-7                  # the same actions can still end elsewhere
        S, rec = self.session()
        self.assertEqual(len(self.built), 2)
        self.assertIn("bit-identical", rec["refused_reset"]["why"])
        self.assertTrue(S.instance_exact and not rec["reused"])

    def test_a_task_that_is_not_bit_identical_itself_is_always_built_fresh(self):
        self.session(determinism="verdict")
        S, rec = self.session(determinism="verdict")
        self.assertEqual(len(self.built), 2)
        self.assertTrue(S.instance_exact and not rec["reused"] and "refused_reset" not in rec)

    def test_another_light_refuses_the_reset(self):
        self.session()
        self.built[0].lights = self.built[0].lights * 2     # the bodies are in place, the images would be brighter
        S, rec = self.session()
        self.assertEqual(len(self.built), 2)
        self.assertEqual(rec["refused_reset"]["n_lights"], [1, 2])
        self.assertTrue(S.instance_exact and not rec["reused"])

    def test_a_missing_object_in_the_images_refuses_the_reset(self):
        self.session()
        self.built[0].image[32:48, 32:48] = 200             # one block brighter, every pose equal
        S, rec = self.session()
        self.assertEqual(len(self.built), 2)
        self.assertEqual(rec["refused_reset"]["max_image_block"], {"cam_head": 100.0})
        self.assertTrue(S.instance_exact and not rec["reused"])

    def test_reused_env_gets_one_new_set_of_render_products(self):
        log = []

        class Capture:                          # as RoboDojo's TiledCaptureManager: reset() appends a set
            def __init__(self):
                self.tiled_cameras, self.tiled_render_products, self._output_buffers = [], [], {}
                self.annotator, self.annotator_type, self.annotator_device = [], [], []

            def reset(self):
                n = len(log)
                view = types.SimpleNamespace(_render_product_path=f"/rp{n}", _annotators={
                    "rgba": types.SimpleNamespace(detach=lambda paths: log.append(("detach", paths)))})
                self.tiled_cameras.append(view)
                self.tiled_render_products.append(types.SimpleNamespace(destroy=lambda: log.append(("destroy", n))))
                self.annotator_type.append(["rgba"])

        cm = Capture()
        cm.reset()                              # the fresh build's episode reset
        self.p._drop_render_products(cm)
        self.assertEqual(log, [("detach", ["/rp0"]), ("destroy", 0)])
        cm.reset()
        self.assertEqual([len(cm.tiled_cameras), len(cm.tiled_render_products), len(cm.annotator_type)], [1, 1, 1])
        self.assertEqual(cm.tiled_cameras[0]._render_product_path, "/rp2")

    def test_refused_reset_is_built_fresh_in_the_same_session(self):
        self.session()
        self.built[0].x = 0.01                  # the re-laid body is 1 cm off
        S, rec = self.session()
        self.assertEqual(len(self.built), 2)
        self.assertTrue(self.built[0].closed and S.env is self.built[1] and S.instance_exact)
        self.assertFalse(rec["reused"])
        self.assertEqual(rec["reported_sha"], "x=0.0")
        self.assertAlmostEqual(rec["refused_reset"]["max_pos_m"], 0.01)
        S, rec = self.session()                 # later sessions of the instance: fresh builds, no second refusal
        self.assertEqual(len(self.built), 3)
        self.assertTrue(S.instance_exact and "refused_reset" not in rec)

    def test_a_reset_that_raises_is_built_fresh_in_the_same_session(self):
        self.session()
        self.built[0].broken = True
        S, rec = self.session()
        self.assertEqual(len(self.built), 2)
        self.assertTrue(self.built[0].closed and S.instance_exact and not rec["reused"])
        self.assertIn("AttributeError", rec["refused_reset"]["why"])
        S, rec = self.session()                 # marked: no second attempt
        self.assertTrue(S.instance_exact and "refused_reset" not in rec)

    def test_a_fresh_build_that_raises_is_not_retried(self):
        with mock.patch.object(Env, "close", side_effect=AssertionError):
            with mock.patch.object(self.p, "_state_parts", side_effect=RuntimeError("boom")), self.assertRaises(RuntimeError):
                self.session()
        self.assertEqual(len(self.built), 1)


class CacheMounts(unittest.TestCase):
    def test_one_volume_per_directory_and_version(self):
        sys.path.insert(0, str(SRC.parents[1]))
        self.addCleanup(sys.path.remove, str(SRC.parents[1]))
        import simd
        spec = {"name": "x", "version": "1.2-s1", "runtime": {"cache_volume": "/cache", "cache_dirs": ["/root/.nv", "/a/kit/cache"]}}
        self.assertEqual(simd.cache_mounts(spec), ["-v", "efe-svc-cache-x:/cache", "-v", "efe-svc-cache-x-1.2-s1-nv:/root/.nv",
                                                   "-v", "efe-svc-cache-x-1.2-s1-cache:/a/kit/cache"])
        self.assertEqual(simd.cache_mounts({"name": "x"}), [])


if __name__ == "__main__":
    unittest.main()
