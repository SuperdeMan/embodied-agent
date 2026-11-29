"""MuJoCo tabletop sim driver: the first Embodiment implementation.

Ground-truth object poses flow into Observation.objects until perception lands (M2).
Every write passes through the Safety Guard — skills cannot reach data.ctrl directly,
which is exactly the seam the real-hardware driver (M3) will preserve.


首个本体实现为 MuJoCo 桌面仿真；物体真值或感知进入观察表，每次写入强制经过 Guard，后续真机沿用此边界。
"""

from __future__ import annotations

import math
import threading
from functools import wraps
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

import mujoco
import numpy as np

from embodied.contracts.action import ActionEnvelope, ControlObservationRef
from embodied.control import kinematics
from embodied.control.actions import ActionAuthority, ActionRejected
from embodied.control.hal import (
    ActionCommand,
    EmbodimentSpec,
    JointSpec,
    Observation,
    Pose,
    WriteResult,
)
from embodied.control.simassets import stage_tabletop
from embodied.runtime.invocation import CURRENT_INVOCATION, OBSERVATION_ONLY, invocation_access
from embodied.safety.guard import Guard, GuardEvent, GuardLimits

ARM_JOINTS = ("Rotation", "Pitch", "Elbow", "Wrist_Pitch", "Wrist_Roll")
JAW_JOINT = "Jaw"
GRASP_SITE = "grasp"
OBJECT_PREFIX = "obj_"
REGION_SUFFIX = "_region"

# 夹爪关节位置与归一化开度按模型指垫几何标定。
# Jaw qpos ↔ normalized opening (calibrated against the Menagerie model's pad geometry).
JAW_CLOSED_Q = 0.0
JAW_OPEN_Q = 1.2

StepHook = Callable[[Observation, ActionCommand | None], None]


def _state_locked(method):
    """Keep observation and scene epoch consistent. 保持观测与场景代次一致。"""
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        if method.__name__ == "reset":
            if OBSERVATION_ONLY.get():
                raise RuntimeError("observation_is_read_only")
            controller = getattr(self, "_action_controller", None)
            if controller is not None and controller.runtime is not None and controller.runtime.observation_pending:
                raise ActionRejected("observation_worker_busy")
        with self._state_lock:
            return method(self, *args, **kwargs)
    return wrapped


class TabletopSim:
    """Implements the Embodiment protocol plus reach-solving for scripted skills.

    实现本体协议并为脚本技能提供可达求解。
    """

    def __init__(
        self,
        *,
        guard: Guard | None = None,
        seed: int = 0,
        on_step: StepHook | None = None,
        on_guard_event: Callable[[GuardEvent], None] | None = None,
        spawn_radial: tuple[float, float] = (0.18, 0.27),
        spawn_angle_deg: tuple[float, float] = (230.0, 310.0),
        isolated_render: bool = True,
        _staged_scene: Path | None = None,
    ) -> None:
        self._state_lock = threading.RLock()
        self._stop_fence: str | None = None
        self._stop_controller = None
        self._action_controller = None
        self._isolated_render = isolated_render
        self._render_process = None
        self._render_process_lock = threading.Lock()
        scene = stage_tabletop() if _staged_scene is None else _staged_scene
        self._scene_path = scene
        self.model = mujoco.MjModel.from_xml_path(str(scene))
        self.data = mujoco.MjData(self.model)
        self._rng = np.random.default_rng(seed)
        self._on_step = on_step
        self._last_cmd: ActionCommand | None = None
        # 默认随机化范围属于版本化任务语义，修改须新任务版本；覆盖值仅供定向采集。
        # The DEFAULTS are part of eval task semantics (tabletop_pick_place@v1 documents
        # them) — never change them without a new task version. Overrides exist for
        # targeted data collection (e.g. oversampling a failure zone).
        self._spawn_radial = (float(spawn_radial[0]), float(spawn_radial[1]))
        self._spawn_angle_deg = (float(spawn_angle_deg[0]), float(spawn_angle_deg[1]))

        m = self.model
        self._jids = [self._name2id(mujoco.mjtObj.mjOBJ_JOINT, n) for n in ARM_JOINTS]
        self._qpos_idx = np.array([m.jnt_qposadr[j] for j in self._jids])
        self._dof_idx = np.array([m.jnt_dofadr[j] for j in self._jids])
        self._lower = m.jnt_range[self._jids, 0].copy()
        self._upper = m.jnt_range[self._jids, 1].copy()
        jaw_jid = self._name2id(mujoco.mjtObj.mjOBJ_JOINT, JAW_JOINT)
        self._jaw_qpos_adr = int(m.jnt_qposadr[jaw_jid])
        self._jaw_dof_adr = int(m.jnt_dofadr[jaw_jid])
        self._act_ids = np.array([self._name2id(mujoco.mjtObj.mjOBJ_ACTUATOR, n) for n in ARM_JOINTS])
        self._jaw_act = self._name2id(mujoco.mjtObj.mjOBJ_ACTUATOR, JAW_JOINT)
        self._site_id = self._name2id(mujoco.mjtObj.mjOBJ_SITE, GRASP_SITE)
        self._home_key = self._name2id(mujoco.mjtObj.mjOBJ_KEY, "home")

        self._objects: dict[str, int] = {}
        self._object_qpos_adr: dict[str, int] = {}
        self._object_default: dict[str, np.ndarray] = {}
        # 以初始关节状态提取物体生成位姿。
        mujoco.mj_resetData(m, self.data)  # qpos0 baseline, used to capture object spawn poses
        for b in range(m.nbody):
            name = mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_BODY, b) or ""
            if name.startswith(OBJECT_PREFIX):
                self._objects[name] = b
                jadr = m.body_jntadr[b]
                if jadr >= 0 and m.jnt_type[jadr] == mujoco.mjtJoint.mjJNT_FREE:
                    adr = int(m.jnt_qposadr[jadr])
                    self._object_qpos_adr[name] = adr
                    default = self.data.qpos[adr : adr + 7].copy()
                    # 初始状态丢失 XML 位姿时回退物体坐标。
                    if np.linalg.norm(default[:3]) < 1e-9:  # qpos0 lost the XML pose; fall back to body frame
                        default = np.concatenate([m.body_pos[b], m.body_quat[b]])
                    self._object_default[name] = default
        self._region_sites: dict[str, int] = {}
        for s in range(m.nsite):
            name = mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_SITE, s) or ""
            if name.endswith(REGION_SUFFIX):
                self._region_sites[name] = s

        self.guard = guard or Guard(
            GuardLimits(joint_lower=tuple(self._lower), joint_upper=tuple(self._upper)),
            on_event=on_guard_event,
        )
        self.reset()

    # 本体接口实现。
    # -- Embodiment protocol ---------------------------------------------------

    def spec(self) -> EmbodimentSpec:
        joints = tuple(
            JointSpec(name=n, lower=float(lo), upper=float(hi))
            for n, lo, hi in zip(ARM_JOINTS, self._lower, self._upper)
        )
        jaw = JointSpec(name=JAW_JOINT, lower=JAW_CLOSED_Q, upper=JAW_OPEN_Q)
        return EmbodimentSpec(embodiment_id="sim.mujoco.so_arm100", joints=joints, gripper_joint=jaw)

    @_state_locked
    def _read_state(self) -> Observation:
        d = self.data
        qpos = tuple(float(v) for v in d.qpos[self._qpos_idx])
        qvel = tuple(float(v) for v in d.qvel[self._dof_idx])
        ee = self._site_pose()
        jaw_q = float(d.qpos[self._jaw_qpos_adr])
        opening = (jaw_q - JAW_CLOSED_Q) / (JAW_OPEN_Q - JAW_CLOSED_Q)
        objects = {
            name: Pose(pos=tuple(map(float, d.xpos[b])), quat=tuple(map(float, d.xquat[b])))
            for name, b in self._objects.items()
        }
        return Observation(
            t=float(d.time),
            qpos=qpos,
            qvel=qvel,
            gripper_opening=float(min(max(opening, 0.0), 1.0)),
            ee_pose=ee,
            objects=objects,
            extras={"regions": self.regions()},
        )

    @_state_locked
    def read(self) -> Observation:
        observation = self._read_state()
        observation.reference = self.action_controller.observe(observation.t)
        return observation

    @_state_locked
    def read_control_feedback(self) -> Observation:
        observation = self.read()
        observation.objects = {}
        observation.extras = {}
        return observation

    @_state_locked
    def read_reference_state(self) -> tuple[str, Observation]:
        return self.state_epoch, self.read()

    @_state_locked
    def write(self, cmd: ActionCommand) -> WriteResult:
        if self.action_controller.runtime is not None:
            try:
                envelope = cmd.envelope or self.prepare_action(cmd)
                return self.write_envelope(envelope)
            except (ActionRejected, ValueError) as exc:
                return self.reject_action(str(exc))
        if self._stop_fence:
            return WriteResult(applied=False, reason="stop_reconciliation_pending")
        with invocation_access() as allowed:
            if not allowed:
                return WriteResult(applied=False, reason="invocation_revoked_or_expired")
            applied, result = self.guard.gate(cmd, self._read_state())
            if applied is None:
                return result
            self.data.ctrl[self._act_ids] = np.asarray(applied.joint_targets)
            if applied.gripper is not None:
                self.data.ctrl[self._jaw_act] = JAW_CLOSED_Q + applied.gripper * (JAW_OPEN_Q - JAW_CLOSED_Q)
            self._last_cmd = applied
            return result

    @_state_locked
    def prepare_action(self, cmd: ActionCommand, reference: ControlObservationRef | None = None) -> ActionEnvelope:
        return self.action_controller.make(cmd, reference)

    @_state_locked
    def reject_action(self, reason: str) -> WriteResult:
        permit = CURRENT_INVOCATION.get()
        if permit is not None:
            permit.reject(reason)
        if self._action_controller is not None:
            self._action_controller.record_decision(applied=False, reason=reason)
        return WriteResult(applied=False, reason=reason)

    @_state_locked
    def write_envelope(self, envelope: ActionEnvelope) -> WriteResult:
        if self._stop_fence:
            return self.reject_action("stop_reconciliation_pending")
        with invocation_access() as allowed:
            if not allowed:
                return self.reject_action("invocation_revoked_or_expired")
            try:
                envelope = self.action_controller.validate(envelope, CURRENT_INVOCATION.get())
            except (ActionRejected, ValueError) as exc:
                return self.reject_action(str(exc))
            cmd = ActionCommand(joint_targets=envelope.joint_targets, gripper=envelope.gripper, source=envelope.source)
            applied, result = self.guard.gate(cmd, self._read_state())
            if applied is None:
                return self.reject_action(result.reason)
            self.data.ctrl[self._act_ids] = np.asarray(applied.joint_targets)
            if applied.gripper is not None:
                self.data.ctrl[self._jaw_act] = JAW_CLOSED_Q + applied.gripper * (JAW_OPEN_Q - JAW_CLOSED_Q)
            applied.envelope = envelope
            CURRENT_INVOCATION.get().action_deadline = envelope.valid_until_monotonic
            self._last_cmd = applied
            self.action_controller.record_decision(applied=True, clamped=result.clamped)
            return result

    @_state_locked
    def step(self, n: int = 1) -> None:
        if self._stop_fence or self.guard.halted:
            permit = CURRENT_INVOCATION.get()
            if permit is not None:
                permit.reject("controller_halted_or_fenced")
            return
        for _ in range(n):
            with invocation_access() as allowed:
                if not allowed:
                    return
                if self.action_controller.runtime is not None and not self.action_controller.can_step(CURRENT_INVOCATION.get()):
                    return
                mujoco.mj_step(self.model, self.data)
        if self._on_step is not None:
            self._on_step(self.read(), self._last_cmd)

    @_state_locked
    def reset(self, *, randomize: bool = False) -> Observation:
        if self._stop_fence:
            raise RuntimeError("stop_reconciliation_pending")
        if self._action_controller is not None:
            self._action_controller.require_idle()
            self._action_controller.invalidate()
        self.state_epoch = uuid4().hex
        # 上游 home 关键帧没有新增物体自由关节；仅对机械臂和夹爪应用关键帧，物体使用生成位姿，避免零填充导致传送到基座。
        # The upstream "home" keyframe predates our scene objects (MuJoCo zero-pads the
        # extra free-joint slots, which would teleport objects into the arm base), so
        # apply it selectively: arm+jaw from the keyframe, objects from their spawn poses.
        m = self.model
        mujoco.mj_resetData(m, self.data)
        key_qpos = m.key_qpos[self._home_key]
        self.data.qpos[self._qpos_idx] = key_qpos[self._qpos_idx]
        self.data.qpos[self._jaw_qpos_adr] = key_qpos[self._jaw_qpos_adr]
        self.data.ctrl[:] = m.key_ctrl[self._home_key]
        for name, adr in self._object_qpos_adr.items():
            self.data.qpos[adr : adr + 7] = self._object_default[name]
        if randomize:
            self._randomize_objects()
        self.guard.reset()
        self._last_cmd = None
        mujoco.mj_forward(m, self.data)
        # 伺服保持初始姿态，等待自由物体重力沉降。
        self.step(100)  # let free objects settle under gravity while servos hold home
        return self.read()

    # 脚本技能使用的扩展能力。
    # -- extras used by scripted skills ---------------------------------------

    @property
    def timestep(self) -> float:
        return float(self.model.opt.timestep)

    @property
    def stop_controller(self):
        if self._stop_controller is None:
            from embodied.control.stopping import SimStopController

            self._stop_controller = SimStopController(self)
        return self._stop_controller

    @property
    def action_controller(self):
        if self._action_controller is None:
            self._action_controller = ActionAuthority(self)
        return self._action_controller

    @_state_locked
    def set_hooks(
        self,
        on_step: StepHook | None = None,
        on_guard_event: Callable[[GuardEvent], None] | None = None,
    ) -> None:
        """Attach/detach per-episode listeners (recorder wiring).

        挂接或解除本局录制监听器。
        """
        self._on_step = on_step
        self.guard.set_listener(on_guard_event)

    def arm_qpos(self) -> np.ndarray:
        return self.data.qpos[self._qpos_idx].copy()

    def home_qpos(self) -> np.ndarray:
        return self.model.key_qpos[self._home_key][self._qpos_idx].copy()

    def solve_reach(
        self, target_pos: Any, *, q_init: np.ndarray | None = None, approach_down: bool = True
    ) -> kinematics.IKResult:
        return kinematics.solve_ik(
            self.model,
            GRASP_SITE,
            np.asarray(target_pos, dtype=float),
            self.arm_qpos() if q_init is None else np.asarray(q_init, dtype=float),
            self._qpos_idx,
            self._dof_idx,
            base_qpos=self.data.qpos.copy(),
            target_axis_world=(0.0, 0.0, -1.0) if approach_down else None,
            joint_lower=self._lower,
            joint_upper=self._upper,
        )

    def object_pos(self, name: str) -> np.ndarray:
        return self.data.xpos[self._objects[name]].copy()

    def regions(self) -> dict[str, dict[str, tuple[float, float, float]]]:
        out: dict[str, dict[str, tuple[float, float, float]]] = {}
        for name, s in self._region_sites.items():
            center = tuple(float(v) for v in self.data.site_xpos[s])
            half = tuple(float(v) for v in self.model.site_size[s])
            out[name] = {"center": center, "half": half}
        return out

    def _renderer_for(self, width: int, height: int, *, depth: bool) -> "mujoco.Renderer":
        """Renderers are cached per (THREAD, size, kind).

        Sized at construction: a cached 320x240 renderer silently serving a 640x480
        request breaks camera geometry downstream. Thread-keyed: GL contexts bind to
        the creating thread — sharing one renderer between the main thread and a
        perception render thread yields stale/garbage frames (WGL make-current
        failures), so each thread owns its instances outright.

        渲染器按线程、尺寸和类型缓存；尺寸错误破坏相机几何，跨线程共享 GL 上下文会产生陈旧帧或 WGL 失败，因此各线程独占实例。
        """
        cache: dict[tuple[int, int, int, bool], mujoco.Renderer] = self.__dict__.setdefault("_renderers", {})
        key = (threading.get_ident(), width, height, depth)
        r = cache.get(key)
        if r is None:
            r = mujoco.Renderer(self.model, height=height, width=width)
            if depth:
                r.enable_depth_rendering()
            cache[key] = r
        return r

    def render(self, camera: str = "side", width: int = 640, height: int = 480) -> np.ndarray:
        if self._isolated_render:
            return self._render_copy(camera, width, height, False)[0]
        with self._state_lock:
            r = self._renderer_for(width, height, depth=False)
            r.update_scene(self.data, camera=camera)
            return r.render()

    def render_rgbd(self, camera: str = "side", width: int = 640, height: int = 480):
        """RGB frame + metric depth map (meters along the view axis) — perception input.

        感知输入为 RGB 与沿视轴的米制深度图。
        """
        if self._isolated_render:
            return self._render_copy(camera, width, height, True)
        with self._state_lock:
            rgb = self.render(camera, width, height)
            d = self._renderer_for(width, height, depth=True)
            d.update_scene(self.data, camera=camera)
            return rgb, d.render()

    def render_jpeg(self, camera: str = "side", width: int = 640, height: int = 480) -> bytes:
        if self._isolated_render:
            return self._render_copy(camera, width, height, False, jpeg=True)
        import io

        from PIL import Image
        buffer = io.BytesIO()
        Image.fromarray(self.render(camera, width, height)).save(buffer, format="JPEG", quality=80)
        return buffer.getvalue()

    def prepare_renderer(self, width: int = 640, height: int = 480, depth: bool = False):
        if not self._isolated_render:
            return
        from embodied.runtime.compute import ComputeProcess, ComputeUnavailable

        with self._render_process_lock:
            if self._render_process is None:
                self._render_process = ComputeProcess({"backend": "render", "scene": str(self._scene_path),
                                                       "asset_digest": self.stop_controller.profile.asset_digest,
                                                       "warmup": {"width": width, "height": height, "depth": depth}})
            worker = self._render_process
        metadata = worker.start()
        if metadata.get("nq") != self.model.nq or metadata.get("nv") != self.model.nv:
            worker.close()
            raise ComputeUnavailable("render_model_mismatch")

    def prepare_sensor_view(self, camera: str, width: int, height: int) -> None:
        # 进程内的 GL 上下文仍由首次采样的渲染线程创建与销毁。
        # In-process GL contexts remain owned by the thread that takes the first sample.
        if self._isolated_render:
            self.render_rgbd(camera, width, height)

    def _copy_render_state(self, camera: str):
        from embodied.contracts.compute import encode_array
        from embodied.control.render_worker import CAMERA_FIELDS, DATA_FIELDS, POSE_FIELDS

        with self._state_lock:
            if mujoco.mj_name2id(self.model, mujoco.mjtObj.mjOBJ_CAMERA, camera) < 0:
                raise ValueError("unknown camera")
            epoch = self.state_epoch
            state = {name: encode_array(getattr(self.data, name).copy()) for name in DATA_FIELDS}
            state.update({name: encode_array(getattr(self.data, name).copy()) for name in POSE_FIELDS})
            state.update({name: encode_array(getattr(self.model, name).copy()) for name in CAMERA_FIELDS})
            state["time"] = float(self.data.time)
            return epoch, state

    def _render_copy(self, camera, width, height, depth, *, jpeg=False):
        import base64

        from embodied.contracts.compute import decode_array
        from embodied.control.render_worker import ensure_render_format
        from embodied.runtime.compute import ComputeUnavailable

        if type(width) is not int or type(height) is not int or not 0 < width <= 1024 or not 0 < height <= 1024:
            raise ValueError("invalid render dimensions")
        self.prepare_renderer(width, height, depth)
        epoch, state = self._copy_render_state(camera)

        def validate(reply):
            expected = ({"epoch", "time", "jpeg"} if jpeg else
                        {"epoch", "time", "rgb", "depth"} if depth else {"epoch", "time", "rgb"})
            if (set(reply) != expected or reply["epoch"] != epoch or type(reply["time"]) not in (float, int)
                    or reply["time"] != state["time"]):
                raise ValueError("render_snapshot_mismatch")
            if jpeg:
                raw = base64.b64decode(reply["jpeg"], validate=True)
                if not 4 <= len(raw) <= 4 * 1024 * 1024 or not raw.startswith(b"\xff\xd8") or not raw.endswith(b"\xff\xd9"):
                    raise ValueError("invalid JPEG response")
                return raw
            rgb = decode_array(reply["rgb"], dtype="uint8", shape=(height, width, 3))
            distance = decode_array(reply["depth"], dtype="float32", shape=(height, width)) if depth else None
            return rgb, distance

        ensure_render_format(self._render_process, width, height, depth)
        result = self._render_process.call("jpeg" if jpeg else "render", {
            "state": state, "camera": camera, "width": width, "height": height, "depth": depth, "epoch": epoch,
        }, validate=validate)
        with self._state_lock:
            if self.state_epoch != epoch:
                raise ComputeUnavailable("render_scene_changed")
        return result

    def restart_renderer(self):
        self.action_controller.require_idle()
        if self.action_controller.runtime is not None:
            self.action_controller.runtime.check_thread()
        if self._render_process is not None:
            self._render_process.restart()

    def cancel_render(self):
        worker = self._render_process
        if worker is not None and worker.busy:
            worker.request_stop()

    @_state_locked
    def camera_model(self, camera: str = "side", width: int = 640, height: int = 480):
        from embodied.control.camera import CameraModel

        return CameraModel.from_mujoco(self.model, self.data, camera, width, height)

    def close_renderers(self) -> None:
        """Reap isolated rendering; reference GL resources remain thread-owned.

        回收隔离渲染；参考模式 GL 资源仍由其线程释放。
        """
        if self._render_process is not None:
            self._render_process.close()
            self._render_process = None
        cache = self.__dict__.get("_renderers", {})
        for key in [key for key in cache if key[0] == threading.get_ident()]:
            cache.pop(key).close()

    def close(self):
        self.close_renderers()

    def __del__(self):
        try:
            self.close_renderers()
        except Exception:
            pass

    # 内部实现。
    # -- internals -------------------------------------------------------------

    def _name2id(self, objtype: int, name: str) -> int:
        oid = mujoco.mj_name2id(self.model, objtype, name)
        if oid < 0:
            raise ValueError(f"{name!r} (type {objtype}) not found in model")
        return oid

    def _site_pose(self) -> Pose:
        pos = self.data.site_xpos[self._site_id]
        quat = np.zeros(4)
        mujoco.mju_mat2Quat(quat, self.data.site_xmat[self._site_id])
        return Pose(pos=tuple(map(float, pos)), quat=tuple(map(float, quat)))

    def _randomize_objects(self) -> None:
        """Uniform placement in the (calibrated, or overridden) reachable sector, away from the bin.

        在已标定或覆盖的可达扇区均匀放置，避开容器。
        """
        for name, adr in self._object_qpos_adr.items():
            for _ in range(64):
                r = self._rng.uniform(*self._spawn_radial)
                theta = self._rng.uniform(
                    math.radians(self._spawn_angle_deg[0]), math.radians(self._spawn_angle_deg[1])
                )
                x, y = r * math.cos(theta), r * math.sin(theta)
                # 与容器保持间隔。
                if math.hypot(x - 0.16, y + 0.18) < 0.10:  # keep clear of the bin
                    continue
                self.data.qpos[adr : adr + 7] = [x, y, 0.0155, 1.0, 0.0, 0.0, 0.0]
                break
