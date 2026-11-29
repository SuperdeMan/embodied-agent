"""PolicyProvider family: learned-skill inference (docs/architecture.md §5/§7, D014).

Training happens in the ``learn`` dependency group (torch); deployment runs an
exported ONNX artifact in the ``policy`` group (onnxruntime only — no torch at
runtime, ever). The artifact is a single .onnx file whose embedded metadata carries
its full IO contract (chunk size, control rate, dims, feature layout);
``scripts/export_onnx.py`` produces it from a lerobot ACT checkpoint with the
normalization baked into the graph, so callers feed raw observations and receive
absolute joint targets.


训练与部署依赖隔离：torch 属学习组，运行时只用 ONNX Runtime。单文件模型元数据携带动作块、频率、维度和布局；归一化在图内，输入原始观测，输出绝对关节目标。
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

POLICY_ONNX_SCHEMA = "embodied.policy.onnx/v1"

# 图输入输出名称与导出脚本共享；ONNX 使用下划线，数据集字段仍保留点号。
# Graph IO names, shared with scripts/export_onnx.py (dots are not valid ONNX names,
# hence underscores; the dataset-side names remain observation.state etc.).
INPUT_STATE = "observation_state"
INPUT_ENV = "environment_state"
OUTPUT_CHUNK = "action_chunk"


@dataclass(frozen=True)
class PolicyMeta:
    """IO contract of a policy artifact (parsed from ONNX embedded metadata).

    从 ONNX 元数据解析策略输入输出契约。
    """

    chunk_size: int
    control_hz: float
    state_dim: int
    env_dim: int
    action_dim: int
    task: str = ""
    state_names: tuple[str, ...] = ()
    env_names: tuple[str, ...] = ()
    # 来源信息为检查点路径或数据集 ID。
    source: str = ""  # provenance: checkpoint path / dataset id


class BasePolicyProvider(ABC):
    """A learned policy: observations in, an absolute-target action chunk out.

    学习策略接收观察，返回绝对目标动作块。
    """

    @property
    @abstractmethod
    def meta(self) -> PolicyMeta: ...

    def reset(self) -> None:
        """Clear per-rollout state (action queues, ensembling). Default: stateless.

        每局清除动作队列或融合状态；默认无状态。
        """
        return None

    @abstractmethod
    def act(self, state: np.ndarray, env: np.ndarray) -> np.ndarray:
        """``(state_dim,)``, ``(env_dim,)`` -> ``(chunk_size, action_dim)`` targets.

        状态和环境向量转换为动作块矩阵。
        """


class OnnxPolicy(BasePolicyProvider):
    """ONNX Runtime inference over an exported policy artifact (CPU by default).

    默认在 CPU 上执行已导出 ONNX 策略。
    """

    def __init__(self, path: Path | str) -> None:
        try:
            import onnxruntime as ort
        except ImportError as e:  # pragma: no cover - exercised only without the policy group
            raise RuntimeError(
                "onnxruntime is required for policy inference: uv sync --group policy (D014)"
            ) from e
        self.path = Path(path)
        options = ort.SessionOptions()
        options.intra_op_num_threads = options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        options.add_session_config_entry("session.inter_op.allow_spinning", "0")
        self.session = ort.InferenceSession(str(self.path), sess_options=options, providers=["CPUExecutionProvider"])
        md = dict(self.session.get_modelmeta().custom_metadata_map)
        if md.get("embodied.schema") != POLICY_ONNX_SCHEMA:
            raise ValueError(
                f"{self.path}: not an embodied policy artifact "
                f"(schema={md.get('embodied.schema')!r}; export with scripts/export_onnx.py)"
            )
        self._meta = PolicyMeta(
            chunk_size=int(md["chunk_size"]),
            control_hz=float(md["control_hz"]),
            state_dim=int(md["state_dim"]),
            env_dim=int(md["env_dim"]),
            action_dim=int(md["action_dim"]),
            task=md.get("task", ""),
            state_names=tuple(json.loads(md.get("state_names", "[]"))),
            env_names=tuple(json.loads(md.get("env_names", "[]"))),
            source=md.get("source", ""),
        )

    @property
    def meta(self) -> PolicyMeta:
        return self._meta

    def act(self, state: np.ndarray, env: np.ndarray) -> np.ndarray:
        m = self._meta
        state = np.asarray(state, dtype=np.float32).reshape(m.state_dim)
        env = np.asarray(env, dtype=np.float32).reshape(m.env_dim)
        (chunk,) = self.session.run([OUTPUT_CHUNK], {INPUT_STATE: state[None], INPUT_ENV: env[None]})
        out = np.asarray(chunk, dtype=np.float32)[0]
        if out.shape != (m.chunk_size, m.action_dim):
            raise ValueError(f"{self.path}: model returned {out.shape}, metadata says {(m.chunk_size, m.action_dim)}")
        return out


class MockChunkPolicy(BasePolicyProvider):
    """Deterministic test double: ``fn(state, env) -> chunk`` with a declared meta.

    带元数据的确定性策略测试替身。
    """

    def __init__(self, meta: PolicyMeta, fn: Callable[[np.ndarray, np.ndarray], np.ndarray]) -> None:
        self._meta = meta
        self._fn = fn
        self.resets = 0
        self.calls = 0

    @property
    def meta(self) -> PolicyMeta:
        return self._meta

    def reset(self) -> None:
        self.resets += 1

    def act(self, state: np.ndarray, env: np.ndarray) -> np.ndarray:
        self.calls += 1
        out = np.asarray(self._fn(np.asarray(state), np.asarray(env)), dtype=np.float32)
        return out.reshape(self._meta.chunk_size, self._meta.action_dim)


def build_policy_provider(path: Path | str, *, isolated: bool = False) -> BasePolicyProvider:
    """Factory (mirrors build_provider/build_asr_provider): one artifact kind today.

    策略工厂当前只支持一种模型产物类型。
    """
    if isolated:
        from embodied.providers.isolated import ProcessPolicy
        return ProcessPolicy(path)
    return OnnxPolicy(path)
