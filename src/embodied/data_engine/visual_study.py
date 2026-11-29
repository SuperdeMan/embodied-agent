"""Evaluation-only observers for the learned tabletop stack. 桌面学习任务评测专用旁路观测器。"""

from __future__ import annotations

from contextvars import ContextVar

from embodied import cli
from embodied.cognition.perception import TABLETOP_OBJECTS, PerceivedSim, PerceptionPipeline
from embodied.control.isolated_sim import IsolatedTabletopSim
from embodied.data_engine.release_check import TabletopReleaseCheck
from embodied.providers.isolated import ProcessPerception
from embodied.runtime.obs.redact import gate_content
from embodied.skills.registry import SkillRegistry

_VIEWS: ContextVar[list | None] = ContextVar("evaluation_camera_attempts", default=None)
_CUBE = "obj_cube"
_PICK = "skill.manip.pick"


def _error(exc):
    return {"type": type(exc).__name__, "detail": gate_content(str(exc), 180)}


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
