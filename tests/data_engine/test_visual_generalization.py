"""Check frozen pairing, optical-only changes and study denominators. 验证冻结配对、仅成像扰动和指标分母。"""

import hashlib
import json
import math
import runpy
from pathlib import Path

import numpy as np
import pytest

from embodied.data_engine.visual_metrics import grasp_window, pose_error, vision_summary

ROOT = Path(__file__).resolve().parents[2]
study = runpy.run_path(str(ROOT / "scripts/eval_visual_generalization.py"))


def test_precommitted_panel_is_a_fully_crossed_paired_design():
    p = study["load_protocol"]()
    expected = [int.from_bytes(hashlib.sha256((p["seed_prefix"] + str(i)).encode()).digest()[:4], "big") for i in range(30)]
    assert p["seeds"] == expected and len(set(expected)) == 30
    assert {(c["lighting"], c["occlusion"]) for c in p["conditions"]} == {
        (light, occ) for light in p["lighting"] for occ in p["occlusion"]}
    assert not set(expected) & {0, 1, 2, 13, 17, 23, 31, 37, 41, 94173, 829391, 672041, 81471}


def test_missing_cycles_do_not_become_zero_pose_errors():
    cycles = [{"views": [{"camera": "top", "status": "no_mask"}], "fresh": False},
              {"views": [{"camera": "top", "status": "geometry_rejected"}, {"camera": "side", "status": "located"}],
               "fresh": True, "position_mm": 4.0, "angle_deg": 5.0},
              {"views": [{"camera": "side", "status": "located"}], "fresh": True}]
    result = vision_summary(cycles)
    assert result["missing_rate"] == 1 / 3 and result["paired"] == result["unpaired_fresh"] == 1
    assert result["position_mm"]["median"] == 4.0 and result["views"]["top"]["attempts"] == 2
    empty = vision_summary([])
    assert empty["missing_rate"] is None and empty["angle_deg"]["p95"] is None


def test_transfer_panel_preserves_judges_and_is_disjoint_from_regression():
    base, new = study["load_protocol"](), study["load_protocol"]("d054")
    seeds = [int.from_bytes(hashlib.sha256((new["seed_prefix"] + str(i)).encode()).digest()[:4], "big") for i in range(30)]
    assert new["seeds"] == seeds and len(set(seeds)) == 30 and set(seeds).isdisjoint(base["seeds"])
    for field in ("weights", "budgets", "resolution", "stable_grasp", "release", "reference_task", "reference_scene"):
        assert new[field] == base[field]
    assert len(new["conditions"]) == 4 and {(c["lighting"], c["occlusion"]) for c in new["conditions"]} == {
        (light, occ) for light in new["lighting"] for occ in new["occlusion"]}


def test_orientation_error_respects_cube_symmetry():
    base = (0, 0, 0, 1, 0, 0, 0)
    def pose(theta):
        return (0.003, 0.004, 0, math.cos(theta / 2), 0, 0, math.sin(theta / 2))
    assert pose_error(pose(math.pi / 2), base) == pytest.approx((5.0, 0.0), abs=2e-6)
    assert pose_error(pose(math.radians(20)), base) == pytest.approx((5.0, 20.0))


def test_stable_grasp_requires_an_unbroken_terminal_window():
    cfg = study["load_protocol"]()["stable_grasp"]
    samples = [{"t": i * 0.02, "cube": [0, 0, 0.072], "tip_distance": 0.015, "opening": 0.2} for i in range(6)]
    assert grasp_window(samples, 0.1, cfg)
    assert not grasp_window(samples[:-1], 0.1, cfg) and not grasp_window(samples, 0.2, cfg)
    samples[2]["cube"][2] = 0.03
    assert not grasp_window(samples, 0.1, cfg)


def test_rig_and_lights_change_only_visual_scene_parameters(tmp_path):
    mujoco = pytest.importorskip("mujoco")
    from embodied.control.simassets import find_menagerie_model, stage_tabletop

    try:
        find_menagerie_model()
    except FileNotFoundError:
        pytest.skip("pinned Menagerie assets not fetched")
    protocol = study["load_protocol"]()
    base = mujoco.MjModel.from_xml_path(str(stage_tabletop()))
    for c in protocol["conditions"]:
        f = tmp_path / (c["id"] + ".xml")
        f.write_bytes(study["scene_bytes"](protocol, c))
        model = mujoco.MjModel.from_xml_path(str(stage_tabletop(scene_template=f)))
        assert (model.nq, model.nv, model.nu, model.nbody) == (base.nq, base.nv, base.nu, base.nbody)
        for key in ("body_mass", "body_inertia", "jnt_range", "actuator_ctrlrange", "cam_pos", "cam_quat"):
            np.testing.assert_array_equal(getattr(model, key), getattr(base, key))
        obstacles = protocol["occlusion"][c["occlusion"]]
        assert model.ngeom == base.ngeom + len(obstacles)
        for box in obstacles:
            geom = model.geom(box["name"])
            assert int(geom.bodyid[0]) == int(geom.contype[0]) == int(geom.conaffinity[0]) == 0
            np.testing.assert_allclose(geom.pos, box["pos"])
            np.testing.assert_allclose(geom.size, box["size"])
        lights = protocol["lighting"][c["lighting"]]
        if lights:
            np.testing.assert_allclose(model.vis.headlight.diffuse, lights["headlight"]["diffuse"])
            np.testing.assert_allclose(model.light_diffuse[0], lights["light"]["diffuse"])


def test_partial_first_attempt_is_preserved_on_resume(tmp_path):
    cfg = study["load_protocol"]()["stable_grasp"]
    row = study["restore_case"](tmp_path, 1, 23, "dim_rig", cfg)
    assert not row["audit_complete"] and row["interruption"]["stage"] == "audit_persistence"
    assert not row["complete"] and row["vision"]["missing_rate"] is None
    assert json.loads((tmp_path / "case.json").read_bytes()) == row
