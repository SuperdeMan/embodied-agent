"""Versioned eval runner: load a task file, run episodes through the FULL engine path,
judge against sim ground truth, persist a machine-readable result.

Task files are immutable per version (eval/tasks/); results land in outputs/eval/
(gitignored); the append-only human ledger is eval/BASELINES.md.


版本化任务经完整引擎执行，真值裁判并落盘机器可读结果；任务版本不可变，人工基线账本只追加。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import yaml

from embodied.cognition.world_state import WorldSnapshot, object_in_region
from embodied.data_engine.failures import eval_failure_category
from embodied.runtime.obs.redact import gate_content
from embodied.runtime.observation import OBSERVATION_TIMEOUT_S, ObservationUnavailable

TASK_SCHEMA = "eval.task/v1"
RESULT_SCHEMA = "eval.result/v1"
INTERRUPTED_SCHEMA = "eval.interrupted/v1"
logger = logging.getLogger("data_engine.evaluation")


@dataclass
class EvalTask:
    name: str
    version: str
    command: str
    embodiment: str
    seeds: list[int]
    per_seed: int
    judge: dict[str, Any]
    pass_threshold: float
    randomization: dict[str, Any] = field(default_factory=dict)
    path: str = ""

    @property
    def task_id(self) -> str:
        return f"{self.name}@{self.version}"

    @classmethod
    def load(cls, path: Path | str) -> "EvalTask":
        path = Path(path)
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if data.get("schema") != TASK_SCHEMA:
            raise ValueError(f"{path}: expected schema {TASK_SCHEMA!r}, got {data.get('schema')!r}")
        episodes = data.get("episodes") or {}
        return cls(
            name=str(data["name"]),
            version=str(data["version"]),
            command=str(data["command"]),
            embodiment=str(data.get("embodiment", "")),
            seeds=[int(s) for s in episodes.get("seeds", [0])],
            per_seed=int(episodes.get("per_seed", 10)),
            judge=dict(data.get("judge") or {}),
            pass_threshold=float(data.get("pass_threshold", 0.8)),
            randomization=dict(data.get("randomization") or {}),
            path=str(path),
        )

    def judge_success(self, snap: WorldSnapshot) -> bool:
        j = self.judge
        if j.get("predicate") != "object_in_region":
            raise ValueError(f"unsupported judge predicate {j.get('predicate')!r}")
        return object_in_region(
            snap, str(j.get("object", "")), str(j.get("region", "")),
            margin=float(j.get("margin_m", 0.0)),
        )


def _truth_obs(sim):
    """Judges read ground truth even when the agent runs on perception (D015):
    a PerceivedSim exposes read_truth(); a bare sim IS the truth.

    感知模式下裁判仍调用 read_truth，裸仿真本身提供真值。
    """
    return sim.read_truth() if hasattr(sim, "read_truth") else sim.read()


async def _close_sim(sim) -> None:
    """Per-seed sims that own resources (perception render threads) must release
    them deterministically; bare sims have no close() and skip as a no-op.

    有渲染线程等资源的仿真须确定性关闭，裸仿真无 close 时跳过。
    """
    registry = getattr(sim, "_eval_registry", None)
    if registry is not None:
        await registry.drain_compute()
        registry.close()
    fn = getattr(sim, "close", None)
    if callable(fn):
        fn()


def _git_commit(source_root: Path | None = None) -> str:
    root = source_root or Path(__file__).resolve().parents[3]
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=10,
            cwd=root,
        )
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    # 发行镜像没有 Git 元数据，要求其构建身份与清单一致。
    # Archive images lack Git metadata; require an agreeing build identity and release manifest.
    release = os.environ.get("EMBODIED_RELEASE", "")
    if len(release) == 40 and all(c in "0123456789abcdef" for c in release):
        try:
            manifest = json.loads((root / "bundle-manifest.json").read_text(encoding="utf-8"))
            if isinstance(manifest, dict) and manifest.get("commit") == release:
                return release[:7]
        except (OSError, ValueError):
            pass
    return ""


@dataclass
class EvalReport:
    task_id: str
    episodes: list[dict[str, Any]]
    passed: bool
    out_path: Path | None
    release_check: dict | None = None

    @property
    def wins(self) -> int:
        return sum(1 for e in self.episodes if e["success"])

    @property
    def rate(self) -> float:
        return self.wins / len(self.episodes) if self.episodes else 0.0


async def run_task(
    task: EvalTask,
    *,
    make_sim,
    make_engine,
    record: bool = False,
    check_release: bool = False,
    out_dir: Path | str | None = None,
    progress=print,
) -> EvalReport:
    """Run all task episodes. make_sim(seed) -> TabletopSim; make_engine(sim) -> engine.

    Fresh sim AND fresh engine per seed group / episode keep episodes independent;
    success is judged from ground truth, never from the agent's report.


    每个种子新建仿真、每局新建引擎以保持独立，结果由真值判断。
    """
    recorder = None
    if record:
        from embodied.data_engine import EpisodeRecorder

        recorder = EpisodeRecorder()

    episodes: list[dict[str, Any]] = []
    current: dict[str, Any] = {}
    try:
        await _run_seed_groups(task, make_sim, make_engine, recorder, episodes, current, progress, check_release)
    except (Exception, asyncio.CancelledError) as exc:
        report = EvalReport(task_id=task.task_id, episodes=episodes, passed=False, out_path=None)
        interruption = {**current, "error_type": type(exc).__name__, "detail": gate_content(str(exc), 300)}
        if exc.__context__ is not None:
            interruption["prior_error"] = {"error_type": type(exc.__context__).__name__,
                                           "detail": gate_content(str(exc.__context__), 300)}
        try:
            path = _persist(task, report, out_dir, interruption=interruption, check_release=check_release)
            logger.warning("incomplete evaluation saved: %s", path)
        except Exception as storage_error:
            exc.add_note(f"interrupted evaluation could not be saved: {type(storage_error).__name__}")
        raise

    report = EvalReport(task_id=task.task_id, episodes=episodes, passed=False, out_path=None)
    report.passed = report.rate >= task.pass_threshold
    report.out_path = _persist(task, report, out_dir, check_release=check_release)
    return report


async def _wait_for_previous_observation(sim):
    registry = getattr(sim, "_eval_registry", None)
    if not getattr(registry, "observation_pending", False):
        return
    loop = asyncio.get_running_loop()
    deadline = loop.time() + OBSERVATION_TIMEOUT_S
    while registry.observation_pending:
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise ObservationUnavailable("previous_episode_observation_still_running")
        await asyncio.sleep(min(0.005, remaining))


async def _run_seed_groups(task, make_sim, make_engine, recorder, episodes, current, progress, check_release):
    idx = 0
    for seed in task.seeds:
        current.clear()
        current.update(seed=seed, index=idx + 1, stage="create_sim")
        sim = make_sim(seed)
        try:
            for k in range(task.per_seed):
                idx += 1
                current.clear()
                current.update(seed=seed, index=idx, stage="reset")
                if k:
                    await _wait_for_previous_observation(sim)
                sim.reset(randomize=True)
                truth0 = _truth_obs(sim)
                start_pos = tuple(round(v, 4) for v in truth0.objects[task.judge.get("object", "obj_cube")].pos)
                engine = make_engine(sim)
                writer = None
                if recorder is not None:
                    writer = recorder.start(
                        task=task.command, embodiment_id=sim.spec().embodiment_id,
                        seed=seed, extra_meta={"eval_task": task.task_id, "episode_index": idx},
                    )
                    current["episode_dir"] = str(writer.path)
                    sim.set_hooks(
                        on_step=writer.on_step,
                        on_guard_event=lambda e, w=writer: w.on_event("safety", {"kind": e.kind, "reason": e.reason}),
                    )
                episode_dir = ""
                try:
                    current["stage"] = "turn"
                    turn = await engine.turn(task.command)
                    current["stage"] = "judge"
                    end_state = _truth_obs(sim)
                    snap = WorldSnapshot.from_observation(end_state)
                    success = task.judge_success(snap)
                    if check_release:
                        current["stage"] = "release_check"
                        contact = sim._eval_release_contacts(end_state)
                    if writer:
                        for r in turn.results:
                            writer.on_event("skill_end", {"step": r.step_id, "status": r.status.value,
                                                          "detail": (r.detail or r.error)[:200]})
                        episode_dir = str(writer.finish(bool(success), detail=turn.text[:200]))
                except (Exception, asyncio.CancelledError) as e:
                    if writer:
                        episode_dir = str(writer.abort(repr(e)))
                    raise
                finally:
                    if recorder is not None:
                        sim.set_hooks(None, None)
                steps = [
                    {"id": r.step_id, "status": r.status.value, "detail": (r.detail or r.error)[:160]}
                    for r in turn.results
                ]
                episode = {
                    "index": idx, "seed": seed, "start_pos": start_pos, "success": bool(success),
                    "steps": steps, "report": turn.text[:300], "episode_dir": episode_dir,
                }
                if check_release:
                    episode["release_contacts"] = contact
                if not success:
                    episode["failure_category"] = eval_failure_category(episode)
                episodes.append(episode)
                summary = " ".join(f"{s['id']}={s['status']}" for s in steps) or "no-steps"
                progress(f"[{task.task_id}] episode {idx:>3}: seed={seed} pos={start_pos[:2]} "
                         f"{summary} -> {'SUCCESS' if success else 'FAIL'}")
            current["stage"] = "close_seed"
        finally:
            try:
                await _close_sim(sim)
            except Exception as close_error:
                current["cleanup_error"] = gate_content(str(close_error), 160)
                raise


def _persist(task: EvalTask, report: EvalReport, out_dir: Path | str | None, *, interruption: dict | None = None,
             check_release: bool = False) -> Path:
    root = Path(out_dir or os.getenv("EVAL_OUT_DIR", "outputs/eval"))
    root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    out = root / f"{task.name}@{task.version}-{stamp}-{uuid4().hex}.json"
    for episode in report.episodes:
        if episode["episode_dir"]:
            directory = Path(episode["episode_dir"]).resolve()
            try:
                episode["episode_relative_to_report"] = Path(os.path.relpath(directory, root.resolve())).as_posix()
            except ValueError:
                # Windows 上不同卷之间只能保留绝对路径。 / Windows cross-volume paths must remain absolute.
                episode["episode_relative_to_report"] = str(directory)
    payload = {
        "schema": RESULT_SCHEMA if interruption is None else INTERRUPTED_SCHEMA,
        "task": {"id": task.task_id, "file": task.path, "command": task.command,
                 "judge": task.judge, "randomization": task.randomization,
                 "pass_threshold": task.pass_threshold},
        "commit": _git_commit(),
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "total": len(report.episodes),
        "planned_total": len(task.seeds) * task.per_seed,
        "complete": interruption is None,
        "wins": report.wins,
        "rate": round(report.rate, 4) if interruption is None else None,
        "passed": report.passed,
        "failures": [e for e in report.episodes if not e["success"]],
        "episodes": report.episodes,
    }
    if check_release:
        released = sum(e["release_contacts"]["released"] for e in report.episodes)
        steps_ok = all(e["steps"] and all(s["status"] == "ok" for s in e["steps"]) for e in report.episodes)
        total = payload["planned_total"]
        report.release_check = {"released": released, "planned_total": total,
                                "passed": (interruption is None and total > 0 and steps_ok
                                           and len(report.episodes) == report.wins == released == total)}
        payload["release_check"] = report.release_check
    if interruption is not None:
        payload["interruption"] = interruption
    partial = out.with_suffix(".partial")
    try:
        partial.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        partial.replace(out)
    finally:
        partial.unlink(missing_ok=True)
    return out
