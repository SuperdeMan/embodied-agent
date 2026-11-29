"""Perception pipeline v1: detections + depth -> world-frame object poses (D015).

The pipeline turns a PerceptionProvider's 2D detections into the same
``{name: Pose}`` dict that sim ground truth fills today — the D014
environment_state replacement seam. ``PerceivedSim`` wraps an Embodiment so the
AGENT sees perceived objects while proprioception stays real and judges keep
``read_truth()`` (perception feeds the agent, never the referee).


检测与深度转换为世界坐标物体位姿，沿用 environment_state 替换边界；Agent 看感知，本体反馈保持编码器真值，裁判独立读真值。
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Literal
from uuid import uuid4

import numpy as np

from embodied.cognition.cube_pose import exclude_support_plane, masked_cube_pose
from embodied.cognition.world_state import DETACH_ABOVE_OPENING, GRASP_HOLD_RADIUS
from embodied.contracts.object_state import ObjectContext, ObjectEvidence, object_available
from embodied.contracts.observation import ObjectPose
from embodied.control.camera import CameraModel
from embodied.control.hal import Observation, Pose
from embodied.providers.perception import BasePerceptionProvider, Detection, red_needs_compensation
from embodied.runtime.invocation import OBSERVATION_ONLY

# 仅位置的传感器用单位四元数表示未估计的朝向。 / Position-only sensors use identity for unspecified orientation.
_IDENTITY_QUAT = (1.0, 0.0, 0.0, 0.0)

# 附着阈值使用归一化夹爪开度；阈值位于抓取零开度和释放 0.8 之间，接近时 0.6 不会被误判为持物。
# Kinematic-attachment belief thresholds (against normalized gripper opening).
# Scripted skills close to 0.0 for a grasp and open to 0.8 to release; the bands sit
# safely inside those envelopes (approach opening is 0.6 — never mistaken for a hold).
ATTACH_BELOW_OPENING = 0.45

# 按预期单面像素面积过滤遮挡和误检：过小月牙会偏移质心，过大区域可能是误标的其他结构；拒绝后尝试下一相机或保留最后可信位姿。
# Quality gates against the object's expected pixel area (one face at the measured
# depth). Lower bound: partial occlusion — e.g. the gripper hovering over the cube —
# yields a biased crescent (measured 0.06x expected vs 1.15x clean). Upper bound:
# a detection far larger than the object can appear (clean views measure 1.15-1.6x)
# is some OTHER structure confidently mislabeled (open-vocab detectors do this).
# Rejected detections let the next camera or the registry's last good pose win.
MIN_VISIBLE_FRACTION = 0.35
MAX_VISIBLE_RATIO = 4.0

# 沿视线按物体尺寸补偿表面质心：正对单面时 0.5 精确，斜视双面需更小补偿；每相机标定后的平均误差约 2 毫米。
# Surface-centroid -> object-center push, in units of the object size, along the view
# ray. 0.5 is exact for a single flat face seen head-on; oblique views exposing two
# faces have their centroid already closer to the center and want less. Values below
# are a per-camera sensor calibration against sim truth (mean error ~2 mm each).
DEFAULT_PUSH_FRAC = 0.5
CAMERA_PUSH_FRAC = {"top": 0.45, "side": 0.3}


@dataclass(frozen=True)
class ObjectSpec:
    """What the pipeline knows about one queryable object.

    管线对一个可查询物体掌握的信息。
    """

    # 传给检测提供方的查询提示。
    prompt: str  # provider query ("color:red" / "a small red cube")
    # 深度命中可见表面，向内补偿半个尺寸。
    approx_size_m: float = 0.03  # depth hits the visible surface; push half a size deeper
    shape: Literal["cube"] | None = None


# 首版桌面场景知识暂存于此，后续由场景 manifest 驱动。
# Scene knowledge for the tabletop world. Scene-manifest driven later; v1 keeps it here.
TABLETOP_OBJECTS: dict[str, ObjectSpec] = {
    "obj_cube": ObjectSpec(prompt="color:deep-red", approx_size_m=0.03, shape="cube"),
}

POSITION_TABLETOP_OBJECTS = {"obj_cube": ObjectSpec(prompt="color:red")}

DINO_TABLETOP_OBJECTS: dict[str, ObjectSpec] = {
    "obj_cube": ObjectSpec(prompt="a small red cube", approx_size_m=0.03),
}


@dataclass
class PerceptionPipeline:
    provider: BasePerceptionProvider
    objects: dict[str, ObjectSpec] = field(default_factory=lambda: dict(TABLETOP_OBJECTS))

    def locate(
        self, rgb: np.ndarray, depth: np.ndarray, cam: CameraModel, *, push_frac: float = DEFAULT_PUSH_FRAC
    ) -> dict[str, Pose]:
        """Detect every configured object and lift it to a world-frame Pose.

        Depth inliers give a surface centroid corrected along the viewing ray.
        Known masked cubes additionally fit their visible faces, using the centroid
        estimate as a consistency bound. Objects without sufficient evidence are omitted.

        将深度内点反投影为表面质心并沿视线补偿。带掩码的已知立方体再拟合可见面，
        用质心估计做一致性检查。证据不足的目标保持缺席。
        """
        prompts = {spec.prompt: spec.prompt for spec in self.objects.values()}
        if "color:deep-red" in prompts and not red_needs_compensation(rgb):
            # 中性且曝光充分的帧使用学习权重标定时的轮廓，保护高光边缘和接触时的输入分布。
            # In neutral, well-exposed frames retain the calibrated silhouette, including highlights during contact.
            prompts["color:deep-red"] = "color:red"
        detections = {d.label: d for d in self.provider.detect(np.asarray(rgb), list(dict.fromkeys(prompts.values())))}
        out: dict[str, Pose] = {}
        for name, spec in self.objects.items():
            query = prompts[spec.prompt]
            det = detections.get(query)
            if det is None:
                continue
            if spec.shape == "cube" and det.mask is not None and query == "color:deep-red":
                det = replace(det, mask=exclude_support_plane(det.mask, depth, cam, spec.approx_size_m))
            point = self._lift(det, depth, cam, spec, push_frac)
            if point is None:
                continue
            if spec.shape == "cube" and det.mask is not None:
                pose = masked_cube_pose(det.mask, depth, cam, spec.approx_size_m, point)
                if pose is not None:
                    out[name] = pose
            else:
                out[name] = Pose(pos=(float(point[0]), float(point[1]), float(point[2])), quat=_IDENTITY_QUAT)
        return out

    @staticmethod
    def _lift(
        det: Detection, depth: np.ndarray, cam: CameraModel, spec: ObjectSpec, push_frac: float
    ) -> np.ndarray | None:
        x0, y0, x1, y1 = det.bbox
        if det.mask is not None:
            ys, xs = np.nonzero(det.mask)
        else:
            # 取边框中央半区，无掩码时减少检测框偏差。
            # Central half of the bbox: robust to box slop without needing a mask.
            wq, hq = max(1, (x1 - x0) // 4), max(1, (y1 - y0) // 4)
            ys, xs = np.mgrid[y0 + hq : max(y0 + hq + 1, y1 - hq), x0 + wq : max(x0 + wq + 1, x1 - wq)]
            ys, xs = ys.ravel(), xs.ravel()
        ys = np.clip(ys, 0, depth.shape[0] - 1)
        xs = np.clip(xs, 0, depth.shape[1] - 1)
        d = np.asarray(depth[ys, xs], dtype=np.float64)
        valid = np.isfinite(d) & (d > 0)
        if not valid.any():
            return None
        ys, xs, d = ys[valid], xs[valid], d[valid]
        # 只保留深度一致内点，避免机械臂部件渗色拉偏质心。
        # Depth-consistent inliers only: color bleed from other geometry (the arm's
        # printed parts) sits at a different depth and would drag the centroid.
        inlier = np.abs(d - float(np.median(d))) <= spec.approx_size_m
        ys, xs, d = ys[inlier], xs[inlier], d[inlier]
        if d.size == 0:
            return None
        depth_med = float(np.median(d))
        expected_px = (spec.approx_size_m * cam.fx / depth_med) ** 2
        # 质量门比较原始检测面积与预期单面面积；位姿只使用深度内点。
        # Gates compare the DETECTION's raw extent (mask pixels, or full bbox area) to
        # the expected one-face area; the pose estimate itself uses only inlier pixels.
        visible = float(det.mask.sum()) if det.mask is not None else float((x1 - x0) * (y1 - y0))
        if visible < MIN_VISIBLE_FRACTION * expected_px:
            # 严重遮挡产生的偏心月牙估计比缺测更差。
            return None  # mostly occluded: a biased crescent estimate is worse than none
        if visible > MAX_VISIBLE_RATIO * expected_px:
            # 此深度下检测过大，视为其他结构误标。
            return None  # far too large for the object at this depth: mislabeled structure
        surface = cam.backproject_points(xs, ys, d).mean(axis=0)
        ray = surface - np.asarray(cam.pos)
        ray = ray / np.linalg.norm(ray)
        return surface + ray * (push_frac * spec.approx_size_m)


class PerceivedSim:
    """Embodiment wrapper: the agent's eyes are the perception pipeline + object registry.

    Only ``Observation.objects`` is replaced — joint state, gripper and ee pose
    remain encoder truth (perception must never corrupt proprioception or the
    guard's inputs). Perception is throttled by sim time (``min_interval_s``);
    ``read_truth()`` exposes the unwrapped observation for eval judges.

    Occlusion strategy (the arm shades parts of the workspace from any single
    camera, and the gripper itself hides the target mid-grasp):
    - multiple cameras, tried in order until every configured object is seen;
    - an OBJECT REGISTRY with persistence — a momentarily-undetected object keeps
      its last known pose instead of vanishing (object permanence; the registry
      clears on reset), bounded by the original detection's simulation and wall-clock TTL;
    - a KINEMATIC-ATTACHMENT belief: when the gripper closes at an object's last
      known pose, the unseen object is believed to move WITH the hand (updated from
      encoder proprioception, no ground truth involved) until the gripper opens or
      a fresh sighting contradicts the belief, or the original detection expires.
      Propagation never renews the detection timestamp (slipped grasp -> detach, honest fail).


    包装器只替换物体表，不改变关节、夹爪与末端反馈；按仿真时间节流。遮挡时尝试相机后备与有期限的附着信念；推算不刷新检测时间，重置或时效/标定失效后清空旧位置。
    """

    def __init__(
        self,
        sim: Any,
        pipeline: PerceptionPipeline,
        *,
        cameras: tuple[str, ...] = ("top", "side"),
        width: int = 640,
        height: int = 480,
        min_interval_s: float = 0.25,
        object_ttl_sim_s: float = 2.0,
        object_ttl_wall_s: float = 2.0,
        prefer_last_camera: bool | None = None,
    ) -> None:
        self._sim = sim
        self._pipeline = pipeline
        self._cameras = tuple(cameras)
        if prefer_last_camera is None:
            prefer_last_camera = os.environ.get("MUJOCO_GL", "").lower() == "osmesa"
        self._prefer_last_camera = prefer_last_camera and len(pipeline.objects) == 1
        self._size = (width, height)
        self._min_interval = min_interval_s
        if any(not math.isfinite(v) or v <= 0 for v in (min_interval_s, object_ttl_sim_s, object_ttl_wall_s)):
            raise ValueError("perception intervals must be finite and positive")
        self._ttl_sim, self._ttl_wall = object_ttl_sim_s, object_ttl_wall_s
        self._clock = time.monotonic
        self._clock_id = uuid4().hex
        self._fallback_epoch = uuid4().hex
        self._context: ObjectContext | None = None
        self._evidence: dict[str, ObjectEvidence] = {}
        self._sequence = 0
        self._last_t = self._last_wall = -math.inf
        self._lock = threading.RLock()
        self.last_error = ""
        self._cache_t = -1e9
        self._cache_wall = -math.inf
        self._registry: dict[str, Pose] = {}
        # 物体及末端到物体的偏移。
        self._attached: tuple[str, np.ndarray] | None = None  # (object, ee->object offset)
        # GL 上下文绑定线程；所有渲染汇入专用线程，避免技能工作线程和事件循环线程交叉读取产生陈旧图像、相机错配或 WGL 错误。
        # GL contexts are thread-bound: skills run in worker threads (asyncio.to_thread)
        # while other reads happen on the loop thread. Funnel EVERY render through one
        # dedicated thread so the renderer's context lives exactly there — rendering
        # from whatever thread happens to call read() returns stale/garbage frames
        # (observed: WGL "failed to make context current", camera/image mismatch).
        self._render_thread: ThreadPoolExecutor | None = None
        prepare = getattr(sim, "prepare_sensor_view", None)
        if self._cameras and callable(prepare):
            try:
                prepare(self._cameras[0], *self._size)
            except BaseException:
                self.close()
                raise

    # 感知替换边界。
    # -- the perception seam ------------------------------------------------------

    def read(self) -> Observation:
        prepare = getattr(self._sim, "prepare_renderer", None)
        if prepare is not None:
            prepare()
        with self._lock:
            return self._decorate(self._sim.read())

    def _decorate(self, obs: Observation) -> Observation:
        obs.objects = dict(self._perceive(obs))
        obs.object_evidence = dict(self._evidence)
        obs.object_context = self._context
        obs.object_clock_now = self._clock()
        return obs

    def read_reference_state(self) -> tuple[str, Observation]:
        """Read scene epoch + perceived observation without leaking raw ground truth (D036).

        读取场景代次与感知观察，显式经由感知包装器而非穿透到底层真值（D036）。
        """
        prepare = getattr(self._sim, "prepare_renderer", None)
        if prepare is not None:
            prepare()
        with self._lock:
            epoch, obs = self._sim.read_reference_state()
            return epoch, self._decorate(obs)

    def read_truth(self) -> Observation:
        return self._sim.read()

    @property
    def compute_provider(self):
        return getattr(self._pipeline, "provider", None)

    def reset(self, **kwargs: Any) -> Observation:
        self._require_no_observer()
        prepare = getattr(self._sim, "prepare_renderer", None)
        if prepare is not None:
            prepare()
        with self._lock:
            obs = self._sim.reset(**kwargs)
            self._fallback_epoch = uuid4().hex
            self._clear()
            return self._decorate(obs)

    def _require_no_observer(self) -> None:
        if OBSERVATION_ONLY.get():
            raise RuntimeError("observation_is_read_only")
        controller = getattr(self._sim, "action_controller", None)
        if controller is not None and controller.runtime is not None and controller.runtime.observation_pending:
            raise RuntimeError("observation_worker_busy")

    def _clear(self) -> None:
        self._cache_t = -math.inf
        self._cache_wall = -math.inf
        self._registry.clear()
        self._evidence.clear()
        self._attached = None

    def _identity(self, obs: Observation) -> ObjectContext:
        width, height = self._size
        calibration = {camera: asdict(self._sim.camera_model(camera, width=width, height=height))
                       for camera in self._cameras}
        config = {"cameras": calibration, "order": self._cameras,
                  "objects": {name: {k: v for k, v in asdict(spec).items() if v is not None}
                              for name, spec in self._pipeline.objects.items()},
                  "push": CAMERA_PUSH_FRAC}
        if self._prefer_last_camera:
            config["view_selection"] = "last_detection_first"
        payload = json.dumps(config, sort_keys=True, allow_nan=False)
        ref = obs.reference
        epoch = self._fallback_epoch if ref is None else f"{ref.controller_boot_id}:{ref.control_epoch}:{ref.scene_epoch}"
        return ObjectContext(clock_id=self._clock_id, scene_epoch=epoch,
                             calibration_id=hashlib.sha256(payload.encode()).hexdigest())

    def validate_object_observation(self, obs: Observation) -> bool:
        """Validate old policy input without taking a new visual observation.

        校验旧策略输入，不采集新视觉观察给旧输入续期。
        """
        with self._lock:
            try:
                read_body = getattr(self._sim, "read_control_feedback", self._sim.read)
                current = read_body()
                context = self._identity(current)
                now = self._clock()
                return (obs.object_evidence is not None and bool(self._pipeline.objects)
                        and all(object_available(obs, name, now=now, sim_t=current.t, context=context)
                                for name in self._pipeline.objects))
            except Exception:
                return False

    def close(self) -> None:
        """Tear renderers down ON the thread that owns their GL contexts.

        Cross-thread GLFW destruction at interpreter shutdown segfaults; anything
        that wraps a sim should close() when done (CLI/eval/tests do).

        渲染器必须在拥有 GL 上下文的线程销毁，跨线程 GLFW 析构可能段错误；使用方结束时调用 close。
        """
        self._require_no_observer()
        close_provider = getattr(getattr(self._pipeline, "provider", None), "close", None)
        if close_provider is not None:
            close_provider()
        if self._render_thread is None:
            close_renderers = getattr(self._sim, "close_renderers", None)
            if close_renderers is not None:
                close_renderers()
            close_sim = getattr(self._sim, "close", None)
            if callable(close_sim):
                close_sim()
            return

        def _cleanup() -> None:
            import threading

            # 在渲染线程内执行。
            tid = threading.get_ident()  # running ON the render thread
            renderers = self._sim.__dict__.get("_renderers", {})
            for key in [k for k in renderers if k[0] == tid]:
                try:
                    renderers.pop(key).close()
                except Exception:
                    pass
            close_renderers = getattr(self._sim, "close_renderers", None)
            if close_renderers is not None:
                close_renderers()

        future = self._render_thread.submit(_cleanup)
        try:
            future.result(timeout=3)
        finally:
            self._render_thread.shutdown(wait=False)
            if future.done():
                self._render_thread = None
            close_sim = getattr(self._sim, "close", None)
            if callable(close_sim):
                close_sim()

    def _render_rgbd(self, camera: str, width: int, height: int):
        if self._render_thread is None:
            self._render_thread = ThreadPoolExecutor(max_workers=1, thread_name_prefix="perception-render")
        return self._render_thread.submit(copy_context().run, self._sim.render_rgbd, camera, width, height).result()

    def _perceive(self, obs: Observation) -> dict[str, Pose]:
        now = self._clock()
        if not math.isfinite(now) or not math.isfinite(obs.t):
            self._clear()
            return {}
        if obs.t < self._last_t or now < self._last_wall:
            self._clear()
            self._clock_id = uuid4().hex
        self._last_t, self._last_wall = obs.t, now
        try:
            context = self._identity(obs)
        except Exception as exc:
            self._clear()
            self.last_error = type(exc).__name__
            return {}
        if self._context != context:
            self._clear()
            self._context = context
        self._expire(obs.t, now)
        if obs.t - self._cache_t >= self._min_interval or now - self._cache_wall >= self._min_interval:
            width, height = self._size
            wanted = set(self._pipeline.objects)
            seen: dict[str, Pose] = {}
            self.last_error = ""
            cameras = self._cameras
            if self._prefer_last_camera and len(wanted) == 1:
                last = self._evidence.get(next(iter(wanted)))
                if last is not None:
                    cameras = tuple(sorted(cameras, key=lambda camera: camera != last.sensor_id))
            for camera in cameras:
                try:
                    rgb, depth = self._render_rgbd(camera, width, height)
                    cam = self._sim.camera_model(camera, width=width, height=height)
                    push = CAMERA_PUSH_FRAC.get(camera, DEFAULT_PUSH_FRAC)
                    detected = self._pipeline.locate(rgb, depth, cam, push_frac=push)
                    for name, pose in detected.items():
                        if name in seen or name not in wanted:
                            continue
                        ObjectPose(pos=pose.pos, quat=pose.quat)
                        seen[name] = pose
                        self._sequence += 1
                        self._evidence[name] = ObjectEvidence(
                            **context.model_dump(), sensor_id=camera, sequence=self._sequence,
                            captured_sim_t=obs.t, captured_monotonic=now,
                            ttl_sim_s=self._ttl_sim, ttl_wall_s=self._ttl_wall,
                        )
                except Exception as exc:
                    self.last_error = type(exc).__name__
                if wanted <= set(seen):
                    # 目标全部找到后省略剩余渲染。
                    break  # all found: skip the remaining renders
            # 推理期间跨代次或标定改变时丢弃结果，不能提交到新场景。
            # Discard results crossing a scene or calibration change during inference.
            try:
                current = self._sim.read()
                if self._identity(current) != context or current.t < obs.t:
                    self._clear()
                    return {}
            except Exception as exc:
                self._clear()
                self.last_error = type(exc).__name__
                return {}
            self._registry.update(seen)
            completed = self._clock()
            self._expire(current.t, completed)
            self._update_attachment(obs, seen)
            self._cache_t = obs.t
            # 采集耗时不占用两次采样之间的间隔。证据仍使用原始采集时间。
            # Pace the next sample from completion; evidence retains its original capture time.
            self._cache_wall = completed
        return self._registry

    def _expire(self, sim_t: float, now: float) -> None:
        for name in list(self._registry):
            evidence = self._evidence.get(name)
            if evidence is None or not evidence.current(self._context, sim_t, now):
                self._registry.pop(name)
                if self._attached is not None and self._attached[0] == name:
                    self._attached = None

    def _update_attachment(self, obs: Observation, seen: dict[str, Pose]) -> None:
        """Belief update from proprioception: closed hand at an object => it moves with us.

        从本体反馈更新附着信念：夹爪在物体处闭合，则认为物体随手运动。
        """
        ee = np.asarray(obs.ee_pose.pos)
        grip = float(obs.gripper_opening)
        if self._attached is None:
            if grip < ATTACH_BELOW_OPENING:
                for name, pose in self._registry.items():
                    if float(np.linalg.norm(np.asarray(pose.pos) - ee)) < GRASP_HOLD_RADIUS:
                        self._attached = (name, np.asarray(pose.pos) - ee)
                        break
        else:
            name, _off = self._attached
            if grip > DETACH_ABOVE_OPENING:
                # 释放后物体停留在最后信念位置。
                self._attached = None  # released: object stays where it was last believed
            elif name in seen:
                d = float(np.linalg.norm(np.asarray(seen[name].pos) - ee))
                if d < GRASP_HOLD_RADIUS * 1.5:
                    # 刷新附着偏移。
                    self._attached = (name, np.asarray(seen[name].pos) - ee)  # refresh offset
                else:
                    # 观测位置远离手部，说明没有持物。
                    self._attached = None  # sighted far from the hand: we are NOT holding it
        if self._attached is not None:
            name, off = self._attached
            # 本轮未见目标，按附着信念随手移动。
            if name not in seen:  # unseen this tick: carried by the hand per the belief
                p = ee + off
                self._registry[name] = Pose(pos=(float(p[0]), float(p[1]), float(p[2])), quat=_IDENTITY_QUAT)
                self._evidence[name] = self._evidence[name].model_copy(update={"source": "kinematic"})

    # 其他能力透传。
    # -- everything else passes through -------------------------------------------

    def __getattr__(self, name: str) -> Any:
        # 不代理私有成员，避免初始化递归。
        if name.startswith("_"):  # never proxy privates (and avoid __init__ recursion)
            raise AttributeError(name)
        return getattr(self._sim, name)
