"""Run one preregistered visual condition with the qualified learned stack.

用验收过的双学习栈运行一个预先冻结的视觉工况。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import platform
import time
import xml.etree.ElementTree as ET
from collections import Counter
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import yaml

from embodied import cli
from embodied.cognition.offline import SIM_PLAN_RULES, ScriptedPlanProvider
from embodied.data_engine.evaluation import EvalTask, _git_commit, run_task
from embodied.data_engine.visual_metrics import TrialTrace, vision_summary
from embodied.runtime.observation import OBSERVATION_TIMEOUT_S
from embodied.runtime.operations import take_ledger_lock
from embodied.skills.policies.runner import MAX_PICK_SECONDS, MAX_PLACE_SECONDS, SETTLE_STEPS

ROOT = Path(__file__).resolve().parents[1]
PROTOCOL = ROOT / "eval/tasks/tabletop_visual_generalization_v1.yaml"
PROTOCOL_SHA = "60a0ac92ae826ec876b0a55e73321bc014dc5d6f7605c13f461932749f00280c"
TRANSFER = ROOT / "eval/tasks/tabletop_visual_transfer_v2.yaml"
TRANSFER_SHA = "bf7c671d7efe15f873aff612f28c04835467382c7f7881dd37f379000cf0d7de"


def digest(path, *, text=False):
    if text:
        return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path, value):
    partial = path.with_suffix(".partial")
    partial.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8")
    os.replace(partial, path)


def load_protocol(panel="d053"):
    if digest(PROTOCOL, text=True) != PROTOCOL_SHA:
        raise ValueError("frozen visual protocol checksum mismatch")
    protocol = yaml.safe_load(PROTOCOL.read_bytes())
    path, checksum = PROTOCOL, PROTOCOL_SHA
    if panel == "d054":
        if digest(TRANSFER, text=True) != TRANSFER_SHA:
            raise ValueError("frozen transfer protocol checksum mismatch")
        transfer = yaml.safe_load(TRANSFER.read_bytes())
        if ROOT / transfer["base_protocol"] != PROTOCOL or transfer["base_protocol_lf_sha256"] != PROTOCOL_SHA:
            raise ValueError("transfer panel requires a different base protocol")
        for key in ("id", "baseline_commit", "seed_prefix", "seeds", "lighting", "occlusion", "conditions"):
            protocol[key] = transfer[key]
        path, checksum = TRANSFER, TRANSFER_SHA
    elif panel != "d053":
        raise ValueError(f"unknown visual panel: {panel}")
    protocol["path"], protocol["sha256_lf"] = str(path), checksum
    for key in ("reference_task", "reference_scene"):
        if digest(ROOT / protocol[key], text=True) != protocol[key + "_lf_sha256"]:
            raise ValueError(f"frozen {key} checksum mismatch")
    limits = protocol["budgets"]
    if (OBSERVATION_TIMEOUT_S, MAX_PICK_SECONDS, MAX_PLACE_SECONDS, SETTLE_STEPS) != (
            limits["observation_s"], limits["pick_horizon_sim_s"], limits["place_horizon_sim_s"], limits["settle_steps"]):
        raise ValueError("runtime budgets differ from the protocol")
    return protocol


def _attributes(values):
    return {k: " ".join(map(str, v)) for k, v in values.items()}


def scene_bytes(protocol, condition):
    base = (ROOT / protocol["reference_scene"]).read_bytes().replace(b"\r\n", b"\n")
    light = protocol["lighting"][condition["lighting"]]
    rig = protocol["occlusion"][condition["occlusion"]]
    if not light and not rig:
        return base
    scene = ET.fromstring(base)
    world = scene.find("worldbody")
    if light:
        scene.find("visual/headlight").attrib.update(_attributes(light["headlight"]))
        world.find("light").attrib.update(_attributes(light["light"]))
    for box in rig:
        material = box["name"] + "_mat"
        ET.SubElement(scene.find("asset"), "material", name=material, specular="0", shininess="0", reflectance="0",
                      **_attributes({"rgba": box["rgba"]}))
        ET.SubElement(world, "geom", name=box["name"], type="box", material=material, group="2",
                      contype="0", conaffinity="0", mass="0", **_attributes({"pos": box["pos"], "size": box["size"]}))
    return ET.tostring(scene, encoding="utf-8") + b"\n"


def make_engine(sim):
    return cli._make_sim_engine(sim, sim._eval_registry, ScriptedPlanProvider(SIM_PLAN_RULES), confirm=None)


def fixture_probe(scene, out):
    """Archive both rendered views of one unscored, fixed pose. 归档独立固定姿态的两个真实渲染视角。"""
    import numpy as np
    from PIL import Image

    from embodied.control.isolated_sim import IsolatedTabletopSim

    body = IsolatedTabletopSim(seed=0, scene_template=scene)
    views = {}
    try:
        obs = body.reset(randomize=False)
        for camera in ("top", "side"):
            rgb, depth = body.render_rgbd(camera, 640, 480)
            Image.fromarray(rgb).save(out / (camera + ".png"))
            np.savez_compressed(out / (camera + "-depth.npz"), depth=depth)
            views[camera] = {"rgb_sha256": hashlib.sha256(rgb.tobytes()).hexdigest(),
                             "depth_sha256": hashlib.sha256(depth.tobytes()).hexdigest(),
                             "mean_rgb": rgb.mean(axis=(0, 1)).tolist()}
        write_json(out / "fixture.json", {"unscored_seed": 0, "randomized": False, "cube": obs.objects["obj_cube"].pos,
                                          "qpos": obs.qpos, "views": views,
                                          "asset_digest": body.stop_controller.profile.asset_digest})
    finally:
        body.close()


async def run_case(task, seed, index, condition, scene, pick, place, directory, protocol):
    from embodied.data_engine.visual_study import make_observed_sim

    directory.mkdir()
    trace = TrialTrace()
    name, version = protocol["id"].split("@")
    trial = replace(task, name=f"{name}_{condition}", version=version, seeds=[seed], per_seed=1, path=protocol["path"])
    started = time.monotonic()
    interruption = None
    try:
        await run_task(trial, make_sim=lambda s: make_observed_sim(s, scene, pick, place, trace, protocol),
                       make_engine=make_engine, out_dir=directory, check_release=True, progress=lambda _: None)
    except Exception as exc:
        interruption = {"type": type(exc).__name__, "detail": str(exc)[:300]}
    reports = list(directory.glob("*@*.json"))
    if len(reports) != 1:
        raise RuntimeError(f"expected one original result in {directory}, found {len(reports)}")
    raw = json.loads(reports[0].read_bytes())
    if not raw["complete"]:
        interruption = raw.get("interruption") or interruption
    result = trace.result(raw, interruption, protocol["stable_grasp"])
    result.update(index=index, seed=seed, condition=condition, audit_complete=True,
                  elapsed_s=round(time.monotonic() - started, 3),
                  original_report=reports[0].name, original_sha256=digest(reports[0]))
    write_json(directory / "trace.json", {"cycles": trace.cycles, "motion": trace.motion})
    result["trace_sha256"] = digest(directory / "trace.json")
    write_json(directory / "case.json", result)
    return result


def restore_case(folder, index, seed, condition, stable_spec):
    receipt = folder / "case.json"
    if receipt.exists():
        case = json.loads(receipt.read_bytes())
        if (case["seed"], case["index"], case["condition"]) != (seed, index, condition):
            raise ValueError(f"trial identity mismatch in {folder}")
        if case["original_report"] and digest(folder / case["original_report"]) != case["original_sha256"]:
            raise ValueError(f"original report digest mismatch in {folder}")
        return case
    # 保留被外部中断的首次执行，未知采样量不进入视觉分母。 / Preserve an interrupted first attempt with unknown sample count.
    reports = list(folder.glob("*@*.json"))
    if len(reports) > 1:
        raise ValueError(f"ambiguous first-attempt reports in {folder}")
    raw = json.loads(reports[0].read_bytes()) if reports else None
    trace = TrialTrace()
    traces = folder / "trace.json"
    if traces.exists():
        saved = json.loads(traces.read_bytes())
        trace.cycles, trace.motion = saved["cycles"], saved["motion"]
    if raw and raw["episodes"]:
        trace.release = raw["episodes"][0].get("release_contacts")
        trace.start_pos = raw["episodes"][0].get("start_pos")
    reason = {"stage": "audit_persistence", "detail": "first attempt terminated before its audit receipt"}
    case = trace.result(raw, reason, stable_spec)
    if not traces.exists():
        write_json(traces, {"cycles": [], "motion": [], "interruption": reason})
    case.update(index=index, seed=seed, condition=condition, audit_complete=False, elapsed_s=None,
                original_report=reports[0].name if reports else None, original_sha256=digest(reports[0]) if reports else None,
                trace_sha256=digest(traces))
    write_json(receipt, case)
    return case


def summarize(out, cases, total, identity):
    cycles = []
    for case in cases:
        path = out / f"case-{case['index']:02d}" / "trace.json"
        if digest(path) != case["trace_sha256"]:
            raise ValueError(f"trial trace digest mismatch: {path}")
        cycles.extend(json.loads(path.read_bytes())["cycles"])
    verified = sum(c["released"] for c in cases)
    stable = sum(c["grasp_stable"] for c in cases)
    interruptions = Counter(c["interruption"].get("stage", "unknown") for c in cases if c["interruption"])
    return {"schema": "embodied.visual-study-result/v1", **identity, "planned": total, "attempted": len(cases),
            "completed": sum(c["complete"] for c in cases), "audited": sum(c["audit_complete"] for c in cases),
            "interruption_stages": interruptions,
            "pick_ok": sum(c["pick_ok"] for c in cases), "stable": stable, "stable_rate": stable / total,
            "end_states": sum(c["end_contacts"] is not None for c in cases),
            "position_wins": sum(c["position_success"] for c in cases), "released": verified, "release_rate": verified / total,
            "vision": vision_summary(cycles), "attention_indices": [c["index"] for c in cases if not (
                c["complete"] and c["grasp_stable"] and c["released"])],
            "case_sha256": [digest(out / f"case-{c['index']:02d}" / "case.json") for c in cases]}


async def run(args):
    protocol = load_protocol(args.panel)
    condition = next((c for c in protocol["conditions"] if c["id"] == args.condition), None)
    if condition is None:
        raise ValueError(f"unknown frozen condition: {args.condition}")
    for name in ("pick", "place"):
        if digest(getattr(args, name)) != protocol["weights"][name]:
            raise ValueError(f"{name} model checksum mismatch")
    task = EvalTask.load(ROOT / protocol["reference_task"])
    out = args.out.resolve()
    scene = out / "scene.xml"
    xml = scene_bytes(protocol, condition)
    identity = {"study": protocol["id"], "protocol_lf_sha256": protocol["sha256_lf"], "commit": _git_commit(),
                "condition": condition["id"], "scene_lf_sha256": hashlib.sha256(xml).hexdigest(),
                "weights": protocol["weights"], "platform": platform.system(), "mujoco_gl": os.environ.get("MUJOCO_GL", "")}
    if not identity["commit"]:
        raise ValueError("cannot bind results to a source revision")
    out.mkdir(parents=True, exist_ok=True)
    with closing(take_ledger_lock(out / "run.lock")):
        manifest = out / "run.json"
        if manifest.exists():
            if json.loads(manifest.read_bytes()) != identity or digest(scene, text=True) != identity["scene_lf_sha256"]:
                raise ValueError("output directory belongs to a different run")
        else:
            scene.write_bytes(xml)
            write_json(manifest, identity)
        if not (out / "fixture.json").exists():
            fixture_probe(scene, out)
        cases = []
        for index, seed in enumerate(protocol["seeds"], 1):
            folder = out / f"case-{index:02d}"
            if folder.exists():
                case = restore_case(folder, index, seed, args.condition, protocol["stable_grasp"])
            else:
                case = await run_case(task, seed, index, args.condition, scene, args.pick, args.place, folder, protocol)
            cases.append(case)
            print(f"{args.condition} {index}/{len(protocol['seeds'])} seed={seed} "
                  f"stable={case['grasp_stable']} released={case['released']} complete={case['complete']}", flush=True)
        report = summarize(out, cases, len(protocol["seeds"]), identity)
        write_json(out / "result.json", report)
        print(json.dumps({k: report[k] for k in ("condition", "planned", "completed", "stable", "released")}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--panel", choices=("d053", "d054"), default="d053")
    parser.add_argument("--condition", required=True)
    parser.add_argument("--pick", type=Path, required=True)
    parser.add_argument("--place", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    asyncio.run(run(parser.parse_args()))
