# Embodied Agent

[![ci](https://github.com/SuperdeMan/embodied-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/SuperdeMan/embodied-agent/actions/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.11%2B-blue)
![license](https://img.shields.io/badge/license-Apache--2.0-green)

[Quick Start](#快速开始) ·
[Architecture](docs/architecture.md) ·
[Roadmap](docs/roadmap.md) ·
[Evaluation](eval/) ·
[Design Decisions](docs/decisions.md)

**A safety-bounded, embodiment-agnostic runtime for intelligent robots.**

**跨本体的具身智能体运行时**——「大脑—小脑—本体」分层架构：LLM 负责认知规划（System 2），技能层负责闭环执行（System 1），硬件抽象层隔离本体；安全监督、数据引擎、可观测三条竖切贯穿。桌面操作机器人场景起步，仿真先行、真机跟进（SO-101）。

<p align="center">
  <img src="docs/images/sim-pick-place.png" width="560" alt="voice-commanded pick and place in MuJoCo">
  <br>
  <em>「把红色方块放进盒子」——语音/文本指令驱动的 see–think–act 闭环（MuJoCo · SO-ARM100）</em>
</p>

## 平台升级（2026-10-29）

项目在原仓向跨本体、跨算力的具身应用开发与运行平台演进。当前先推进 **P0 基线与契约 / P1 可信执行内核**；真机、ROS、NPU 与完整发布回滚仍为后续目标。优先级与验收见[平台执行计划](docs/platform-upgrade.md)，当前架构见[architecture.md](docs/architecture.md)。下方 M1/M2 数字保留原评测条件，不代表本次重构或真机结果。

**D018 持久调用链已接入**：交互 sim、console 和 serve-control 默认使用 `outputs/runtime/operations.sqlite3`（`--ledger` 可指定），同库只允许一个执行进程。相同 operation_id 重发不重复动作；超时、取消或重启遗留保持 `OUTCOME_UNKNOWN / STOP_UNCONFIRMED`，相关资源继续隔离。`Reset` 不会清除这类未知结果，目前尚不开放自动恢复。评测和采集参考路径使用内存账本。

运行控制服务后，可查询或请求取消已有操作（ID 来自步骤事件；取消受理不等于物理停止）：

```bash
uv run --group rpc embodied operation --remote 127.0.0.1:8391 --id OPERATION_ID
uv run --group rpc embodied operation --remote 127.0.0.1:8391 --id OPERATION_ID --cancel
```

**远端状态与云端入口**：D019/D036 提供带逐对象时效验证的远端仿真快照。私网 HTTPS 8449 常驻控制台使用 v3 账本、离线规划与模拟音频。2026-11-29 激活 `723cc80`。浏览器支持空闲后的单次文本抓放，预览缺帧时保留上次画面并标明收图时间。详见[云端部署记录](docs/cloud-deployment.md)。

**停止对账（D021）**：已实现受信仿真 profile 的确认式停止观测：等待实际工作线程退出，观测关节速度与夹持接触，证据落账后才释放资源。原操作仍保持 UNKNOWN，不自动重放，也不解除 Guard 闩锁。使用方式与验证范围见[停止与受信恢复](docs/stop-reconciliation.md)。

**统一动作准入（D022）**：脚本、策略和遥操作共享操作账本与资源仲裁；绑定驱动校验动作身份、布局、输入反馈和有效期。遥操作默认使用持久账本，未知隔离阻止动作及场景重置。范围与验证见[动作准入](docs/action-admission.md)。

**对象时效（D023）**：本地感知缓存保留最后真实检测时间，遮挡推算不续期。过期或跨场景/标定的对象退出可用表，效果为 UNKNOWN，策略输出与脚本目标准入检查原观察证据。范围与结果见[对象级感知时效](docs/object-freshness.md)。

**持久效果证据（D024）**：调用、效果和停止分别落账；旧回执不能借用后来场景的成功。接收端支持带身份和时效检查的效果查询与只读重查，详见[效果对账](docs/effect-reconciliation.md)。

**有界观察（D025）**：异步绑定、效果采样与状态读取限制等待时间；超时不替换仍运行的线程，迟到结果不落账。控制台帧请求也不排无限队列，详见[有界只读观察](docs/bounded-observation.md)。

**纯计算隔离（D026）**：检测、ONNX 推理和状态副本渲染/JPEG 编码移入受控子进程，执行许可与账本留在父进程；失败后回收，显式恢复不重放动作。范围见[进程隔离](docs/isolated-compute.md)。

**任务日志与受控恢复（D027/D041）**：只读报告展示每次尝试的回执、停止和效果证据。v3 中，具备 `retry_step` 作用域的操作者可在复核停止与当前效果后确认一次单步重试。普通重发只返回已有结果。迁移及使用入口见[单步恢复与账本 v3](docs/controlled-recovery-v3.md)。

**存储故障与取消（D028）**：批量取消先撤销全部许可，单项账本异常不再跳过后续调用或 Guard 闩锁；参考检查与未关闭门禁见 [P1 故障矩阵](docs/p1-fault-matrix.md)。

**恢复审查（D029）**：报告绑定任务/操作/尝试和控制上下文；异步检查期间发生变更或证据过期时失效，明确返回未授权执行。审查本身不授予任务执行权限，见[恢复审查边界](docs/recovery-review.md)。

**操作者维护（D030/D032）**：受控代理身份、精确账号白名单和一次性确认分别保护效果重查与停止对账。当前常驻策略显式开启这两个作用域。详见[操作者授权](docs/operator-authorization.md)与[停止授权](docs/stop-authorization.md)。

**本体反馈（D031）**：关节/夹爪读取不再附带视觉采样，必要的物体观测仍保留，TTL 不放宽。见[反馈分离](docs/body-feedback.md)。

**发行预检（D037/D038）**：`embodied release-check` 核对模型与本体兼容性、维护态账本和发行文件。v2 账本已经过双镜像降级读写与备份恢复演练。运行条件见[发行兼容](docs/release-compatibility.md)。

## 现在就能跑的（M1 · 仿真闭环）

- **语音/文本 → 规划 → 执行 → 验证 → 汇报**全链路：Web 控制台按住说话或文本下令，LLM 产出结构化计划（DAG of skills），确定性执行器逐步执行并**对账世界状态**（动作完成 ≠ 任务完成：夹取滑落会被如实报告），最终汇报由代码从真实执行结果生成——结构性杜绝「嘴上说做了」。
- **评测有数字**：随机化 pick&place 评测 harness，当前基线**三种子 30/30**；成功与否由仿真真值独立裁判，不信 agent 自报。
- **安全默认在场**：LLM 永不直接触达执行通道；工作区围栏越界即闩锁停机、指令速率限幅、命令来源白名单；危险技能须经用户确认（无确认通道时 fail-closed 拒绝）。
- **数据采集管线**：本地 `embodied sim --record` 和 `embodied console --record` 可按轮录制，版本化评测、collect 与 teleop 也支持录制。交互回复给出 episode ID 和丢样情况。`embodied replay outputs/episodes/<ID> --frame 0` 校验文件后读取时间线和指定采样。普通交互缺少独立裁判，成功标签保留为空。写入器的崩溃恢复范围见[增量日志基线](docs/p1-metrics-baseline.md)。
- **离线可跑**：不配任何 API key 也能完整体验（确定性离线规划器 + mock 语音），配上 key（Anthropic/DeepSeek/Qwen/MiniMax + DashScope 语音）即切换真实模型，**换模型是配置不是重构**。

## 学习闭环管线（M2）

已有本地示教数据和参考权重时，可用一条命令重建学习抓取、装入隔离仿真并与脚本完成原 30 局对照。将数据目录替换为实际路径，按输入来源选择 `truth` 或 `color`。[模型与数据](docs/learned-pick-residual.md)。

```sh
uv run --group sim --group learn --group policy python scripts/qualify_pick.py --dataset outputs/lerobot/reference-pick-200 --perception color
```

`uv run embodied failures` 汇总评测与录制里的失败案例，可用 `--category policy_horizon` 定位策略时域耗尽的局次，或用 `--root` 指定历史结果文件、采集目录。输出给出原始证据位置、可用的种子、局号与提交。仅保存评测结果的局次没有轨迹可回放。

「采数据→转数据集→训练→部署回系统」全程命令化，学习技能与脚本技能**共用同一 manifest 与同一真值裁判**——替换实现对 planner 完全透明：

```bash
uv run --group sim embodied collect --episodes 60        # 脚本专家采集（录制默认开，含技能边界）
uv run --group sim embodied teleop                       # 或：键盘遥操作人工示教（w/s/a/d/r/f + 空格）
uv run embodied convert --root outputs/collect/... --out outputs/lerobot/pick-v1 \
    --segment skill --skills skill.manip.pick            # → LeRobotDataset v3（社区工具即插即用）
uv run --group learn python scripts/train.py --dataset outputs/lerobot/pick-v1   # 一条命令 ACT 训练
uv run --group learn python scripts/export_onnx.py --checkpoint .../last/pretrained_model \
    --out outputs/policies/pick-v1.onnx                  # checkpoint → 单文件 ONNX（归一化入图+数值校验）
uv run --group sim --group policy embodied sim --task eval/tasks/tabletop_pick_place_v1.yaml \
    --pick-policy outputs/policies/pick-v1.onnx          # 学习技能 vs 脚本技能：同任务同裁判对比
uv run --group sim embodied sim --task eval/tasks/tabletop_pick_place_v1.yaml \
    --perception color                                   # 感知驱动闭环：agent 只见感知，裁判读真值
```

部署侧只需 onnxruntime（零 torch）；训练侧依赖隔离在 `learn` 组（lerobot/torch），CI 不受影响。设计与格式契约见 [decisions.md](docs/decisions.md) D014。

2026-11-29，D052 的原版、比较集、保留集均为 30/30 实际落盒。D053 固定同一对学习权重，在两个平台各发起 180 局独立泛化验证。新种子原光净场实际落盒 Windows/Linux 为 29/30、29/30，暗中性光净场为 0/30、0/30。[泛化结果与失败局](docs/visual-generalization.md) · [原回归证据](docs/grasp-transfer.md)。

D054 固定 D052 的两份学习权重，修复暗光缺测和暖光桌面误收。候选 `f448dd2` 的独立四组实际落盒 Windows 119/120、单核 Linux 119/120。[逐组指标与失败局](docs/visual-transfer.md)

## 快速开始

需要 Python 3.11+ 与 [uv](https://docs.astral.sh/uv/)。

```bash
git clone https://github.com/SuperdeMan/embodied-agent.git && cd embodied-agent
uv sync --group sim                      # 国内网络加前缀 UV_DEFAULT_INDEX=https://pypi.tuna.tsinghua.edu.cn/simple
uv run python scripts/fetch_assets.py    # 拉取 MuJoCo Menagerie 机械臂模型（一次即可）

uv run --group sim embodied console      # Web 控制台 → http://127.0.0.1:8390（语音+场景+时间线）
uv run --group sim embodied sim          # 终端文本指挥仿真臂
uv run --group sim embodied sim --eval 10 --record   # 跑评测并录制 episodes
uv run embodied chat                     # 无仿真的纯认知环（mock 技能）
```

密钥配置参考 [`.env.example`](.env.example)（全部可选）。

## 架构一图

```mermaid
flowchart TB
    subgraph HRI["L4 交互 · Web 控制台（语音全双工）"]
        C["按住说话 / 文本 · 时间线 · 场景流 · 危险动作确认"]
    end
    subgraph S2["L3 认知 System 2 · 0.2–1 Hz"]
        P["PlanBuilder → DAG 计划<br/>DagExecutor 确定性执行 · 执行后世界状态对账 · 有界 replan"]
    end
    subgraph S1["L2 技能 System 1 · 10–50 Hz"]
        SK["SkillRegistry 统一契约<br/>脚本技能（IK+轨迹）⇄ 学习策略（M2 起，对 planner 透明替换）"]
    end
    subgraph HAL["L1 控制 · 50–500 Hz"]
        H["Embodiment 接口：sim / 真机同契约"]
    end
    SG["Safety Guard<br/>围栏闩锁·限幅·白名单·确认"]
    DE["Data Engine<br/>episode → LeRobotDataset"]
    C --> P --> SK --> H
    SG -.写路径强制.- H
    DE -.默认录制.- SK
```

五层职责、关键契约（SkillManifest / Embodiment / Plan / Episode / Provider 族）、技术选型与失效触发器，见 **[docs/architecture.md](docs/architecture.md)**（单一事实来源）。

## 设计原则

1. **接口高于实现**：LLM、VLA 策略、语音、感知、仿真器、本体全部 provider 化——模型半年一换代，押注可换模型的接口，不押注任何单一模型。
2. **数据一等公民**：录制是运行时默认行为；私有场景数据与版本化评测集是护城河，代码不是。
3. **安全独立通道**：计划-执行分离、执行后验证、独立守护；任何一级都不依赖 AI 输出的正确性。
4. **仿真先行**：一切能力先在 sim 闭环并建立评测基线，再上真机。

## 路线图

| 阶段 | 主题 | 状态 | 一句话退出标准 |
|---|---|---|---|
| M0 | 规范与骨架 | ✅ 2026-08-04 | 文档规范齐备，car-agent 复用移植完成，CI 绿 |
| M1 | 仿真闭环 | ✅ 2026-08-05 | 语音指令完成 pick&place 全链路，运行即产数据；版本化评测基线 30/30；三进程拆分 + 活性链（kill 任一上游进程即闩锁停机） |
| M2 | 学习闭环 | 两端三组实际落盒达标 | Windows 和 Linux 双学习共 180/180，使用同一对权重。现场真机另行验收 |
| M3 | 真机落地 | ⏳ | SO-101 真机复现仿真闭环，安全防线全部生效 |
| M4 | VLA 与泛化 | ⏳ | 微调 VLA 接管 ≥2 个技能，未见任务组合可测泛化 |
| M5 | 数据飞轮 | ⏳ | 周级「数据→训练→评测→部署」自动循环，第二本体接入 ≤2 周 |

任务拆解与 DoD 见 **[docs/roadmap.md](docs/roadmap.md)**。

## 与 car-agent 的关系

同作者的智能座舱 multi-agent 系统（云-边协同、语音全双工、LLM 规划 + 确定性执行，~4000 测试）。本项目继承其工程资产与安全方法论并泛化到物理本体：多供应商 LLM/语音网关、规划-执行-验证引擎、可观测与权限体系均为移植改造（文件头标注来源，两仓库零运行时依赖）。评估与迁移记录见 **[docs/reuse-from-car-agent.md](docs/reuse-from-car-agent.md)**，技术决策存档见 **[docs/decisions.md](docs/decisions.md)**。

## License

[Apache-2.0](LICENSE)
