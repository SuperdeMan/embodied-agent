"""WorldState v0: typed world snapshot + spatial predicates.

Ground truth flows from the sim driver for now; perception fills the same shapes
from M2 on. Skills verify their own effects against snapshots ("did the world
actually change") — the planner-level verify contract arrives with the engine port.


带类型的世界快照与空间谓词；仿真或感知填充相同形状，技能和规划验证世界是否真正变化。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from embodied.contracts.object_state import ObjectContext, ObjectEvidence, object_available
from embodied.control.hal import Observation, Pose

Vec3 = tuple[float, float, float]


@dataclass(frozen=True)
class Region:
    center: Vec3
    half: Vec3

    def contains(self, pos: Vec3, margin: float = 0.0) -> bool:
        return all(abs(pos[i] - self.center[i]) <= self.half[i] + margin for i in range(3))


@dataclass
class WorldSnapshot:
    t: float
    ee_pos: Vec3
    gripper_opening: float
    objects: dict[str, Pose] = field(default_factory=dict)
    regions: dict[str, Region] = field(default_factory=dict)
    object_evidence: dict[str, ObjectEvidence] | None = None
    object_context: ObjectContext | None = None

    @classmethod
    def from_observation(cls, obs: Observation) -> "WorldSnapshot":
        regions = {
            name: Region(center=tuple(r["center"]), half=tuple(r["half"]))
            for name, r in obs.extras.get("regions", {}).items()
        }
        return cls(
            t=obs.t,
            ee_pos=obs.ee_pose.pos,
            gripper_opening=obs.gripper_opening,
            objects={name: pose for name, pose in obs.objects.items() if object_available(obs, name)},
            regions=regions,
            object_evidence=None if obs.object_evidence is None else dict(obs.object_evidence),
            object_context=obs.object_context,
        )


def object_in_region(snap: WorldSnapshot, obj: str, region: str, margin: float = 0.0) -> bool:
    if not object_available(snap, obj) or region not in snap.regions:
        return False
    return snap.regions[region].contains(snap.objects[obj].pos, margin=margin)


def object_near(snap: WorldSnapshot, obj: str, pos: Vec3, radius: float) -> bool:
    if not object_available(snap, obj):
        return False
    p = snap.objects[obj].pos
    return math.dist(p, pos) <= radius


# 抓取阈值按仿真夹爪标定；脚本、学习策略与声明式验证共享同一裁判标准。
# Grasp-hold thresholds calibrated on the sim gripper geometry (M1). Shared by the
# scripted skills, the learned-skill runner and the declarative verifier defaults
# (cognition/verify.py) — one judge, however the motion was produced.
GRASP_MIN_Z = 0.055
GRASP_HOLD_RADIUS = 0.06
# 已标定的开爪释放带，开度为归一化反馈。 / Calibrated release band in normalized gripper feedback.
DETACH_ABOVE_OPENING = 0.7


def held_object(
    snap: WorldSnapshot, *, min_z: float = GRASP_MIN_Z, radius: float = GRASP_HOLD_RADIUS
) -> str | None:
    """Name of the object currently held (lifted and near the grasp point), else None.

    返回已抬升且靠近抓取点的持有物体名，否则为空。
    """
    for name, pose in snap.objects.items():
        if object_available(snap, name) and pose.pos[2] > min_z and math.dist(pose.pos, snap.ee_pos) < radius:
            return name
    return None


def gripper_holding(
    snap: WorldSnapshot, obj: str, *, min_z: float = GRASP_MIN_Z, radius: float = GRASP_HOLD_RADIUS
) -> bool:
    if not object_available(snap, obj):
        return False
    p = snap.objects[obj].pos
    return p[2] > min_z and math.dist(p, snap.ee_pos) < radius


def released_in_region(snap: WorldSnapshot, obj: str, region: str, *, margin: float,
                       observed_after: float | None = None) -> bool:
    """Confirm an open hand and an independently located object. 核对实际开爪和独立观测到的物体位置。"""
    if not (snap.gripper_opening > DETACH_ABOVE_OPENING and object_in_region(snap, obj, region, margin)):
        return False
    if gripper_holding(snap, obj):
        return False
    if snap.object_evidence is None:
        return observed_after is None or snap.t > observed_after
    evidence = snap.object_evidence[obj]
    return evidence.source == "vision" and (observed_after is None or evidence.captured_sim_t > observed_after)
