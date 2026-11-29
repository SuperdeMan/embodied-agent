# 学习抓取与搬运回归

2026-11-29，运行提交 `9f4ca0f`。Windows 和 Linux 使用同一对学习权重完成原版、比较集与保留集。180 局都通过独立终态接触检查，360 个抓取、放置步骤全部成功。[逐组回执与失败位置对照](../eval/grasp-transfer-20261129.json)。

| 平台 | 原版 0/1/2 | 比较集 13/17/23 | 保留集 31/37/41 |
|---|---:|---:|---:|
| Windows 双学习 | 30/30 | 30/30 | 30/30 |
| Linux 双学习，1 CPU 配额 | 30/30 | 30/30 | 30/30 |

每格 3 个种子，每种子 10 局。两端均使用 640×480 ColorBlob、深度反投影与 CPU ONNX Runtime。Linux 在私网独立镜像 `embodied-grasp-eval:9f4ca0fd83e5` 中运行，资源为 1 CPU、1536 MiB 和 128 PID，根文件系统只读。观察限时 1 秒，计算调用限时 2 秒，抓取/放置时域为 12/10 秒仿真时间。

## 两个失败位置

- **seed 13，比较集第 1 局。** 旧顶视图只剩部分红色表面。Windows 在仿真 1.2 秒处报告的中心误差为 10.77 mm，旧抓取在两端各用完 600 个控制采样，夹持判据均未成立。当前估计器在该帧转到侧视图。Windows 方块中心最高由 17.4 mm 升至 79.3 mm，Linux 由 20.0 mm 升至 79.3 mm。两端随后都实际落盒。
- **seed 37，保留集第 19 局。** 旧 Windows 抓取在搬运开始约 0.10 秒后失去夹持，方块最终距盒心水平 134.8 mm。修复后，进入搬运时方块中心由 69.1 mm 升至 77.8 mm，同一放置模型的首个夹爪指令由 0.224 变为 0.011（归一化开度）。最终 Windows 方块距盒心水平 8.3 mm，盒底接触且双爪脱离。Linux 的同一位置也通过了实际释放。

两处在原种子流中的初始坐标已逐项核对。Windows 的单因素对照中，原抓取权重配新视觉在两个目标局都成功；位姿输入抓取权重配旧质心视觉仍在 seed 13 抓空。对照在同一放置模型下分别切换视觉估计与抓取权重，保存了可见相机、控制采样、夹爪反馈、轨迹摘要和终态接触。

## 视觉与学习模型

原方案从可见表面的质心估计位置，并填写单位四元数。现在，对明确声明边长的立方体，用掩码内部深度的邻域差分估计可见面法向，从平面位置扣除半边长求中心。缺少一个或两个面时，只采用有足够可见跨度的轮廓。严重遮挡的视角由既有相机后备路径接手。两个独立可见面可给出同一立方体的等价旋转，取与世界坐标系夹角最小的右手表示；只有一个可见面时沿用单位四元数。

当前 `color` 配置使用已有、接收位置和朝向的抓取 ONNX，SHA-256 为 `0b75781ed8666b39f954a3f21f82c078276dfe30225555ffb45b4ec38c60be51`。配对放置 ONNX 仍为 `1adfaa2ed02759295b0cc5f1b3f096b20af8fff103fbb9783c8b14b6ed9fb02d`。两份权重在所有平台和局次共用，执行端只消费视觉与编码器读数。`color-position` 提供旧质心和单位四元数，可搭配历史位置标定权重 `4f7f3c33a647e247c2132f7ca9726815a8061186e980ee271d3fe8612ca8965c` 复现上一批次。旧标定输入的 SHA-256 已复现。[学习权重与数据来源](learned-pick-residual.md)。

另从独立采集种子 829391 的 512 条专家轨迹中按固定步长选取 384 个姿态，用相同渲染帧对照两种估计。两种方法均观测到全部 384 个姿态，中心误差中位数从 3.26 降至 0.0007 mm，95 分位从 7.24 降至 0.88 mm。9 个旋转超过 5° 的姿态按立方体对称性对齐后，朝向误差中位数从 6.20° 降至 0.0074°。这批数据仅用于独立观测误差检查。

## 复现与验收

备好 Menagerie 资产和两份权重后，在仓库根目录运行以下 PowerShell 命令。独立裁判先按原 YAML 对物体入区评分，再于同一仿真时刻检查实际开度、盒底接触和两侧夹爪脱离。严格验收要求每局两个技能步骤均成功。[资产获取方式](../assets/README.md)。

```powershell
$pick = 'outputs/policies/pick-act-residual-0b75781ed8666b39f954a3f21f82c078276dfe30225555ffb45b4ec38c60be51.onnx'
$place = 'outputs/policies/place-v1.onnx'
$tasks = 'tabletop_pick_place_v1', 'tabletop_pick_place_validation_v1', 'tabletop_pick_place_holdout_v1'
foreach ($name in $tasks) {
    uv run --group sim --group policy embodied sim --task "eval/tasks/$name.yaml" --perception color --pick-policy $pick --place-policy $place --check-release
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
```

从归档示教重建时，以下命令生成了相同的抓取权重，脚本与双学习的原版 30 局均通过实际释放。

```powershell
uv run --group sim --group learn --group policy python scripts/qualify_pick.py --dataset outputs/act-study-20261128/learn-uniform-pick-n200 --perception color
```

Windows 完整测试 988 项、RPC 50 项、16 组 321 项参考故障通过，Linux 隔离检查 106 项通过。常驻私网控制台使用独立的脚本配置。[部署记录](cloud-deployment.md)。
