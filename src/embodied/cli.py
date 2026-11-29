"""agent-core entry points.

`embodied chat` — text conversation with mock skills (M0 DoD; no hardware, no keys).
`embodied sim`  — tabletop MuJoCo sim: chat control, or `--eval N` headless episodes
                  with optional episode recording (M1).
Voice/console and the split control/guardian services are also exposed here.


Agent 核心入口：chat 使用模拟技能，sim 支持交互或无界面评测与可选录制；另提供语音控制台和进程服务入口。
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from typing import Any


def main(argv: list[str] | None = None) -> int:
    # Windows 管道可能使用旧代码页；交互终端输入输出不受影响。
    try:  # Windows may default pipes/console to a legacy codepage; interactive console IO is unaffected
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except Exception:
        pass
    parser = argparse.ArgumentParser(prog="embodied", description="Embodied agent runtime CLI")
    sub = parser.add_subparsers(dest="cmd")

    chat = sub.add_parser("chat", help="text-mode conversation with the agent core (mock skills)")
    _add_common(chat)

    sim = sub.add_parser("sim", help="tabletop simulation: chat control, or headless eval")
    _add_common(sim)
    sim.add_argument("--eval", type=int, default=0, metavar="N", help="quick eval: N episodes on --seed (ad-hoc, not versioned)")
    sim.add_argument("--task", default="", metavar="YAML", help="versioned eval task file (eval/tasks/*.yaml); overrides --eval")
    sim.add_argument("--check-release", action="store_true", help="also require open jaws and independent bin-floor contact")
    sim.add_argument("--seed", type=int, default=0)
    sim.add_argument("--ledger", default="outputs/runtime/operations.sqlite3", help="durable ledger for interactive mode")
    sim.add_argument("--record", action="store_true", help="record episodes to outputs/episodes (EPISODES_DIR)")
    sim.add_argument("--snapshot", default="", help="save a scene PNG to this path on exit")
    sim.add_argument("--remote", default="", metavar="ADDR", help="drive a serve-control process instead of a local sim")
    sim.add_argument("--guardian", default="", metavar="ADDR", help="stream agent heartbeats to this guardian (with --remote)")
    _add_rpc_tls(sim, server=False)
    sim.add_argument("--guardian-tls-server-name", default="", help="optional TLS server-name override for guardian")
    sim.add_argument("--pick-policy", default="", metavar="ONNX",
                     help="serve skill.manip.pick from this learned policy (same manifest, needs --group policy)")
    sim.add_argument("--place-policy", default="", metavar="ONNX",
                     help="serve skill.manip.place from this learned policy")
    sim.add_argument("--perception", choices=["off", "color", "color-position", "dino"], default="off",
                     help="color fits masked cube faces; color-position uses the legacy centroid; the judge uses sim truth")
    sim.add_argument("--in-process-sim", action="store_true",
                     help="run MuJoCo physics in-process instead of an isolated physical control worker (reference mode)")

    collect = sub.add_parser("collect", help="scripted-expert data collection: record randomized pick&place episodes")
    collect.add_argument("--episodes", type=int, default=50)
    collect.add_argument("--seed", type=int, default=0)
    collect.add_argument("--object", default="obj_cube")
    collect.add_argument("--region", default="bin_region")
    collect.add_argument("--command", default="", help="task label for the dataset (defaults to the eval command)")
    collect.add_argument("--out", default="", help="episodes root (default outputs/episodes, or EPISODES_DIR)")
    collect.add_argument("--radial", nargs=2, type=float, metavar=("LO", "HI"),
                         help="override spawn radius range (m) for targeted collection")
    collect.add_argument("--angle", nargs=2, type=float, metavar=("LO", "HI"),
                         help="override spawn angle range (deg)")

    tele = sub.add_parser("teleop", help="keyboard teleoperation of the tabletop sim (records episodes)")
    tele.add_argument("--seed", type=int, default=0)
    tele.add_argument("--step", type=float, default=0.01, metavar="M", help="cartesian jog step in meters")
    tele.add_argument("--command", default="", help="task label for recorded episodes (defaults to the eval command)")
    tele.add_argument("--out", default="", help="episodes root (default outputs/episodes, or EPISODES_DIR)")
    tele.add_argument("--no-record", action="store_true")
    tele.add_argument("--ledger", default="outputs/runtime/operations.sqlite3")

    conv = sub.add_parser("convert", help="convert recorded episodes into a LeRobotDataset (needs --group learn)")
    conv.add_argument("--root", default="", help="episodes root (default outputs/episodes, or EPISODES_DIR)")
    conv.add_argument("--out", required=True, help="dataset output directory (must not exist yet)")
    conv.add_argument("--fps", type=int, default=50)
    conv.add_argument("--segment", choices=["episode", "skill"], default="episode",
                      help="one dataset episode per recording, or split at skill boundaries")
    conv.add_argument("--skills", nargs="*", default=[],
                      help="skill mode: keep only these skills' segments (per-skill policy datasets)")
    conv.add_argument("--include-failures", action="store_true", help="also convert success=false episodes")
    conv.add_argument("--repo-id", default="", help="dataset repo id (default local/<out dirname>)")

    failures = sub.add_parser("failures", help="index failed eval runs and recorded episodes")
    failures.add_argument("--root", action="append", help="eval or episode file/directory; repeat for several roots")
    failures.add_argument("--category", help="filter by recorded failure category")

    replay = sub.add_parser("replay", help="inspect a recorded timeline or a single control sample")
    replay.add_argument("episode", help="episode directory containing meta.json and steps.npz")
    replay.add_argument("--frame", type=int, help="zero-based recorded sample")

    console = sub.add_parser("console", help="web console: voice/text control of the tabletop sim")
    _add_common(console)
    console.add_argument("--host", default="127.0.0.1")
    console.add_argument("--port", type=int, default=8390)
    console.add_argument("--seed", type=int, default=0)
    console.add_argument("--record", action="store_true", help="record each conversation turn to EPISODES_DIR")
    console.add_argument("--ledger", default="outputs/runtime/operations.sqlite3")
    console.add_argument("--operator-policy", default="", help="explicit trusted proxy and operator allowlist JSON")
    console.add_argument("--in-process-sim", action="store_true",
                         help="run MuJoCo physics in-process instead of an isolated physical control worker (reference mode)")

    sc = sub.add_parser("serve-control", help="realtime-control process (gRPC ControlService)")
    sc.add_argument("--port", type=int, default=8391)
    sc.add_argument("--seed", type=int, default=0)
    sc.add_argument("--require-supervisor", action="store_true",
                    help="halt unless the safety guardian holds SupervisorLink (production topology)")
    sc.add_argument("--mock", action="store_true", help="serve mock skills instead of the sim (no mujoco)")
    sc.add_argument("--in-process-sim", action="store_true",
                    help="run MuJoCo physics in-process instead of an isolated physical control worker (reference mode)")
    sc.add_argument("--perception", choices=["off", "color", "color-position", "dino"], default="off",
                    help="serve perceived object poses with cross-host freshness metadata instead of sim ground truth (D036)")
    sc.add_argument("--ledger", default="outputs/runtime/operations.sqlite3")
    _add_rpc_tls(sc, server=True)

    operation = sub.add_parser("operation", help="query or request cancellation of an existing remote operation")
    operation.add_argument("--remote", required=True)
    operation.add_argument("--id", required=True)
    maintenance = operation.add_mutually_exclusive_group()
    maintenance.add_argument("--cancel", action="store_true")
    maintenance.add_argument("--reconcile-stop", action="store_true")
    maintenance.add_argument("--reconcile-effect", action="store_true")
    operation.add_argument("--attempt", default="")
    operation.add_argument("--confirm", action="store_true")
    _add_rpc_tls(operation, server=False)

    retry = sub.add_parser("retry-step", help="review and confirm one operator-scoped retry over mTLS")
    retry.add_argument("--remote", required=True)
    retry.add_argument("--task", required=True)
    retry.add_argument("--operation", required=True)
    retry.add_argument("--attempt", required=True)
    _add_rpc_tls(retry, server=False)

    upgrade = sub.add_parser("ledger-upgrade", help="preview or explicitly apply the task journal schema upgrade")
    upgrade.add_argument("--to", type=int, choices=(2, 3), default=2, help="target schema (adjacent upgrade only)")
    upgrade.add_argument("--ledger", required=True)
    upgrade.add_argument("--apply", action="store_true")
    upgrade.add_argument("--backup-dir", default=None)

    rel = sub.add_parser("release-check", help="preflight release/rollback compatibility or backup/restore v2 ledger (D037)")
    rel.add_argument("--bundle", default="", help="target ReleaseBundle JSON file")
    rel.add_argument("--target", default="", help="TargetEnvironment JSON file")
    rel.add_argument("--current-bundle", default="", help="optional currently active ReleaseBundle JSON file")
    rel.add_argument("--bundle-root", default="", help="release directory, required for declared config or model files")
    rel.add_argument("--action", choices=["activate", "rollback"], default="activate")
    rel.add_argument("--ledger", default="", help="SQLite operation ledger required for activation or rollback preflight")
    rel.add_argument("--backup-dir", default="", help="create an authenticated online ledger backup into this directory")
    rel.add_argument("--source-release", default="", help="source release label recorded in backup manifest")
    rel.add_argument("--restore-from", default="", help="atomically restore --ledger from this authenticated backup file")
    rel.add_argument("--expected-sha256", default="", help="required backup file SHA-256 for --restore-from")
    rel.add_argument("--expected-all-tables-sha256", default="", help="optional expected full-table SHA-256 for --restore-from")

    task_query = sub.add_parser("task", help="query task history or assess recovery without executing actions")
    task_query.add_argument("--remote", required=True)
    task_query.add_argument("--id", default="")
    task_query.add_argument("--reconcile", action="store_true")
    task_query.add_argument("--limit", type=int, default=20)
    _add_rpc_tls(task_query, server=False)

    sg = sub.add_parser("serve-guardian", help="safety-guardian process (gRPC SafetyService)")
    sg.add_argument("--port", type=int, default=8392)
    sg.add_argument("--control", default="127.0.0.1:8391", metavar="ADDR")
    _add_rpc_tls(sg, server=True)
    sg.add_argument("--control-tls-ca", default="", help="optional CA PEM for guardian -> control mTLS (defaults to --tls-ca)")
    sg.add_argument("--control-tls-cert", default="", help="optional client cert PEM for guardian -> control mTLS")
    sg.add_argument("--control-tls-key", default="", help="optional client key PEM for guardian -> control mTLS")
    sg.add_argument("--control-tls-server-name", default="", help="optional TLS server-name override for control")

    args = parser.parse_args(argv)
    if args.cmd == "operation" and args.reconcile_stop and (not args.attempt or not args.confirm):
        parser.error("--reconcile-stop requires --attempt and --confirm")
    if args.cmd == "operation" and args.reconcile_effect and not args.attempt:
        parser.error("--reconcile-effect requires --attempt")
    if args.cmd in (None, "chat"):
        return asyncio.run(_chat(getattr(args, "provider", "auto"), bool(getattr(args, "yes", False))))
    if args.cmd == "sim":
        return asyncio.run(_sim(args))
    if args.cmd == "collect":
        return asyncio.run(_collect(args))
    if args.cmd == "convert":
        return _convert(args)
    if args.cmd == "replay":
        import json

        from embodied.data_engine.recorder import replay_episode

        result = replay_episode(args.episode, frame=args.frame)
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return 0 if result.get("ok") else 2
    if args.cmd == "failures":
        import json
        from pathlib import Path

        from embodied.data_engine.failures import failure_index

        defaults = (os.getenv("EVAL_OUT_DIR") or "outputs/eval", os.getenv("EPISODES_DIR") or "outputs/episodes",
                    "outputs/collect")
        roots = [Path(p) for p in args.root] if args.root else [Path(p) for p in defaults if Path(p).exists()]
        report = failure_index(roots, args.category)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 1 if report["issues"] else 0
    if args.cmd == "teleop":
        return _teleop(args)
    if args.cmd == "console":
        return _console(args)
    if args.cmd == "serve-control":
        return asyncio.run(_serve_control(args))
    if args.cmd == "serve-guardian":
        return asyncio.run(_serve_guardian(args))
    if args.cmd == "operation":
        return asyncio.run(_operation(args))
    if args.cmd == "retry-step":
        return asyncio.run(_retry_step(args))
    if args.cmd == "ledger-upgrade":
        import json

        from embodied.runtime.task_schema import upgrade_ledger
        print(json.dumps(upgrade_ledger(args.ledger, apply=args.apply, backup_dir=args.backup_dir, target_version=args.to),
                         ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "release-check":
        return _release_check(args, parser)
    if args.cmd == "task":
        return asyncio.run(_task_query(args))
    parser.error(f"unknown command {args.cmd!r}")
    return 2


def _release_check(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """Execute maintenance-mode release preflight, ledger backup, or authenticated restore (D037).

    执行维护态发行/回滚兼容预检、v2 账本在线备份或经认证原子恢复（D037）。
    """
    import json
    from pathlib import Path

    from embodied.contracts.release import ReleaseBundle, TargetEnvironment
    from embodied.runtime.release import backup_ledger, preflight_release, restore_ledger_backup

    if args.backup_dir:
        if not args.ledger or not args.source_release:
            parser.error("--backup-dir requires --ledger and --source-release")
        backup_path, manifest = backup_ledger(args.ledger, args.backup_dir, source_release=str(args.source_release))
        print(json.dumps({"backup_path": str(backup_path), "manifest": manifest.model_dump(mode="json")},
                         ensure_ascii=False, indent=2))
        return 0
    if args.restore_from:
        if not args.ledger or not args.expected_sha256:
            parser.error("--restore-from requires --ledger and --expected-sha256")
        report = restore_ledger_backup(
            args.ledger,
            args.restore_from,
            expected_sha256=str(args.expected_sha256),
            expected_all_tables_sha256=str(args.expected_all_tables_sha256) or None,
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    if not args.bundle or not args.target:
        parser.error("release-check preflight requires --bundle and --target")
    bundle = ReleaseBundle.model_validate_json(Path(args.bundle).read_text(encoding="utf-8"))
    target = TargetEnvironment.model_validate_json(Path(args.target).read_text(encoding="utf-8"))
    current = (
        ReleaseBundle.model_validate_json(Path(args.current_bundle).read_text(encoding="utf-8"))
        if args.current_bundle
        else None
    )
    result = preflight_release(
        bundle,
        target,
        ledger_path=args.ledger or None,
        action=str(args.action),
        current_bundle=current,
        bundle_root=args.bundle_root or None,
    )
    print(result.model_dump_json(indent=2))
    return 0 if result.allowed else 2


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--provider",
        default="auto",
        choices=["auto", "offline", "llm"],
        help="auto: use the configured LLM when LLM_API_KEY is set, otherwise the offline scripted provider",
    )
    p.add_argument("--yes", action="store_true", help="auto-confirm dangerous skills (demos only)")


def _add_rpc_tls(p: argparse.ArgumentParser, *, server: bool) -> None:
    """Attach explicit mTLS certificate and policy flags to RPC commands.

    为 RPC 命令挂载显式 mTLS 证书与策略参数。
    """
    if server:
        p.add_argument("--host", default="127.0.0.1", help="bind host (non-loopback requires mTLS and --rpc-auth-policy)")
        p.add_argument("--rpc-auth-policy", default="", help="pinned CA and peer role policy JSON (D033)")
    else:
        p.add_argument("--tls-server-name", default="", help="optional TLS server-name override")
    p.add_argument("--tls-ca", default="", help="trusted root CA certificate PEM path for mTLS")
    p.add_argument("--tls-cert", default="", help="leaf certificate PEM path for mTLS")
    p.add_argument("--tls-key", default="", help="private key PEM path for mTLS")


def _parse_tls(ca: str, cert: str, key: str):
    if not (ca or cert or key):
        return None
    if not (ca and cert and key):
        raise ValueError("incomplete_mtls_paths: --tls-ca, --tls-cert and --tls-key must all be provided")
    from embodied.contracts.rpc_auth import RpcTlsPaths

    return RpcTlsPaths(ca_cert=ca, cert=cert, key=key)


def _build_provider(kind: str, plan_rules: Any = None) -> tuple[Any, str]:
    if kind == "offline" or (kind == "auto" and not os.getenv("LLM_API_KEY")):
        from embodied.cognition.offline import ScriptedPlanProvider

        return ScriptedPlanProvider(plan_rules), "offline-scripted"
    from embodied.providers import build_provider
    from embodied.providers.guarded import GuardedProvider

    p = GuardedProvider(build_provider())
    return p, f"guarded({type(p.inner).__name__})"


async def _repl(engine: Any, registry: Any, banner: str, *, recorder=None) -> int:
    print(banner)
    print("输入自然语言指令；/skills 列出技能；/exit 退出。")
    while True:
        try:
            line = (await asyncio.to_thread(input, "you> ")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not line:
            continue
        if line in ("/exit", "/quit"):
            break
        if line == "/skills":
            for m in registry.catalog():
                flag = " [confirm]" if m.require_confirm else ""
                print(f"  {m.name}{flag} — {m.description}")
            continue
        if recorder is None:
            turn = await engine.turn(line)
        else:
            turn, receipt = await recorder.turn(engine, line)
            print(f"[episode] {receipt}")
        for r in turn.results:
            plan_step = next((s for s in (turn.plan.steps if turn.plan else []) if s.id == r.step_id), None)
            skill = plan_step.skill if plan_step else r.step_id
            print(f"  [step] {r.step_id} {skill} → {r.status.value}{': ' + (r.detail or r.error) if (r.detail or r.error) else ''}")
        print(f"agent> {turn.text}")
    return 0


def _make_confirm(auto_yes: bool):
    async def confirm(skill: str, params: dict[str, Any]) -> bool:
        if auto_yes:
            print(f"[confirm] {skill} auto-approved (--yes)")
            return True
        ans = await asyncio.to_thread(input, f"[confirm] 执行危险技能 {skill}? (y/N) ")
        return ans.strip().lower() in ("y", "yes")

    return confirm


async def _chat(kind: str, auto_yes: bool) -> int:
    from embodied.cognition.engine import PlannerEngine
    from embodied.cognition.offline import CHAT_PLAN_RULES
    from embodied.skills.builtin.mock import register_builtin
    from embodied.skills.registry import SkillRegistry

    registry = SkillRegistry()
    register_builtin(registry)
    provider, pname = _build_provider(kind, plan_rules=CHAT_PLAN_RULES)
    engine = PlannerEngine(provider, registry, confirm=_make_confirm(auto_yes))
    return await _repl(engine, registry, f"embodied agent-core · provider={pname} · skills={len(registry.catalog())}")


def _make_sim_engine(sim: Any, registry: Any, provider: Any, confirm: Any) -> Any:
    from embodied.cognition.engine import PlannerEngine
    from embodied.cognition.world_state import WorldSnapshot

    async def world_fn() -> Any:
        from embodied.runtime.observation import ObservationUnavailable
        try:
            return WorldSnapshot.from_observation(await registry.observe(sim.read))
        except ObservationUnavailable:
            return None

    async def context_fn() -> str:
        snap = await world_fn()
        if snap is None:
            return "World observation unavailable; do not assume physical effects."
        objs = ", ".join(f"{k}@({v.pos[0]:.2f},{v.pos[1]:.2f},{v.pos[2]:.2f})" for k, v in snap.objects.items())
        regions = ", ".join(snap.regions)
        return f"objects: {objs or 'none'}\nregions: {regions or 'none'}\ngripper_opening: {snap.gripper_opening:.2f}"

    return PlannerEngine(provider, registry, confirm=confirm, world_fn=world_fn, context_fn=context_fn)


def _build_sim(seed: int, *, in_process: bool = False) -> Any:
    """Build the tabletop embodiment: isolated physical control process by default (D034).

    构建桌面仿真本体：默认启用隔离物理控制子进程（D034），显式指定时回退进程内参考模式。
    """
    if in_process:
        from embodied.control.drivers.mujoco_sim import TabletopSim

        return TabletopSim(seed=seed)
    from embodied.control.isolated_sim import IsolatedTabletopSim

    return IsolatedTabletopSim(seed=seed)


async def _serve_control(args: argparse.Namespace) -> int:
    import logging

    from embodied.control.service import ControlState, serve, watchdog_loop
    from embodied.runtime.operations import OperationLedger
    from embodied.runtime.rpc_auth import load_rpc_policy
    from embodied.skills.registry import SkillRegistry

    logging.basicConfig(level=logging.INFO)
    tls = _parse_tls(str(args.tls_ca), str(args.tls_cert), str(args.tls_key))
    policy = load_rpc_policy(args.rpc_auth_policy) if args.rpc_auth_policy else None
    registry = SkillRegistry(ledger=OperationLedger(args.ledger),
                             robot_id="mock" if args.mock else "sim.mujoco.so_arm100")
    sim = None
    if args.mock:
        from embodied.skills.builtin.mock import register_builtin

        register_builtin(registry)
    else:
        from embodied.skills.scripted.manip import register_sim_skills

        sim = _wrap_perception(_build_sim(int(args.seed), in_process=bool(args.in_process_sim)), str(args.perception))
        register_sim_skills(registry, sim)
    state = ControlState(registry, sim, require_supervisor=bool(args.require_supervisor),
                         world_reader=sim.read_reference_state if sim is not None else None)
    server, bound = await serve(state, port=int(args.port), host=str(args.host), tls=tls, policy=policy)
    print(f"realtime-control on {args.host}:{bound} (skills={len(registry.catalog())}, "
          f"require_supervisor={state.require_supervisor}, mtls={tls is not None}, "
          f"perception={args.perception if not args.mock else 'mock'}, "
          f"control_isolation={'mock' if args.mock else ('in_process' if args.in_process_sim else 'process')})")
    wd = asyncio.create_task(watchdog_loop(state))
    try:
        await server.wait_for_termination()
    finally:
        wd.cancel()
        registry.cancel_all()
        await server.stop(None)
        await registry.drain_compute()
        registry.close()
        if sim is not None:
            sim.close()
    return 0


async def _operation(args: argparse.Namespace) -> int:
    import json

    from google.protobuf.json_format import MessageToDict

    from embodied.runtime.rpc_auth import build_client_channel
    from embodied.skills.remote import RemoteSkillRegistry

    tls = _parse_tls(str(args.tls_ca), str(args.tls_cert), str(args.tls_key))
    async with build_client_channel(str(args.remote), tls, server_name=str(args.tls_server_name)) as channel:
        registry = RemoteSkillRegistry(channel)
        if args.reconcile_stop:
            result = await registry.reconcile_stop(args.id, args.attempt, confirmed=args.confirm)
        elif args.reconcile_effect:
            result = await registry.reconcile_effect(args.id, args.attempt)
        else:
            action = registry.cancel_operation if args.cancel else registry.get_operation
            result = await action(args.id)
        print(json.dumps(MessageToDict(result, preserving_proto_field_name=True), ensure_ascii=False, indent=2))
        return 0 if result.found and not result.reconciliation_error else 1


async def _retry_step(args: argparse.Namespace) -> int:
    import json

    from embodied.runtime.rpc_auth import build_client_channel
    from embodied.runtime.rpcgen import import_control

    tls = _parse_tls(args.tls_ca, args.tls_cert, args.tls_key)
    pb, rpc = import_control()
    async with build_client_channel(args.remote, tls, server_name=args.tls_server_name) as channel:
        stub = rpc.ControlServiceStub(channel)
        task = await stub.ReconcileTask(pb.TaskRequest(task_id=args.task), timeout=10)
        if task.error or not task.found:
            print(task.error or "task_not_found")
            return 1
        review = json.loads(task.report_json)["recovery_review"]
        prepared = await stub.PrepareStepRetry(pb.StepRetryRequest(task_id=args.task, operation_id=args.operation,
            attempt_id=args.attempt, state_digest=review["state_digest"]), timeout=10)
        if prepared.error:
            print(prepared.error)
            return 1
        offer = json.loads(prepared.report_json)
        print(json.dumps({k: offer[k] for k in ("operation_id", "attempt_id", "skill", "params")}, ensure_ascii=False))
        try:
            answer = await asyncio.to_thread(input, "仅重新执行上面这一个步骤？输入 yes 确认，回车拒绝。 ")
        except EOFError:
            answer = ""
        reply = await stub.ConfirmStepRetry(pb.StepRetryConfirmation(
            challenge_id=offer["challenge_id"], confirmed=answer.strip().lower() == "yes"))
        print(reply.error or reply.report_json)
        return 1 if reply.error else 0


async def _task_query(args: argparse.Namespace) -> int:
    import json

    from embodied.runtime.rpc_auth import build_client_channel
    from embodied.skills.remote import RemoteSkillRegistry

    tls = _parse_tls(str(args.tls_ca), str(args.tls_cert), str(args.tls_key))
    async with build_client_channel(str(args.remote), tls, server_name=str(args.tls_server_name)) as channel:
        registry = RemoteSkillRegistry(channel)
        if not args.id:
            result = await registry.list_tasks(args.limit)
        elif args.reconcile:
            result = await registry.reconcile_task(args.id)
        else:
            result = await registry.get_task(args.id)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if isinstance(result, list) or result.get("found") else 1


async def _serve_guardian(args: argparse.Namespace) -> int:
    import logging

    from embodied.runtime.rpc_auth import load_client_credentials, load_rpc_policy
    from embodied.safety.guard import GuardLimits
    from embodied.safety.guardian import GuardianState, agent_watchdog_loop, serve, supervisor_link_loop

    logging.basicConfig(level=logging.INFO)
    tls = _parse_tls(str(args.tls_ca), str(args.tls_cert), str(args.tls_key))
    policy = load_rpc_policy(args.rpc_auth_policy) if args.rpc_auth_policy else None
    control_tls = _parse_tls(
        str(args.control_tls_ca or args.tls_ca),
        str(args.control_tls_cert or args.tls_cert),
        str(args.control_tls_key or args.tls_key),
    )
    control_creds = load_client_credentials(control_tls) if control_tls is not None else None
    control_opts = [("grpc.ssl_target_name_override", str(args.control_tls_server_name))] if args.control_tls_server_name else None
    state = GuardianState(
        str(args.control), GuardLimits(joint_lower=(), joint_upper=()),
        control_credentials=control_creds, control_options=control_opts,
    )
    server, bound = await serve(state, port=int(args.port), host=str(args.host), tls=tls, policy=policy)
    print(f"safety-guardian on {args.host}:{bound}, supervising control at {args.control} (mtls={tls is not None})")
    tasks = [asyncio.create_task(agent_watchdog_loop(state)), asyncio.create_task(supervisor_link_loop(state))]
    try:
        await server.wait_for_termination()
    finally:
        for t in tasks:
            t.cancel()
    return 0


async def _sim_remote(args: argparse.Namespace) -> int:
    """Use bounded remote snapshots for planning and verification.

    使用有时效界限的远端快照进行规划与验证。
    """
    from embodied.cognition.engine import PlannerEngine
    from embodied.cognition.offline import SIM_PLAN_RULES
    from embodied.runtime.liveness import agent_heartbeat_loop
    from embodied.runtime.rpc_auth import build_client_channel, load_client_credentials
    from embodied.skills.remote import RemoteSkillRegistry

    provider, pname = _build_provider(args.provider, plan_rules=SIM_PLAN_RULES)
    tls = _parse_tls(str(args.tls_ca), str(args.tls_cert), str(args.tls_key))
    channel = build_client_channel(str(args.remote), tls, server_name=str(args.tls_server_name))
    registry = await RemoteSkillRegistry(channel).connect()
    engine = PlannerEngine(provider, registry, confirm=_make_confirm(bool(args.yes)),
                           world_fn=registry.world_snapshot, context_fn=registry.world_context)
    beat = None
    if args.guardian:
        g_creds = load_client_credentials(tls) if tls is not None else None
        g_name = str(args.guardian_tls_server_name or args.tls_server_name)
        g_opts = [("grpc.ssl_target_name_override", g_name)] if g_name else None
        beat = asyncio.create_task(agent_heartbeat_loop(str(args.guardian), credentials=g_creds, options=g_opts))
        print(f"heartbeats -> guardian {args.guardian}")
    try:
        return await _repl(
            engine, registry,
            f"embodied agent-core(remote) · provider={pname} · control={args.remote} · skills={len(registry.catalog())}",
        )
    finally:
        if beat is not None:
            beat.cancel()
        await channel.close()


def _wrap_perception(sim: Any, kind: str) -> Any:
    """Wrap the sim so the AGENT sees perceived objects; judges keep read_truth() (D015).

    包装仿真使 Agent 仅看到感知物体，裁判继续读取独立真值。
    """
    if kind in ("", "off"):
        return sim
    from dataclasses import replace

    from embodied.cognition.perception import (
        DINO_TABLETOP_OBJECTS,
        TABLETOP_OBJECTS,
        PerceivedSim,
        PerceptionPipeline,
    )
    from embodied.providers.perception import build_perception_provider

    provider = build_perception_provider("color" if kind == "color-position" else kind, isolated=True)
    objects = DINO_TABLETOP_OBJECTS if kind == "dino" else TABLETOP_OBJECTS
    if kind == "color-position":
        objects = {name: replace(spec, shape=None) for name, spec in objects.items()}
    # 重型检测器降低检测频率，缓存按仿真时间索引。
    # Heavier detectors perceive less often; the cache is keyed on sim time.
    interval = 1.0 if kind == "dino" else 0.25
    return PerceivedSim(sim, PerceptionPipeline(provider, objects), min_interval_s=interval)


def _register_skills(registry: Any, sim: Any, *, pick_policy: str = "", place_policy: str = "") -> None:
    """Scripted skills, with learned implementations claiming their manifests when given
    (architecture §4.3: same manifest, implementation swapped).

    默认注册脚本技能；提供学习实现时以相同 manifest 替换实现。
    """
    from embodied.skills.scripted.manip import register_sim_skills

    pick = place = None
    skip: list[str] = []
    if pick_policy or place_policy:
        from embodied.providers.policy import build_policy_provider
        from embodied.skills.policies import register_policy_sim_skills

        if pick_policy:
            pick = build_policy_provider(pick_policy, isolated=True)
            skip.append("skill.manip.pick")
        if place_policy:
            place = build_policy_provider(place_policy, isolated=True)
            skip.append("skill.manip.place")
    register_sim_skills(registry, sim, skip=tuple(skip))
    if pick or place:
        register_policy_sim_skills(registry, sim, pick=pick, place=place)


async def _sim(args: argparse.Namespace) -> int:
    from embodied.cognition.offline import SIM_PLAN_RULES
    from embodied.runtime.operations import OperationLedger
    from embodied.skills.registry import SkillRegistry

    if getattr(args, "check_release", False) and (not args.task or args.remote):
        raise SystemExit("--check-release requires a local tabletop --task")
    if args.remote:
        if args.record:
            raise SystemExit("--record requires a local sim with driver feedback")
        return await _sim_remote(args)
    if args.task and not args.snapshot:
        return await _sim_eval_task(args)

    sim = _wrap_perception(_build_sim(int(args.seed), in_process=bool(args.in_process_sim)), str(args.perception))
    ledger = OperationLedger() if args.task or args.eval > 0 else OperationLedger(args.ledger)
    registry = SkillRegistry(ledger=ledger, robot_id=sim.spec().embodiment_id)
    _register_skills(registry, sim, pick_policy=str(args.pick_policy), place_policy=str(args.place_policy))

    code: int
    recorder = None
    try:
        if args.task:
            code = await _sim_eval_task(args)
        elif args.eval > 0:
            code = await _sim_eval(sim, registry, n=int(args.eval), record=bool(args.record))
        else:
            provider, pname = _build_provider(args.provider, plan_rules=SIM_PLAN_RULES)
            engine = _make_sim_engine(sim, registry, provider, _make_confirm(bool(args.yes)))
            if args.record:
                from embodied.data_engine.interactive import InteractiveRecorder

                recorder = InteractiveRecorder(sim, source="interactive_sim", seed=int(args.seed))
            code = await _repl(
                engine, registry,
                f"embodied sim · provider={pname} · {sim.spec().embodiment_id} · skills={len(registry.catalog())}",
                recorder=recorder,
            )
        if args.snapshot:
            from PIL import Image

            Image.fromarray(sim.render("side")).save(args.snapshot)
            print(f"snapshot -> {args.snapshot}")
    finally:
        if recorder is not None:
            await recorder.close()
        await registry.drain_compute()
        registry.close()
        close = getattr(sim, "close", None)
        if callable(close):
            close()
    return code


async def _collect(args: argparse.Namespace) -> int:
    """Scripted-expert rollouts (no planner) with recording on: the M2 data source.

    脚本专家直接采集并录制，不经过规划器，是 M2 数据来源。
    """
    from embodied.cognition.world_state import object_in_region
    from embodied.control.drivers.mujoco_sim import TabletopSim
    from embodied.data_engine.collect import collect_episodes
    from embodied.skills.registry import SkillRegistry
    from embodied.skills.scripted.manip import register_sim_skills

    spawn: dict[str, Any] = {}
    if args.radial:
        spawn["spawn_radial"] = (float(args.radial[0]), float(args.radial[1]))
    if args.angle:
        spawn["spawn_angle_deg"] = (float(args.angle[0]), float(args.angle[1]))
    sim = TabletopSim(seed=int(args.seed), **spawn)
    registry = SkillRegistry()
    register_sim_skills(registry, sim)
    obj, region = str(args.object), str(args.region)
    report = await collect_episodes(
        sim,
        registry,
        episodes=int(args.episodes),
        command=str(args.command) or EVAL_COMMAND,
        skill_sequence=(("skill.manip.pick", {"object": obj}), ("skill.manip.place", {"region": region})),
        judge=lambda snap: object_in_region(snap, obj, region, margin=0.005),
        root=(str(args.out) or None),
        seed=int(args.seed),
    )
    print(f"\ncollected {len(report.episodes)} episodes, {report.successes} success ({report.rate:.0%})")
    print("failures are kept and labeled (success=false in meta.json); the converter filters by default")
    return 0


TELEOP_KEYS = """teleop keys (letters only — no arrow keys, no numpad):
  w/s forward/back (+x/-x) · a/d left/right (-y/+y) · r/f up/down (+z/-z)
  space  toggle gripper open/close      0  home pose
  enter  finish episode as SUCCESS and start the next
  x      finish episode as FAIL and start the next
  esc    quit (a half-done episode is kept, labeled failed)"""


def _teleop(args: argparse.Namespace) -> int:
    """Keyboard teleop: WASD-style jogging, human-judged episode marking.

    键盘遥操作使用方向按键，任务结果由操作者标记。
    """
    from embodied.control.drivers.mujoco_sim import TabletopSim
    from embodied.control.teleop import TeleopSession
    from embodied.runtime.operations import OperationLedger
    from embodied.skills.registry import SkillRegistry

    try:
        import msvcrt

        def read_key() -> str:
            return msvcrt.getwch()
    # POSIX 平台回退路径。
    except ImportError:  # POSIX fallback
        import termios
        import tty

        def read_key() -> str:
            fd = sys.stdin.fileno()
            old = termios.tcgetattr(fd)
            try:
                tty.setraw(fd)
                return sys.stdin.read(1)
            finally:
                termios.tcsetattr(fd, termios.TCSADRAIN, old)

    sim = TabletopSim(seed=int(args.seed))
    registry = SkillRegistry(ledger=OperationLedger(args.ledger), robot_id=sim.spec().embodiment_id)
    session = TeleopSession(
        sim,
        task=str(args.command) or EVAL_COMMAND,
        root=(str(args.out) or None),
        record=not bool(args.no_record),
        registry=registry,
    )
    step = float(args.step)
    jogs = {"w": (step, 0, 0), "s": (-step, 0, 0), "a": (0, -step, 0), "d": (0, step, 0),
            "r": (0, 0, step), "f": (0, 0, -step)}
    print(f"embodied teleop · {sim.spec().embodiment_id} · step={step * 1000:.0f}mm · "
          f"record={'on' if session.recorder else 'off'}")
    print(TELEOP_KEYS)
    try:
        session.start_episode(randomize=True)
        print(session.status(), end="\r", flush=True)
        while True:
            ch = read_key()
            note = ""
            # Esc 退出键。
            if ch == "\x1b":  # ESC
                break
            if ch in jogs:
                result = session.jog(*jogs[ch])
                note = "" if result.ok else f" !{result.reason}"
            elif ch == " ":
                session.toggle_gripper()
            elif ch == "0":
                session.home()
            elif ch in ("\r", "\n"):
                path = session.finish_episode(True)
                print(f"\n[teleop] episode saved SUCCESS -> {path}")
                session.start_episode(randomize=True)
            elif ch in ("x", "X"):
                path = session.finish_episode(False)
                print(f"\n[teleop] episode saved FAIL -> {path}")
                session.start_episode(randomize=True)
            print(f"{session.status()}{note}   ", end="\r", flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        session.close()
        registry.close()
    print(f"\n[teleop] session over: {session.episodes} episode(s)")
    return 0


def _convert(args: argparse.Namespace) -> int:
    from embodied.data_engine.lerobot_convert import convert_episodes

    root = str(args.root) or os.environ.get("EPISODES_DIR") or "outputs/episodes"
    convert_episodes(
        root,
        str(args.out),
        fps=int(args.fps),
        segment=str(args.segment),  # type: ignore[arg-type]
        skills=tuple(args.skills) or None,
        include_failures=bool(args.include_failures),
        repo_id=str(args.repo_id) or None,
    )
    return 0


def _console(args: argparse.Namespace) -> int:
    from pathlib import Path

    from embodied.cognition.offline import SIM_PLAN_RULES
    from embodied.contracts.operator import OperatorPolicy
    from embodied.hri.server import AppContext, run_console
    from embodied.providers.audio import (
        MockASRProvider,
        MockStreamingTTSProvider,
        build_asr_provider,
        build_tts_stream_provider,
    )
    from embodied.runtime.operations import OperationLedger
    from embodied.skills.registry import SkillRegistry
    from embodied.skills.scripted.manip import register_sim_skills

    policy = OperatorPolicy.model_validate_json(Path(args.operator_policy).read_text(encoding="utf-8")) if args.operator_policy else None
    sim = _build_sim(int(args.seed), in_process=bool(args.in_process_sim))
    registry = SkillRegistry(ledger=OperationLedger(args.ledger), robot_id=sim.spec().embodiment_id)
    register_sim_skills(registry, sim)

    def make_engine(confirm):
        provider, _ = _build_provider(args.provider, plan_rules=SIM_PLAN_RULES)
        return _make_sim_engine(sim, registry, provider, confirm)

    asr = build_asr_provider()
    # 流式语音未配置时工厂返回空；控制台使用静音模拟器补齐交互链路。
    # Factory returns None when streaming TTS is unconfigured (origin semantics: off);
    # the console always speaks, so fall back to the silent mock.
    tts = build_tts_stream_provider() or MockStreamingTTSProvider()
    recorder = None
    if args.record:
        from embodied.data_engine.interactive import InteractiveRecorder

        recorder = InteractiveRecorder(sim, source="console", seed=int(args.seed))
    ctx = AppContext(sim, registry, make_engine, asr, tts, operator_policy=policy, recorder=recorder,
                     runtime_info={"environment": "simulation", "planner": args.provider,
                                   "audio": "mock" if isinstance(asr, MockASRProvider) else "configured",
                                   "control_isolation": "in_process" if args.in_process_sim else "process"})
    try:
        run_console(ctx, host=str(args.host), port=int(args.port))
    finally:
        registry.close()
        sim.close()
    return 0


async def _sim_eval_task(args: argparse.Namespace) -> int:
    """Versioned eval: fresh sim per seed, fresh engine per episode, result JSON persisted.
    --pick-policy/--place-policy swap in learned implementations — same task, same judge,
    so scripted vs learned numbers are directly comparable (golden-gate discipline).

    版本化评测每个种子新建仿真、每局新建引擎并保存 JSON；学习与脚本共用任务及裁判，保证结果可比较。
    """
    from embodied.cognition.offline import SIM_PLAN_RULES, ScriptedPlanProvider
    from embodied.data_engine.evaluation import EvalTask, run_task
    from embodied.skills.registry import SkillRegistry

    task = EvalTask.load(str(args.task))
    check_release = getattr(args, "check_release", False)
    if check_release and (task.embodiment != "sim.mujoco.so_arm100" or task.judge.get("object") != "obj_cube"
                          or task.judge.get("region") != "bin_region"):
        raise ValueError("--check-release requires the reference cube and bin on the tabletop simulator")

    def make_sim(seed: int):
        body = _build_sim(seed, in_process=bool(args.in_process_sim))
        sim = _wrap_perception(body, str(args.perception))
        registry = SkillRegistry()
        _register_skills(registry, sim, pick_policy=str(args.pick_policy), place_policy=str(args.place_policy))
        # 创建时配对保存，供引擎工厂取回。
        sim._eval_registry = registry  # paired at creation; engine factory reads it back
        if check_release:
            from embodied.data_engine.release_check import TabletopReleaseCheck
            sim._eval_release_contacts = TabletopReleaseCheck(body).sample
        return sim

    def make_engine(sim):
        return _make_sim_engine(sim, sim._eval_registry, ScriptedPlanProvider(SIM_PLAN_RULES), confirm=None)

    report = await run_task(task, make_sim=make_sim, make_engine=make_engine, record=bool(args.record),
                            check_release=check_release)
    print(f"\n[{report.task_id}] result: {report.wins}/{len(report.episodes)} "
          f"({report.rate:.0%}) -> {'PASS' if report.passed else 'FAIL'}")
    print(f"result file: {report.out_path}")
    if report.release_check is not None:
        check = report.release_check
        print(f"released on bin floor: {check['released']}/{check['planned_total']}")
        return 0 if check["passed"] else 1
    return 0 if report.passed else 1


EVAL_COMMAND = "把红色方块放进盒子"


async def _sim_eval(sim: Any, registry: Any, *, n: int, record: bool) -> int:
    """Headless DoD harness: N randomized episodes driven end-to-end through the
    PlannerEngine (text command → plan → DAG → skills → verified report). Success is
    judged INDEPENDENTLY against sim ground truth, never by the agent's self-report.

    无界面端到端评测覆盖指令、计划、DAG、技能和报告；成功由仿真真值独立判断，不信任 Agent 自报。
    """
    from embodied.cognition.offline import SIM_PLAN_RULES, ScriptedPlanProvider
    from embodied.cognition.world_state import WorldSnapshot, object_in_region

    recorder = None
    if record:
        from embodied.data_engine import EpisodeRecorder

        recorder = EpisodeRecorder()

    def truth_obs():
        return sim.read_truth() if hasattr(sim, "read_truth") else sim.read()

    wins = 0
    for i in range(n):
        sim.reset(randomize=True)
        cube = tuple(round(v, 3) for v in truth_obs().objects["obj_cube"].pos)
        # 每局独立引擎，防止评测局间历史泄漏。
        # Fresh engine per episode: no cross-episode history leakage in eval
        engine = _make_sim_engine(sim, registry, ScriptedPlanProvider(SIM_PLAN_RULES), confirm=None)
        writer = None
        if recorder is not None:
            writer = recorder.start(
                task=EVAL_COMMAND, embodiment_id=sim.spec().embodiment_id, seed=i,
            )
            sim.set_hooks(
                on_step=writer.on_step,
                on_guard_event=lambda e, w=writer: w.on_event("safety", {"kind": e.kind, "reason": e.reason}),
            )
        try:
            turn = await engine.turn(EVAL_COMMAND)
            snap = WorldSnapshot.from_observation(truth_obs())
            success = object_in_region(snap, "obj_cube", "bin_region", margin=0.005)
            if writer:
                for r in turn.results:
                    writer.on_event(
                        "skill_end",
                        {"step": r.step_id, "status": r.status.value, "detail": r.detail or r.error},
                    )
                writer.on_event("note", {"report": turn.text[:400]})
                writer.finish(bool(success), detail=turn.text[:200])
        except Exception as e:
            if writer:
                writer.abort(repr(e))
            raise
        finally:
            if recorder is not None:
                sim.set_hooks(None, None)
        wins += int(success)
        steps = " ".join(f"{r.step_id}={r.status.value}" for r in turn.results) or "no-steps"
        print(f"episode {i + 1:>2}/{n}: cube={cube} {steps} -> {'SUCCESS' if success else 'FAIL'}")
    rate = wins / n if n else 0.0
    print(f"\nresult: {wins}/{n} success ({rate:.0%})")
    return 0 if rate >= 0.8 else 1


if __name__ == "__main__":
    raise SystemExit(main())
