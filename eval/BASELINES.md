# 评测基线账本（append-only）

规则（docs/roadmap.md 评测驱动）：**基线只能被数据推翻**。每次正式跑版本化任务后追加一行；不删除、不改写历史行。策略/模型/抓取参数变更必须先跑对应任务确认不回退再合入。结果明细 JSON 在本地 `outputs/eval/`（不进 git），本账本记录结论与复现信息。

| 日期 | commit | 任务 | 结果 | 判定 | 备注 |
|---|---|---|---|---|---|
| 2026-08-05 | c368814 | tabletop_pick_place@v1 | 30/30 (100%) | PASS | 首条基线。脚本技能 + 真值感知 + 离线规划器；两段式下降修复后。运行方式：`uv run --group sim embodied sim --task eval/tasks/tabletop_pick_place_v1.yaml` |
| 2026-08-07 | 3f67945 | tabletop_pick_place@v1 | 30/30 (100%) | PASS | M2 管线合入后的回归确认（`held_object` 判定共享化重构涉及技能文件）。脚本技能路径无回退 |
| 2026-08-07 | 3f67945 | tabletop_pick_place@v1 | 29/30 (97%) | PASS | **首个学习策略**：ACT pick（60 专家 demos 按技能切分 16.7k 帧、4000 步 CPU、loss 0.077）经 ONNX 替换脚本 pick，place 仍脚本。唯一失败局 seed=1 pos=(0.013,-0.248)（深位 pick 超时）。运行：`uv run --group sim --group policy embodied sim --task eval/tasks/tabletop_pick_place_v1.yaml --pick-policy outputs/policies/pick-v1.onnx` |
| 2026-08-07 | 3f67945 | tabletop_pick_place@v1 | 29/30 (97%) | PASS | 双学习：pick+place 均 ACT/ONNX（place 3000 步、loss 0.060）。学习 place 在送达的 29 局全成；失败局与上行同一局（pick 深位超时）。距「不劣于脚本 30/30」差 1 局，路径：失败位补采示教/加练——基线只能被数据推翻 |
| 2026-08-08 | 2882181 | tabletop_pick_place@v1 | 30/30 (100%) | PASS | **感知驱动闭环**（D015）：agent 只见 ColorBlob+深度反投影的感知物体（多相机后备+可见度门+运动学附着信念，估计误差 ~2mm），裁判仍读真值。脚本技能 + 感知输入与真值基线打平。运行：`uv run --group sim embodied sim --task eval/tasks/tabletop_pick_place_v1.yaml --perception color` |
| 2026-08-08 | 2882181 | tabletop_pick_place@v1 | 29/30 (97%) | PASS | **全 AI 输入链**：感知物体（color）× 学习 pick（ACT/ONNX）+ 脚本 place。感知 ~2mm 噪声与 identity quat 未劣化策略表现（与真值输入 29/30 同分同失败局：seed=1 深位）。运行：追加 `--perception color --pick-policy outputs/policies/pick-v1.onnx` |
| 2026-08-08 | 6722ec9 | tabletop_pick_place@v1 | 17/30 (57%) | FAIL | **pick-v2 实验失败（负结果如实入账）**：120 episodes 含 33% 深位过采样、6000 步（5.7 epochs），loss 0.066 更低但失败集中于 r≈0.18-0.23 浅中区——深位过采样稀释常见区分布。教训：补弱区数据须保持整体配比。pick-v1 仍为部署策略 |
| 2026-08-08 | 6722ec9 | tabletop_pick_place@v1 | 21/30 (70%) | FAIL | pick-v2 × 感知输入（同上模型）。失败区与真值输入一致，佐证是策略问题非感知问题 |
| 2026-08-08 | 111463f | tabletop_pick_place@v1 | 20/30 (67%) | FAIL | **pick-v3 亦负**：平衡 100 eps（60 旧 + 20 新常规 + 20 深位）、8000 步/9.2 epochs、loss 0.061。数据取证：新旧 episode 组统计同分布（步数/采样节奏/技能时长/动作幅度全同）→ 排除数据污染，指向小数据 ACT 的**训练方差/数据组合敏感**。pick-v1（29/30）保持部署；方法级下一步见 roadmap（固定数据多种子方差研究、部署侧 temporal ensembling） |
| 2026-08-08 | 111463f | tabletop_pick_place@v1 | 24/30 (80%) | PASS* | pick-v3 × 感知输入（同上模型，压线过阈值）。*模型未达部署标准，仅作方差参考记录 |
| 2026-10-29 | 24d780a | tabletop_pick_place@v1 | 30/30 (100%) | PASS | 平台升级前干净基线复测，脚本 + 真值 + 离线规划器；原始结果 150037，完整证据见 `eval/upgrade-20261030.json` |
| 2026-10-29 | df36427 | tabletop_pick_place@v1 | 30/30 (100%) | PASS | 严格参数/Guard/调用许可与效果依赖整改后，脚本 + 真值；干净提交运行，结果 151735 |
| 2026-10-30 | df36427 启动 | tabletop_pick_place@v1 | 29/30 (97%) | PASS* | 脚本 + color；第 3 局 60 秒技能超时，后继跳过。*仅超过任务阈值，未达到历史 30/30；运行中有注释编辑，原因未查明，结果 222929（UTC 文件时间）保留，不因后续成功而覆盖 |
| 2026-10-30 | df36427 + 注释工作树 | tabletop_pick_place@v1 | 29/30 (97%) | PASS* | pick-v1 ONNX + 脚本 place + 真值，第 14 局 horizon reached；与原历史深位工况一致。*不是干净 SHA 发布证据；执行 AST 对照不变，模型摘要及结果 230433 见证据文件 |
| 2026-10-30 | d35c011 | tabletop_pick_place@v1 | 30/30 (100%) | PASS | 脚本 + color 干净提交复测；仅注释/空白变更，无超时阈值或抓取参数放宽；结果 230915。前次超时根因未证明，详见本批交接 |
| 2026-10-30 | c6392de | tabletop_pick_place@v1 | 30/30 (100%) | PASS | D018 持久调用身份、资源准入与未知隔离接入后；干净提交，脚本 + 真值 + 离线规划器，评测使用内存账本；结果 052021，完整环境与边界见 `eval/operation-runtime-20261030.json`。不推及感知/学习/真机 |
| 2026-10-30 | fde3247 | tabletop_pick_place@v1 | 30/30 (100%) | PASS | D019 远端快照与驱动一致性锁接入后，本地干净提交；脚本 + 真值 + 离线规划器，结果 061654。云端候选另行验收，不转借本条 |
| 2026-10-31 | 01f18b7 | tabletop_pick_place@v1 | 30/30 (100%) | PASS | D021 受跟踪线程与停止对账后的干净提交回归；脚本 + 真值 + 离线规划器，原任务参数不变，UTC 文件 20261030-160845。停止故障证据单列，不冒充本任务正常路径结果 |
| 2026-10-31 | 01f18b7 | tabletop_pick_place@v1 | 29/30 (97%) | PASS* | pick-v1 ONNX + 脚本 place + 真值，干净提交；第 14 局 horizon reached 与原工况一致，UTC 文件 20261030-161359。*未达“不劣于脚本”DoD；模型摘要与各项证据见 `eval/stop-reconciliation-20261031.json` |
| 2026-11-03 | fed99f0 | tabletop_pick_place@v1 | 30/30 (100%) | PASS | D022 统一动作包络与遥操作准入后的干净提交；脚本 + 真值 + 离线规划，原参数不变，UTC 文件 20261103-154940。完整测试 579 passed；证据见 `eval/action-admission-20261103.json` |
| 2026-11-03 | fed99f0 | tabletop_pick_place@v1 | 29/30 (97%) | PASS* | pick-v1 ONNX + 脚本 place + 真值，干净提交；第 14 局 horizon reached，模型 SHA256 与前批一致，UTC 文件 20261103-155021。*仍未达到“不劣于脚本”DoD |
| 2026-11-03 | fed99f0 | tabletop_pick_place@v1 | 30/30 (100%) | PASS | 脚本 + color 感知 + 独立真值裁判，干净提交，UTC 文件 20261103-155223。验证新增本体反馈/动作包络未破坏本参考感知链路；不推及 DINO 或真机 |
| 2026-11-04 | 2f943a9 | tabletop_pick_place@v1 | 30/30 (100%) | PASS | D023 对象时效与消费点校验后的干净提交；脚本 + 真值 + 离线规划，原参数不变，UTC 文件 20261104-010658；完整测试 610 passed，证据见 `eval/object-freshness-20261104.json` |
| 2026-11-04 | 2f943a9 | tabletop_pick_place@v1 | 29/30 (97%) | PASS* | pick-v1 ONNX + 脚本 place + 真值，干净提交；模型摘要、失败详情均与 D022 一致，第 14 局 horizon reached，UTC 文件 20261104-010726。*仍未达到“不劣于脚本”DoD |
| 2026-11-04 | 2f943a9 | tabletop_pick_place@v1 | 30/30 (100%) | PASS | 脚本 + color + 独立真值裁判，干净提交，UTC 文件 20261104-010825；对象 TTL 保持 2 秒仿真/2 秒墙钟，未为回归放宽预算；不推及 DINO、跨机视觉或真机 |
| 2026-11-04 | 5e2311f | tabletop_pick_place@v1 | 30/30 (100%) | PASS | D024 持久效果、放置对象准入绑定后的干净提交；脚本 + 真值 + 离线规划，UTC 文件 20261104-013913；完整测试 634 passed，证据见 `eval/effect-reconciliation-20261104.json` |
| 2026-11-04 | 5e2311f | tabletop_pick_place@v1 | 29/30 (97%) | PASS* | pick-v1 ONNX + 脚本 place + 真值；模型摘要及第 14 局 horizon reached 失败详情与 D023 相同，UTC 文件 20261104-013932。*不劣于脚本目标仍未关闭 |
| 2026-11-04 | 5e2311f | tabletop_pick_place@v1 | 30/30 (100%) | PASS | 脚本 + color + 独立真值裁判；持久效果重查与渲染锁回归后，UTC 文件 20261104-014027。云端该 SHA 的候选/常驻/真实 HTTPS 冒烟另见 `eval/cloud-upgrade-20261104.json`，不转借本地 30/30 |
| 2026-11-04 | e8df7ad | tabletop_pick_place@v1 | 30/30 (100%) | PASS | D025 有界观察、只读上下文和预览交接后的干净提交；脚本 + 真值 + 离线规划，UTC 文件 20261104-025850；完整测试 658 passed，证据见 `eval/bounded-observation-20261104.json` |
| 2026-11-04 | e8df7ad | tabletop_pick_place@v1 | 29/30 (97%) | PASS* | pick-v1 ONNX + 脚本 place + 真值；模型摘要及第 14 局 horizon reached 失败详情与 D024 相同，UTC 文件 20261104-025909。*不劣于脚本目标仍未关闭 |
| 2026-11-04 | e8df7ad | tabletop_pick_place@v1 | 30/30 (100%) | PASS | 脚本 + color + 独立真值裁判；默认观察等待 1 秒、原时效预算不变，UTC 文件 20261104-030006。云端并行预览、抓放和阻塞注入另见 `eval/cloud-observation-upgrade-20261104.json`，不转借本地全量结果 |
| 2026-11-04 | 505b60e | tabletop_pick_place@v1 | 30/30 (100%) | PASS | D026 纯计算进程隔离后的干净提交；脚本 + 真值 + 离线规划，UTC 文件 20261104-055837；完整测试 715 passed，证据见 `eval/isolated-compute-20261104.json` |
| 2026-11-04 | 505b60e | tabletop_pick_place@v1 | 29/30 (97%) | PASS* | 隔离 pick-v1 ONNX + 脚本 place + 真值；模型摘要及第 14 局 horizon reached 失败详情与 D025 相同，UTC 文件 20261104-055900。*不劣于脚本目标仍未关闭 |
| 2026-11-04 | 505b60e | tabletop_pick_place@v1 | 30/30 (100%) | PASS | 脚本 + 隔离 color/RGB-D + 独立真值裁判；实际检测和渲染跨进程，UTC 文件 20261104-060229。Linux 故障回收、云端并行预览与抓放另见 `eval/cloud-compute-upgrade-20261104.json` |
| 2026-11-04 | f27d0ac | tabletop_pick_place@v1 | 30/30 | PASS | D027 任务日志与只读恢复评估；scripted_truth，干净提交；原任务参数与时效预算保持。结果 075132，完整测试 749 passed，证据见 `eval/task-recovery-20261104.json` |
| 2026-11-04 | f27d0ac | tabletop_pick_place@v1 | 29/30 | PASS* | D027 任务日志与只读恢复评估；isolated_pick_v1_truth，干净提交；第 14 局 horizon reached 保留，不劣于脚本目标未关闭。结果 075158，完整测试 749 passed，证据见 `eval/task-recovery-20261104.json` |
| 2026-11-04 | f27d0ac | tabletop_pick_place@v1 | 30/30 | PASS | D027 任务日志与只读恢复评估；isolated_color，干净提交；原任务参数与时效预算保持。结果 075618，完整测试 749 passed，证据见 `eval/task-recovery-20261104.json` |
| 2026-11-04 | c1fc926 | tabletop_pick_place@v1 | 30/30 | PASS | D028 存储故障下取消与监督闩锁修复；scripted_truth；原任务与时效预算不变。结果 outputs/eval/tabletop_pick_place@v1-20261104-112750.json；757 项测试，证据见 `eval/cancellation-faults-20261104.json` |
| 2026-11-04 | c1fc926 | tabletop_pick_place@v1 | 29/30 | PASS* | D028 存储故障下取消与监督闩锁修复；isolated_pick_v1_truth；保留第 14 局 horizon reached；未达到不劣于脚本目标。结果 outputs/eval/tabletop_pick_place@v1-20261104-112815.json；757 项测试，证据见 `eval/cancellation-faults-20261104.json` |
| 2026-11-04 | c1fc926 | tabletop_pick_place@v1 | 30/30 | PASS | D028 存储故障下取消与监督闩锁修复；isolated_color；原任务与时效预算不变。结果 outputs/eval/tabletop_pick_place@v1-20261104-113154.json；757 项测试，证据见 `eval/cancellation-faults-20261104.json` |
| 2026-11-04 | a29ad0e | tabletop_pick_place@v1 | 30/30 | PASS | D029 一致恢复审查与权限拒绝契约；scripted_truth；原任务与时效预算不变。结果 outputs/eval/tabletop_pick_place@v1-20261104-123424.json；757 项测试，证据见 `eval/recovery-review-20261104.json` |
| 2026-11-04 | a29ad0e | tabletop_pick_place@v1 | 29/30 | PASS* | D029 一致恢复审查与权限拒绝契约；isolated_pick_v1_truth；保留第 14 局 horizon reached；未达到不劣于脚本目标。结果 outputs/eval/tabletop_pick_place@v1-20261104-123449.json；757 项测试，证据见 `eval/recovery-review-20261104.json` |
| 2026-11-04 | a29ad0e | tabletop_pick_place@v1 | 30/30 | PASS | D029 一致恢复审查与权限拒绝契约；isolated_color；原任务与时效预算不变。结果 outputs/eval/tabletop_pick_place@v1-20261104-123826.json；757 项测试，证据见 `eval/recovery-review-20261104.json` |
| 2026-11-04 | e1b2706 | tabletop_pick_place@v1 | 30/30 | PASS | D030/D031；scripted_truth；原任务预算与物理参数不变。结果 outputs/eval/tabletop_pick_place@v1-20261104-144441.json；证据见 `eval/operator-authorization-20261104.json` |
| 2026-11-04 | e1b2706 | tabletop_pick_place@v1 | 29/30 | PASS* | D030/D031；isolated_pick_v1_truth；保留第 14 局 horizon reached，未达不劣于脚本目标。结果 outputs/eval/tabletop_pick_place@v1-20261104-144505.json；证据见 `eval/operator-authorization-20261104.json` |
| 2026-11-04 | e1b2706 | tabletop_pick_place@v1 | 29/30 | PASS* | D030/D031；isolated_color；仅超过任务阈值，未达到原 30/30 基线；第 30 局 semantic_target_stale，不删除负结果。结果 outputs/eval/tabletop_pick_place@v1-20261104-144844.json；证据见 `eval/operator-authorization-20261104.json` |
| 2026-11-04 | 5b080dd | tabletop_pick_place@v1 | 30/30 | PASS | D030/D031；scripted_truth；原任务预算与物理参数不变。结果 outputs/eval/tabletop_pick_place@v1-20261104-145806.json；证据见 `eval/operator-authorization-20261104.json` |
| 2026-11-04 | 5b080dd | tabletop_pick_place@v1 | 29/30 | PASS* | D030/D031；isolated_pick_v1_truth；保留第 14 局 horizon reached，未达不劣于脚本目标。结果 outputs/eval/tabletop_pick_place@v1-20261104-145831.json；证据见 `eval/operator-authorization-20261104.json` |
| 2026-11-04 | 5b080dd | tabletop_pick_place@v1 | 30/30 | PASS | D030/D031；isolated_color；原任务预算与物理参数不变。结果 outputs/eval/tabletop_pick_place@v1-20261104-150026.json；证据见 `eval/operator-authorization-20261104.json` |
| 2026-11-22 | 90135f0 | tabletop_pick_place@v1 | 30/30 | PASS | D032 受控停止授权与作用域隔离；scripted_truth；干净提交，原任务预算与物理参数不变。结果 outputs/eval/tabletop_pick_place@v1-20261122-012159.json；859 项测试，证据见 `eval/stop-authorization-20261122.json` |
| 2026-11-22 | 90135f0 | tabletop_pick_place@v1 | 29/30 | PASS* | D032 受控停止授权与作用域隔离；isolated_pick_v1_truth；干净提交，保留第 14 局 horizon reached，未达不劣于脚本目标。结果 outputs/eval/tabletop_pick_place@v1-20261122-012218.json；证据见 `eval/stop-authorization-20261122.json` |
| 2026-11-22 | 90135f0 | tabletop_pick_place@v1 | 30/30 | PASS | D032 受控停止授权与作用域隔离；isolated_color；干净提交，原任务预算与物理参数不变。结果 outputs/eval/tabletop_pick_place@v1-20261122-012328.json；证据见 `eval/stop-authorization-20261122.json` |
| 2026-11-22 | 25343fa | tabletop_pick_place@v1 | 30/30 | PASS | D033 RPC mTLS 传输认证与角色隔离；scripted_truth；干净提交，原任务预算与物理参数不变。结果 outputs/eval/tabletop_pick_place@v1-20261122-014716.json；878 项测试，证据见 `eval/rpc-mtls-authorization-20261122.json` |
| 2026-11-22 | 25343fa | tabletop_pick_place@v1 | 29/30 | PASS* | D033 RPC mTLS 传输认证与角色隔离；isolated_pick_v1_truth；干净提交，保留第 14 局 horizon reached，未达不劣于脚本目标。结果 outputs/eval/tabletop_pick_place@v1-20261122-014734.json；证据见 `eval/rpc-mtls-authorization-20261122.json` |
| 2026-11-22 | 25343fa | tabletop_pick_place@v1 | 30/30 | PASS | D033 RPC mTLS 传输认证与角色隔离；isolated_color；干净提交，原任务预算与物理参数不变。结果 outputs/eval/tabletop_pick_place@v1-20261122-014923.json；证据见 `eval/rpc-mtls-authorization-20261122.json` |
| 2026-11-22 | cb05aee | tabletop_pick_place@v1 | 30/30 | PASS | D034 物理控制进程隔离；默认隔离物理控制 + scripted_truth；干净提交，原任务预算与物理参数不变。结果 outputs/eval/tabletop_pick_place@v1-20261122-042225.json；897 项测试，证据见 `eval/physical-control-isolation-20261122.json` |
| 2026-11-22 | cb05aee | tabletop_pick_place@v1 | 29/30 | PASS* | D034 物理控制进程隔离；默认隔离物理控制 + isolated_pick_v1_truth；干净提交，保留第 14 局 horizon reached，未达不劣于脚本目标。结果 outputs/eval/tabletop_pick_place@v1-20261122-042259.json；证据见 `eval/physical-control-isolation-20261122.json` |
| 2026-11-22 | cb05aee | tabletop_pick_place@v1 | 30/30 | PASS | D034 物理控制进程隔离；默认隔离物理控制 + isolated_color（物理/渲染/检测全跨进程）；干净提交，原任务预算与物理参数不变。结果 outputs/eval/tabletop_pick_place@v1-20261122-042409.json；证据见 `eval/physical-control-isolation-20261122.json` |
| 2026-11-22 | b723417 | tabletop_pick_place@v1 | 30/30 | PASS | D035 P1 延迟/过期率/Episode 崩溃完整性基线；默认隔离物理控制 + scripted_truth；干净提交，原任务预算与物理参数不变。结果 outputs/eval/tabletop_pick_place@v1-20261122-045910.json；904 项测试，证据见 `eval/p1-metrics-baseline-20261122.json` |
| 2026-11-22 | b723417 | tabletop_pick_place@v1 | 29/30 | PASS* | D035 P1 延迟/过期率/Episode 崩溃完整性基线；默认隔离物理控制 + isolated_pick_v1_truth；干净提交，保留第 14 局 horizon reached，未达不劣于脚本目标。结果 outputs/eval/tabletop_pick_place@v1-20261122-045946.json；证据见 `eval/p1-metrics-baseline-20261122.json` |
| 2026-11-22 | b723417 | tabletop_pick_place@v1 | 30/30 | PASS | D035 P1 延迟/过期率/Episode 崩溃完整性基线；默认隔离物理控制 + isolated_color（物理/渲染/检测全跨进程）；干净提交，原任务预算与物理参数不变。结果 outputs/eval/tabletop_pick_place@v1-20261122-050132.json；证据见 `eval/p1-metrics-baseline-20261122.json` |
| 2026-11-22 | c549839 | tabletop_pick_place@v1 | 30/30 | PASS | D036 跨机视觉/观察时钟契约；默认隔离物理控制 + scripted_truth；干净提交，原任务预算与物理参数不变。结果 outputs/eval/tabletop_pick_place@v1-20261122-055040.json；924 项测试，证据见 `eval/cross-host-observation-clock-20261122.json` |
| 2026-11-22 | c549839 | tabletop_pick_place@v1 | 29/30 | PASS* | D036 跨机视觉/观察时钟契约；默认隔离物理控制 + isolated_pick_v1_truth；干净提交，保留第 14 局 horizon reached，未达不劣于脚本目标。结果 outputs/eval/tabletop_pick_place@v1-20261122-055116.json；证据见 `eval/cross-host-observation-clock-20261122.json` |
| 2026-11-22 | c549839 | tabletop_pick_place@v1 | 30/30 | PASS | D036 跨机视觉/观察时钟契约；默认隔离物理控制 + isolated_color（物理/渲染/检测全跨进程）；干净提交，原任务预算与物理参数不变。结果 outputs/eval/tabletop_pick_place@v1-20261122-055239.json；证据见 `eval/cross-host-observation-clock-20261122.json` |
| 2026-11-22 | 75853f5 | tabletop_pick_place@v1 | 30/30 | PASS | D037 ReleaseBundle/ModelBundle 兼容预检与 v2 降级恢复演练；默认隔离物理控制 + scripted_truth；干净提交，原任务预算与物理参数不变。结果 outputs/eval/tabletop_pick_place@v1-20261122-065144.json；936 项测试，证据见 `eval/release-compatibility-20261122.json` |
| 2026-11-22 | 75853f5 | tabletop_pick_place@v1 | 29/30 | PASS* | D037 ReleaseBundle/ModelBundle 兼容预检与 v2 降级恢复演练；默认隔离物理控制 + isolated_pick_v1_truth；干净提交，保留第 14 局 horizon reached，未达不劣于脚本目标。结果 outputs/eval/tabletop_pick_place@v1-20261122-065225.json；证据见 `eval/release-compatibility-20261122.json` |
| 2026-11-22 | 75853f5 | tabletop_pick_place@v1 | 30/30 | PASS | D037 ReleaseBundle/ModelBundle 兼容预检与 v2 降级恢复演练；默认隔离物理控制 + isolated_color（物理/渲染/检测全跨进程）；干净提交，原任务预算与物理参数不变。结果 outputs/eval/tabletop_pick_place@v1-20261122-065341.json；证据见 `eval/release-compatibility-20261122.json` |
| 2026-11-28 | 463199e | tabletop_pick_place@v1 | 30/30 | PASS | D041，隔离物理控制，脚本 + 真值。完整与 Linux 证据见 `eval/controlled-step-retry-20261128.json`。 |
| 2026-11-28 | 463199e | tabletop_pick_place@v1 | 29/30 | PASS* | 隔离 pick-v1 + 脚本放置 + 真值。第 14 局 seed 1 达到策略时域上限，M2 不劣于脚本目标仍待达成。 |
| 2026-11-28 | 463199e | tabletop_pick_place@v1 | 30/30 | PASS | 隔离 ColorBlob + 脚本，使用独立真值裁判。 |
| 2026-11-29 | 77b754d | tabletop_pick_place@v1 | 30/30 | PASS | D042 浏览器文本传输修复，隔离物理控制、脚本 + 真值。测试与真实浏览器证据见 `eval/console-text-receipts-20261129.json`。 |
| 2026-11-29 | 8618b8a | tabletop_pick_place@v1 | 30/30 | PASS | Windows 脚本真值。失败局 无。配置与原始报告摘要见 [D044–D047](learned-pick-residual-20261129.json)。 |
| 2026-11-29 | 8618b8a | tabletop_pick_place@v1 | 30/30 | PASS | Windows 脚本 ColorBlob。失败局 无。配置与原始报告摘要见 [D044–D047](learned-pick-residual-20261129.json)。 |
| 2026-11-29 | 8618b8a | tabletop_pick_place@v1 | 29/30 | PASS* | Windows 旧 pick-v1 + 脚本放置。失败局 14。配置与原始报告摘要见 [D044–D047](learned-pick-residual-20261129.json)。 |
| 2026-11-29 | 8618b8a | tabletop_pick_place@v1 | 30/30 | PASS | Windows 双学习真值。失败局 无。配置与原始报告摘要见 [D044–D047](learned-pick-residual-20261129.json)。 |
| 2026-11-29 | 8618b8a | tabletop_pick_place@v1 | 30/30 | PASS | Windows 双学习 ColorBlob。失败局 无。配置与原始报告摘要见 [D044–D047](learned-pick-residual-20261129.json)。 |
| 2026-11-29 | 8618b8a | tabletop_pick_place_validation_13_17_23@v1 | 30/30 | PASS | Windows 双学习真值比较集。失败局 无。配置与原始报告摘要见 [D044–D047](learned-pick-residual-20261129.json)。 |
| 2026-11-29 | 8618b8a | tabletop_pick_place_validation_13_17_23@v1 | 29/30 | PASS* | Windows 双学习 ColorBlob 比较集。失败局 1。配置与原始报告摘要见 [D044–D047](learned-pick-residual-20261129.json)。 |
| 2026-11-29 | 8618b8a | tabletop_pick_place_reserve_31_37_41@v1 | 30/30 | PASS | Windows 双学习真值保留集。失败局 无。配置与原始报告摘要见 [D044–D047](learned-pick-residual-20261129.json)。 |
| 2026-11-29 | 8618b8a | tabletop_pick_place_reserve_31_37_41@v1 | 29/30 | PASS* | Windows 双学习 ColorBlob 保留集。失败局 19。配置与原始报告摘要见 [D044–D047](learned-pick-residual-20261129.json)。 |
| 2026-11-29 | 8618b8a | tabletop_pick_place@v1 | 29/30 | PASS* | Windows 新学习抓取 + 脚本放置。失败局 19。配置与原始报告摘要见 [D044–D047](learned-pick-residual-20261129.json)。 |
| 2026-11-29 | 8618b8a | tabletop_pick_place@v1 | 11/30 | FAIL | Windows 旧数据独立训练 seed 1001，第 4000 步。失败局 1、3、4、6、7、10、11、12、13、15、17、18、20、21、22、24、28、29、30。配置与原始报告摘要见 [D044–D047](learned-pick-residual-20261129.json)。 |
| 2026-11-29 | 8618b8a | tabletop_pick_place@v1 | 30/30 | PASS | Linux 1 CPU，双学习，输入 off，计划 30 局。[原始配置](learned-pick-residual-20261129.json)。 |
| 2026-11-29 | 8618b8a | tabletop_pick_place_reserve_31_37_41@v1 | 30/30 | PASS | Linux 1 CPU，双学习，输入 off，计划 30 局。[原始配置](learned-pick-residual-20261129.json)。 |
| 2026-11-29 | 8618b8a | tabletop_pick_place@v1 | 中断，已评 3/30，成功 0 | INCOMPLETE | Linux 1 CPU，双学习，输入 color，计划 30 局。[原始配置](learned-pick-residual-20261129.json)。 |
| 2026-11-29 | 8618b8a | tabletop_pick_place_reserve_31_37_41@v1 | 中断，已评 2/30，成功 0 | INCOMPLETE | Linux 1 CPU，双学习，输入 color，计划 30 局。[原始配置](learned-pick-residual-20261129.json)。 |
| 2026-11-29 | 8618b8a | tabletop_pick_place@v1 | 中断，已评 1/30，成功 1 | INCOMPLETE | Linux 2 CPU，双学习，输入 color，计划 30 局。[原始配置](learned-pick-residual-20261129.json)。 |
| 2026-11-29 | 8618b8a | tabletop_pick_place_reserve_31_37_41@v1 | 0/30 | FAIL | Linux 2 CPU，双学习，输入 color，计划 30 局。[原始配置](learned-pick-residual-20261129.json)。 |
| 2026-11-29 | a8eee34 | tabletop_pick_place@v1 | 30/30 | PASS | D048 单命令，Windows 隔离仿真，仿真真值，脚本。[配对与来源](learned-pick-recipe-20261129.json)。 |
| 2026-11-29 | a8eee34 | tabletop_pick_place@v1 | 30/30 | PASS | D048 单命令，Windows 隔离仿真，仿真真值，双学习。[配对与来源](learned-pick-recipe-20261129.json)。 |
| 2026-11-29 | a8eee34 | tabletop_pick_place@v1 | 30/30 | PASS | D048 单命令，Windows 隔离仿真，ColorBlob 相机，脚本。[配对与来源](learned-pick-recipe-20261129.json)。 |
| 2026-11-29 | a8eee34 | tabletop_pick_place@v1 | 30/30 | PASS | D048 单命令，Windows 隔离仿真，ColorBlob 相机，双学习。[配对与来源](learned-pick-recipe-20261129.json)。 |
| 2026-11-29 | 11e4009 | tabletop_pick_place@v1 | 30/30 | PASS | D049，Windows 脚本真值。[对象截止点回归](object-deadline-20261129.json)。 |
| 2026-11-29 | 11e4009 | tabletop_pick_place@v1 | 30/30 | PASS | D049，Windows 脚本 ColorBlob。[对象截止点回归](object-deadline-20261129.json)。 |
| 2026-11-29 | 11e4009 | tabletop_pick_place@v1 | 30/30 | PASS | D049，Windows 双学习真值。[对象截止点回归](object-deadline-20261129.json)。 |
| 2026-11-29 | 11e4009 | tabletop_pick_place@v1 | 30/30 | PASS | D049，Windows 双学习 ColorBlob。[对象截止点回归](object-deadline-20261129.json)。 |
| 2026-11-29 | 11e4009 | tabletop_pick_place@v1 | 30/30 | PASS | D049，Linux 单核隔离候选，脚本真值。[容器回执](object-deadline-20261129.json)。 |
| 2026-11-29 | 3ae4c8c | tabletop_pick_place@v1 | 30/30 | PASS | Linux 单核 脚本 ColorBlob。位置分见结果列，实际释放为 30/30。严格验收要求每局两个技能步骤成功且实际落盒。[回执](linux-camera-release-20261129.json)。 |
| 2026-11-29 | 3ae4c8c | tabletop_pick_place@v1 | 30/30 | PASS | Linux 单核 双学习 ColorBlob。位置分见结果列，实际释放为 30/30。严格验收要求每局两个技能步骤成功且实际落盒。[回执](linux-camera-release-20261129.json)。 |
| 2026-11-29 | 3ae4c8c | tabletop_pick_place_validation_13_17_23@v1 | 29/30 | FAIL* | Linux 单核 双学习 ColorBlob 比较集。位置分见结果列，实际释放为 29/30。严格验收要求每局两个技能步骤成功且实际落盒。[回执](linux-camera-release-20261129.json)。 |
| 2026-11-29 | 3ae4c8c | tabletop_pick_place_reserve_31_37_41@v1 | 30/30 | PASS | Linux 单核 双学习 ColorBlob 保留集。位置分见结果列，实际释放为 30/30。严格验收要求每局两个技能步骤成功且实际落盒。[回执](linux-camera-release-20261129.json)。 |
| 2026-11-29 | 3ae4c8c | tabletop_pick_place@v1 | 30/30 | PASS | Windows 脚本真值。位置分见结果列，实际释放为 30/30。严格验收要求每局两个技能步骤成功且实际落盒。[回执](linux-camera-release-20261129.json)。 |
| 2026-11-29 | 3ae4c8c | tabletop_pick_place@v1 | 30/30 | PASS | Windows 脚本 ColorBlob。位置分见结果列，实际释放为 30/30。严格验收要求每局两个技能步骤成功且实际落盒。[回执](linux-camera-release-20261129.json)。 |
| 2026-11-29 | 3ae4c8c | tabletop_pick_place@v1 | 30/30 | PASS | Windows 双学习 ColorBlob。位置分见结果列，实际释放为 30/30。严格验收要求每局两个技能步骤成功且实际落盒。[回执](linux-camera-release-20261129.json)。 |
| 2026-11-29 | 3ae4c8c | tabletop_pick_place@v1 | 30/30 | PASS | Windows 双学习真值。位置分见结果列，实际释放为 30/30。严格验收要求每局两个技能步骤成功且实际落盒。[回执](linux-camera-release-20261129.json)。 |
| 2026-11-29 | 3ae4c8c | tabletop_pick_place_validation_13_17_23@v1 | 29/30 | FAIL* | Windows 双学习 ColorBlob 比较集。位置分见结果列，实际释放为 29/30。严格验收要求每局两个技能步骤成功且实际落盒。[回执](linux-camera-release-20261129.json)。 |
| 2026-11-29 | 3ae4c8c | tabletop_pick_place_reserve_31_37_41@v1 | 29/30 | FAIL* | Windows 双学习 ColorBlob 保留集。位置分见结果列，实际释放为 29/30。严格验收要求每局两个技能步骤成功且实际落盒。[回执](linux-camera-release-20261129.json)。 |
| 2026-11-29 | 9f4ca0f | tabletop_pick_place@v1 | 30/30 | PASS | Linux 1 CPU，脚本 ColorBlob，实际释放 30/30，全部 60 个技能步骤成功。[D052 回执](grasp-transfer-20261129.json)。 |
| 2026-11-29 | 9f4ca0f | tabletop_pick_place@v1 | 30/30 | PASS | Linux 1 CPU，双学习原版，实际释放 30/30，全部 60 个技能步骤成功。[D052 回执](grasp-transfer-20261129.json)。 |
| 2026-11-29 | 9f4ca0f | tabletop_pick_place_validation_13_17_23@v1 | 30/30 | PASS | Linux 1 CPU，双学习比较集，实际释放 30/30，全部 60 个技能步骤成功。[D052 回执](grasp-transfer-20261129.json)。 |
| 2026-11-29 | 9f4ca0f | tabletop_pick_place_reserve_31_37_41@v1 | 30/30 | PASS | Linux 1 CPU，双学习保留集，实际释放 30/30，全部 60 个技能步骤成功。[D052 回执](grasp-transfer-20261129.json)。 |
| 2026-11-29 | 9f4ca0f | tabletop_pick_place@v1 | 30/30 | PASS | Windows，脚本真值，实际释放 30/30，全部 60 个技能步骤成功。[D052 回执](grasp-transfer-20261129.json)。 |
| 2026-11-29 | 9f4ca0f | tabletop_pick_place@v1 | 30/30 | PASS | Windows，脚本 ColorBlob，实际释放 30/30，全部 60 个技能步骤成功。[D052 回执](grasp-transfer-20261129.json)。 |
| 2026-11-29 | 9f4ca0f | tabletop_pick_place@v1 | 30/30 | PASS | Windows，双学习原版，实际释放 30/30，全部 60 个技能步骤成功。[D052 回执](grasp-transfer-20261129.json)。 |
| 2026-11-29 | 9f4ca0f | tabletop_pick_place_validation_13_17_23@v1 | 30/30 | PASS | Windows，双学习比较集，实际释放 30/30，全部 60 个技能步骤成功。[D052 回执](grasp-transfer-20261129.json)。 |
| 2026-11-29 | 9f4ca0f | tabletop_pick_place_reserve_31_37_41@v1 | 30/30 | PASS | Windows，双学习保留集，实际释放 30/30，全部 60 个技能步骤成功。[D052 回执](grasp-transfer-20261129.json)。 |
| 2026-11-29 | 0de35a7 | tabletop_visual_generalization@v1 / reference_clear | 29/30 | 实测 | Windows 原光照、净场，抓稳 29/30，新观测缺测 0/332。首次执行。[回执](visual-generalization-20261129.json)。 |
| 2026-11-29 | 0de35a7 | tabletop_visual_generalization@v1 / reference_rig | 22/30 | 实测 | Windows 原光照、挡架，抓稳 22/30，新观测缺测 24/268。首次执行。[回执](visual-generalization-20261129.json)。 |
| 2026-11-29 | 0de35a7 | tabletop_visual_generalization@v1 / dim_clear | 0/30 | 实测 | Windows 暗中性光、净场，抓稳 0/30，新观测缺测 49/84。首次执行。[回执](visual-generalization-20261129.json)。 |
| 2026-11-29 | 0de35a7 | tabletop_visual_generalization@v1 / dim_rig | 0/30 | 实测 | Windows 暗中性光、挡架，抓稳 0/30，新观测缺测 49/84。首次执行。[回执](visual-generalization-20261129.json)。 |
| 2026-11-29 | 0de35a7 | tabletop_visual_generalization@v1 / warm_clear | 21/30 | 实测 | Windows 暖色斜光、净场，抓稳 22/30，新观测缺测 22/258。首次执行。[回执](visual-generalization-20261129.json)。 |
| 2026-11-29 | 0de35a7 | tabletop_visual_generalization@v1 / warm_rig | 12/30 | 实测 | Windows 暖色斜光、挡架，抓稳 15/30，新观测缺测 40/186。首次执行。[回执](visual-generalization-20261129.json)。 |
| 2026-11-29 | 0de35a7 | tabletop_visual_generalization@v1 / reference_clear | 29/30 | 实测 | Linux 1 CPU 原光照、净场，抓稳 29/30，新观测缺测 0/332。首次执行。[回执](visual-generalization-20261129.json)。 |
| 2026-11-29 | 0de35a7 | tabletop_visual_generalization@v1 / reference_rig | 21/30 | 实测 | Linux 1 CPU 原光照、挡架，抓稳 22/30，新观测缺测 21/264。首次执行。[回执](visual-generalization-20261129.json)。 |
| 2026-11-29 | 0de35a7 | tabletop_visual_generalization@v1 / dim_clear | 0/30 | 实测 | Linux 1 CPU 暗中性光、净场，抓稳 0/30，新观测缺测 47/82。首次执行。[回执](visual-generalization-20261129.json)。 |
| 2026-11-29 | 0de35a7 | tabletop_visual_generalization@v1 / dim_rig | 0/30 | 实测 | Linux 1 CPU 暗中性光、挡架，抓稳 0/30，新观测缺测 43/74。首次执行。[回执](visual-generalization-20261129.json)。 |
| 2026-11-29 | 0de35a7 | tabletop_visual_generalization@v1 / warm_clear | 21/30 | 实测 | Linux 1 CPU 暖色斜光、净场，抓稳 23/30，新观测缺测 21/263。首次执行。[回执](visual-generalization-20261129.json)。 |
| 2026-11-29 | 0de35a7 | tabletop_visual_generalization@v1 / warm_rig | 11/30 | 实测 | Linux 1 CPU 暖色斜光、挡架，抓稳 12/30，新观测缺测 38/172。首次执行。[回执](visual-generalization-20261129.json)。 |
| 2026-11-30 | 6238cd4 | tabletop_visual_generalization@v1 / reference_clear | 29/30 | 实测 | D054 Windows，抓稳 29/30，缺测 0/332，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | f448dd2 | tabletop_visual_generalization@v1 / reference_clear | 29/30 | 实测 | D054 Windows，抓稳 29/30，缺测 0/332，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | 6238cd4 | tabletop_visual_generalization@v1 / reference_rig | 22/30 | 实测 | D054 Windows，抓稳 22/30，缺测 24/268，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | f448dd2 | tabletop_visual_generalization@v1 / reference_rig | 22/30 | 实测 | D054 Windows，抓稳 22/30，缺测 24/268，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | 6238cd4 | tabletop_visual_generalization@v1 / dim_clear | 0/30 | 实测 | D054 Windows，抓稳 0/30，缺测 49/84，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | f448dd2 | tabletop_visual_generalization@v1 / dim_clear | 30/30 | 实测 | D054 Windows，抓稳 30/30，缺测 0/330，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | 6238cd4 | tabletop_visual_generalization@v1 / dim_rig | 0/30 | 实测 | D054 Windows，抓稳 0/30，缺测 49/84，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | f448dd2 | tabletop_visual_generalization@v1 / dim_rig | 22/30 | 实测 | D054 Windows，抓稳 22/30，缺测 24/268，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | 6238cd4 | tabletop_visual_generalization@v1 / warm_clear | 21/30 | 实测 | D054 Windows，抓稳 22/30，缺测 22/258，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | f448dd2 | tabletop_visual_generalization@v1 / warm_clear | 30/30 | 实测 | D054 Windows，抓稳 30/30，缺测 0/330，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | 6238cd4 | tabletop_visual_generalization@v1 / warm_rig | 12/30 | 实测 | D054 Windows，抓稳 15/30，缺测 40/186，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | f448dd2 | tabletop_visual_generalization@v1 / warm_rig | 22/30 | 实测 | D054 Windows，抓稳 22/30，缺测 22/268，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | 6238cd4 | tabletop_visual_transfer@v2 / low_clear | 0/30 | 实测 | D054 Windows，抓稳 0/30，缺测 36/47，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | f448dd2 | tabletop_visual_transfer@v2 / low_clear | 30/30 | 实测 | D054 Windows，抓稳 30/30，缺测 0/330，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | 6238cd4 | tabletop_visual_transfer@v2 / low_shifted | 0/30 | 实测 | D054 Windows，抓稳 0/30，缺测 34/42，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | f448dd2 | tabletop_visual_transfer@v2 / low_shifted | 29/30 | 实测 | D054 Windows，抓稳 30/30，缺测 18/326，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | 6238cd4 | tabletop_visual_transfer@v2 / amber_clear | 0/30 | 实测 | D054 Windows，抓稳 0/30，缺测 30/30，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | f448dd2 | tabletop_visual_transfer@v2 / amber_clear | 30/30 | 实测 | D054 Windows，抓稳 30/30，缺测 0/330，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | 6238cd4 | tabletop_visual_transfer@v2 / amber_shifted | 0/30 | 实测 | D054 Windows，抓稳 0/30，缺测 30/30，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | f448dd2 | tabletop_visual_transfer@v2 / amber_shifted | 30/30 | 实测 | D054 Windows，抓稳 30/30，缺测 17/330，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | 6238cd4 | tabletop_visual_generalization@v1 / reference_clear | 28/30 | 实测 | D054 Linux 1 CPU，抓稳 28/30，缺测 0/321，完成 29/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | f448dd2 | tabletop_visual_generalization@v1 / reference_clear | 29/30 | 实测 | D054 Linux 1 CPU，抓稳 29/30，缺测 0/332，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | 6238cd4 | tabletop_visual_generalization@v1 / reference_rig | 22/30 | 实测 | D054 Linux 1 CPU，抓稳 22/30，缺测 22/268，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | f448dd2 | tabletop_visual_generalization@v1 / reference_rig | 21/30 | 实测 | D054 Linux 1 CPU，抓稳 22/30，缺测 22/265，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | 6238cd4 | tabletop_visual_generalization@v1 / dim_clear | 0/30 | 实测 | D054 Linux 1 CPU，抓稳 0/30，缺测 49/84，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | f448dd2 | tabletop_visual_generalization@v1 / dim_clear | 30/30 | 实测 | D054 Linux 1 CPU，抓稳 30/30，缺测 0/330，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | 6238cd4 | tabletop_visual_generalization@v1 / dim_rig | 0/30 | 实测 | D054 Linux 1 CPU，抓稳 0/30，缺测 48/83，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | f448dd2 | tabletop_visual_generalization@v1 / dim_rig | 22/30 | 实测 | D054 Linux 1 CPU，抓稳 22/30，缺测 22/268，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | 6238cd4 | tabletop_visual_generalization@v1 / warm_clear | 20/30 | 实测 | D054 Linux 1 CPU，抓稳 22/30，缺测 18/255，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | f448dd2 | tabletop_visual_generalization@v1 / warm_clear | 30/30 | 实测 | D054 Linux 1 CPU，抓稳 30/30，缺测 0/330，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | 6238cd4 | tabletop_visual_generalization@v1 / warm_rig | 11/30 | 实测 | D054 Linux 1 CPU，抓稳 13/30，缺测 40/180，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | f448dd2 | tabletop_visual_generalization@v1 / warm_rig | 21/30 | 实测 | D054 Linux 1 CPU，抓稳 22/30，缺测 22/265，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | 6238cd4 | tabletop_visual_transfer@v2 / low_clear | 0/30 | 实测 | D054 Linux 1 CPU，抓稳 0/30，缺测 36/47，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | f448dd2 | tabletop_visual_transfer@v2 / low_clear | 30/30 | 实测 | D054 Linux 1 CPU，抓稳 30/30，缺测 0/330，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | 6238cd4 | tabletop_visual_transfer@v2 / low_shifted | 0/30 | 实测 | D054 Linux 1 CPU，抓稳 0/30，缺测 34/42，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | f448dd2 | tabletop_visual_transfer@v2 / low_shifted | 29/30 | 实测 | D054 Linux 1 CPU，抓稳 29/30，缺测 18/326，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | 6238cd4 | tabletop_visual_transfer@v2 / amber_clear | 0/30 | 实测 | D054 Linux 1 CPU，抓稳 0/30，缺测 30/30，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | f448dd2 | tabletop_visual_transfer@v2 / amber_clear | 30/30 | 实测 | D054 Linux 1 CPU，抓稳 30/30，缺测 0/330，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | 6238cd4 | tabletop_visual_transfer@v2 / amber_shifted | 0/30 | 实测 | D054 Linux 1 CPU，抓稳 0/30，缺测 30/30，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | f448dd2 | tabletop_visual_transfer@v2 / amber_shifted | 30/30 | 实测 | D054 Linux 1 CPU，抓稳 30/30，缺测 17/330，完成 30/30。[配对回执](visual-transfer-d054.json) |
| 2026-11-30 | f448dd2 | tabletop_pick_place@v1 | 30/30 | PASS | D054 Windows 原版色块感知双学习，独立松爪落盒复核。[回执](visual-transfer-d054.json) |
| 2026-11-30 | f448dd2 | tabletop_pick_place@v1 | 30/30 | PASS | D054 Windows 原版默认真值感知脚本，独立松爪落盒复核。[回执](visual-transfer-d054.json) |
| 2026-11-30 | f448dd2 | tabletop_pick_place@v1 | 30/30 | PASS | D054 单核 Linux 原版色块感知双学习，独立松爪落盒复核。[回执](visual-transfer-d054.json) |
| 2026-11-30 | f448dd2 | tabletop_pick_place@v1 | 30/30 | PASS | D054 单核 Linux 原版默认真值感知脚本，独立松爪落盒复核。[回执](visual-transfer-d054.json) |
| 2026-11-30 | 6238cd4 | tabletop_visual_generalization@v1 / reference_clear | 29/30 | 串行复查 | D054 单核 Linux 另行复查整组，首次落盒 28/30 单列保留。[回执](visual-transfer-d054.json) |
