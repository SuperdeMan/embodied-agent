"""Evaluation-only observers for the learned tabletop stack. 桌面学习任务评测专用旁路观测器。"""

from __future__ import annotations

import math
from collections import Counter
from contextvars import ContextVar

from embodied import cli
from embodied.cognition.perception import TABLETOP_OBJECTS, PerceivedSim, PerceptionPipeline
from embodied.control.isolated_sim import IsolatedTabletopSim
from embodied.data_engine.release_check import TabletopReleaseCheck
from embodied.data_engine.visual_metrics import grasp_window, pose_error, vision_summary
from embodied.providers.isolated import ProcessPerception
from embodied.runtime.obs.redact import gate_content
from embodied.skills.registry import SkillRegistry

_VIEWS: ContextVar[list | None] = ContextVar("evaluation_camera_attempts", default=None)
_CUBE = "obj_cube"
_PICK = "skill.manip.pick"
_PLACE = "skill.manip.place"


def _error(exc):
    return {"type": type(exc).__name__, "detail": gate_content(str(exc), 180)}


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
        cube = obs.objects[_CUBE].pos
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
        pick_rows = [r for r in self.motion if r["phase"] == _PICK]
        handoff_time = self.handoff["sample_sim_t"] if self.handoff else None
        window_ok = grasp_window(pick_rows, handoff_time, stable_spec)
        episode = report["episodes"][0] if report and report["episodes"] else {}
        steps = episode.get("steps", [])
        pick_step = next((s for s in steps if s["id"] == "s1"), None)
        pick_ok = bool(self.receipts.get(_PICK, {}).get("ok") and (pick_step is None or pick_step["status"] == "ok"))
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


class _StudyBody(IsolatedTabletopSim):
    def _copy_render_state(self, camera):
        epoch, state = super()._copy_render_state(camera)
        views = _VIEWS.get()
        if views and views[-1]["camera"] == camera:
            # 只登记实际成像的来源，不取额外物理快照。 / Stamp the actual frame without requesting another physical read.
            views[-1]["frame_epoch"] = epoch
            views[-1]["frame_t"] = state["time"]
        return epoch, state


class _StudyDetector(ProcessPerception):
    def detect(self, rgb, prompts):
        detections = super().detect(rgb, prompts)
        views = _VIEWS.get()
        if views:
            views[-1]["mask_pixels"] = sum(int(d.mask.sum()) for d in detections if d.mask is not None)
        return detections


class _StudyPipeline(PerceptionPipeline):
    def locate(self, *args, **kwargs):
        views = _VIEWS.get()
        try:
            poses = super().locate(*args, **kwargs)
        except Exception as exc:
            if views:
                views[-1].update(status="detection_error", error=_error(exc))
            raise
        if views:
            view = views[-1]
            view["status"] = ("located" if _CUBE in poses else
                              "geometry_rejected" if view.get("mask_pixels") else "no_mask")
        return poses


class _StudyView(PerceivedSim):
    def __init__(self, body, pipeline, trace):
        self.trace = trace
        super().__init__(body, pipeline)

    def reset(self, **kwargs):
        self.trace.phase = "reset"
        try:
            return super().reset(**kwargs)
        finally:
            self.trace.phase = "context"

    def _render_rgbd(self, camera, width, height):
        view = {"camera": camera, "status": "frame_unavailable"}
        _VIEWS.get().append(view)
        try:
            return super()._render_rgbd(camera, width, height)
        except Exception as exc:
            view.update(status="render_error", error=_error(exc))
            raise

    def _perceive(self, obs):
        views = []
        token = _VIEWS.set(views)
        sequence = self._sequence
        if self.trace.phase == "reset" and self.trace.start_pos is None:
            self.trace.start_pos = obs.objects[_CUBE].pos
        result = {}
        try:
            result = super()._perceive(obs)
            return result
        finally:
            _VIEWS.reset(token)
            if views:
                evidence = self._evidence.get(_CUBE)
                fresh = bool(_CUBE in result and evidence and evidence.sequence > sequence and evidence.source == "vision")
                cycle = {"phase": self.trace.phase, "sim_t": obs.t, "fresh": fresh, "views": views,
                         "available": _CUBE in result, "source": evidence.source if evidence else None}
                if fresh:
                    frame = next((v for v in views if v["camera"] == evidence.sensor_id and v["status"] == "located"), {})
                    if (obs.reference and frame.get("frame_epoch") == obs.reference.scene_epoch
                            and frame.get("frame_t") == obs.t == evidence.captured_sim_t):
                        actual, pose = obs.objects[_CUBE], result[_CUBE]
                        cycle.update(camera=evidence.sensor_id, measured=(*pose.pos, *pose.quat),
                                     truth=(*actual.pos, *actual.quat))
                self.trace.cycles.append(cycle)


class _StudyRegistry(SkillRegistry):
    def __init__(self, trace, body, contacts):
        super().__init__()
        self.trace, self.body, self.contacts = trace, body, contacts

    async def invoke(self, name, params=None, *, confirmed=False, operation=None):
        self.trace.phase = name
        try:
            r = await super().invoke(name, params, confirmed=confirmed, operation=operation)
            self.trace.receipts[name] = {"ok": r.ok, "detail": r.detail, "invocation_state": r.invocation_state,
                                         "stop_state": r.stop_state, "operation_id": r.operation_id, "attempt_id": r.attempt_id}
            if name == _PICK and r.ok:
                try:
                    self.trace.handoff = self.contacts.sample(self.body.read())
                except Exception as exc:
                    self.trace.handoff_error = _error(exc)
            return r
        finally:
            self.trace.phase = "context"


def make_observed_sim(seed, scene, pick, place, trace, protocol):
    """Use the qualified builders and attach isolated audit state. 复用正式执行入口并附加独立评测记录。"""
    body = _StudyBody(seed=seed, scene_template=scene)
    sim = body
    registry = detector = None
    try:
        detector = _StudyDetector("color")
        sim = _StudyView(body, _StudyPipeline(detector, dict(TABLETOP_OBJECTS)), trace)
        contacts = TabletopReleaseCheck(body)
        registry = _StudyRegistry(trace, body, contacts)
        cli._register_skills(registry, sim, pick_policy=str(pick), place_policy=str(place))
        sim._eval_registry = registry
        limits = protocol["budgets"]
        workers = [body._render_process, detector.worker, *(p.worker for p in registry._compute_providers if hasattr(p, "worker"))]
        if (any((w.timeout_s, w.startup_timeout_s) != (limits["compute_s"], limits["startup_s"]) for w in workers)
                or (sim._ttl_sim, sim._ttl_wall) != (limits["object_ttl_sim_s"], limits["object_ttl_wall_s"])
                or list(sim._size) != protocol["resolution"]):
            raise ValueError("actual worker, camera or freshness configuration differs from the protocol")
        trace.asset_digest = body.stop_controller.profile.asset_digest

        def end_contacts(obs):
            trace.end_pos = obs.objects[_CUBE].pos
            trace.release = contacts.sample(obs)
            return trace.release

        sim._eval_release_contacts = end_contacts
        body.set_hooks(trace.step, trace.guard)
        return sim
    except BaseException:
        if registry is not None:
            registry.close()
        if sim is body and detector is not None:
            detector.close()
        sim.close()
        raise
