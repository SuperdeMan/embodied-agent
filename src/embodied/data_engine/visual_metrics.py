"""Frozen-study metrics for fresh RGB-D observations and grasp handoff.

冻结试验的 RGB-D 新观测与抓取交接指标。
"""

from __future__ import annotations

import math
from collections import Counter
from itertools import permutations, product

import numpy as np


def _cube_rotations():
    rotations = []
    for order in permutations(range(3)):
        for signs in product((-1, 1), repeat=3):
            matrix = np.eye(3)[:, order] * np.asarray(signs)
            if np.linalg.det(matrix) > 0:
                rotations.append(matrix)
    return np.stack(rotations)


_SYMMETRIES = _cube_rotations()


def _rotation(quaternion):
    q = np.asarray(quaternion, dtype=float)
    norm = np.linalg.norm(q)
    if q.shape != (4,) or not np.isfinite(norm) or norm < 1e-9:
        raise ValueError("invalid audit quaternion")
    w, x, y, z = q / norm
    return np.array([[1 - 2*(y*y + z*z), 2*(x*y - z*w), 2*(x*z + y*w)],
                     [2*(x*y + z*w), 1 - 2*(x*x + z*z), 2*(y*z - x*w)],
                     [2*(x*z - y*w), 2*(y*z + x*w), 1 - 2*(x*x + y*y)]])


def pose_error(measured, truth):
    """Use the least rotation among all 24 proper cube symmetries. 在 24 个立方体正旋转中取最小角差。"""
    position = 1000 * math.dist(measured[:3], truth[:3])
    relative = _rotation(measured[3:]).T @ _rotation(truth[3:])
    cosine = (np.trace(relative @ _SYMMETRIES, axis1=1, axis2=2).max() - 1) / 2
    return position, float(np.degrees(np.arccos(np.clip(cosine, -1, 1))))


def distribution(values):
    if not values:
        return {"n": 0, "median": None, "p95": None, "max": None}
    return {"n": len(values), "median": float(np.median(values)), "p95": float(np.percentile(values, 95)),
            "max": max(values)}


def vision_summary(cycles):
    fresh = sum(c["fresh"] for c in cycles)
    paired = [c for c in cycles if c.get("position_mm") is not None]
    views = {}
    for cycle in cycles:
        for v in cycle["views"]:
            counts = views.setdefault(v["camera"], Counter())
            counts["attempts"] += 1
            counts[v["status"]] += 1
    return {"cycles": len(cycles), "fresh": fresh, "missing": len(cycles) - fresh,
            "missing_rate": (len(cycles) - fresh) / len(cycles) if cycles else None,
            "paired": len(paired), "unpaired_fresh": fresh - len(paired), "views": views,
            "position_mm": distribution([c["position_mm"] for c in paired]),
            "angle_deg": distribution([c["angle_deg"] for c in paired])}


def grasp_window(samples, handoff_time, spec):
    """Check the contiguous terminal control samples independently of the skill. 独立核对抓取终点连续控制采样。"""
    window = samples[-spec["samples"]:]
    if len(window) != spec["samples"] or handoff_time is None or abs(window[-1]["t"] - handoff_time) > 1e-6:
        return False
    gaps = [b["t"] - a["t"] for a, b in zip(window, window[1:])]
    return (window[-1]["t"] - window[0]["t"] >= spec["minimum_span_sim_s"] - 1e-7
            and all(0 < gap <= spec["maximum_gap_sim_s"] for gap in gaps)
            and all(row["cube"][2] > spec["minimum_cube_z_m"] and row["tip_distance"] < spec["maximum_tip_distance_m"]
                    and row["opening"] < spec["maximum_jaw_opening"] for row in window))


class TrialTrace:
    def __init__(self):
        self.phase = "context"
        self.start_pos = None
        self.cycles = []
        self.motion = []
        self.guards = Counter()
        self.receipts = {}
        self.handoff = None
        self.handoff_error = None
        self.end_pos = None
        self.release = None
        self.asset_digest = None

    def step(self, obs, command):
        cube = obs.objects["obj_cube"].pos
        self.motion.append({"phase": self.phase, "t": obs.t, "cube": cube, "ee": obs.ee_pose.pos,
                            "tip_distance": math.dist(cube, obs.ee_pose.pos), "opening": obs.gripper_opening,
                            "command_opening": command.gripper if command is not None else None})

    def guard(self, event):
        self.guards[(event.kind, event.reason)] += 1

    def result(self, report, interruption, stable_spec):
        # 误差运算在该局结束后执行。 / Reduce oracle pairs only after the turn has ended.
        for cycle in self.cycles:
            if "measured" in cycle:
                cycle["position_mm"], cycle["angle_deg"] = pose_error(cycle["measured"], cycle["truth"])
        pick_rows = [r for r in self.motion if r["phase"] == "skill.manip.pick"]
        handoff_time = self.handoff["sample_sim_t"] if self.handoff else None
        window_ok = grasp_window(pick_rows, handoff_time, stable_spec)
        episode = report["episodes"][0] if report and report["episodes"] else {}
        steps = episode.get("steps", [])
        pick_step = next((s for s in steps if s["id"] == "s1"), None)
        pick_ok = bool(self.receipts.get("skill.manip.pick", {}).get("ok") and (pick_step is None or pick_step["status"] == "ok"))
        stable = bool(pick_ok and window_ok and self.handoff and self.handoff["fixed_jaw_contact"]
                      and self.handoff["moving_jaw_contact"])
        steps_ok = [s["id"] for s in steps] == ["s1", "s2"] and all(s["status"] == "ok" for s in steps)
        released = bool(report and report["complete"] and episode.get("success") and steps_ok
                        and self.release and self.release["released"])
        return {"complete": bool(report and report["complete"]), "interruption": interruption,
                "steps": steps, "receipts": self.receipts, "start_pos": self.start_pos, "end_pos": self.end_pos,
                "position_success": bool(episode.get("success")), "pick_ok": pick_ok, "grasp_stable": stable,
                "terminal_grasp_window_ok": window_ok, "handoff": self.handoff, "handoff_error": self.handoff_error,
                "pick_control_samples": len(pick_rows), "peak_pick_z_m": max((r["cube"][2] for r in pick_rows), default=None),
                "released": released, "end_contacts": self.release, "vision": vision_summary(self.cycles),
                "guard_events": [{"kind": k, "reason": r, "count": n} for (k, r), n in self.guards.items()],
                "asset_digest": self.asset_digest}
