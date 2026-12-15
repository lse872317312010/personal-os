# 复核 5 A 电流环的历史失败与修正

要回答“原来的 5 A 电流环实验为什么失败，后来哪次通过了”，可以直接核对 [OEAL 发布的完整记录](https://github.com/lse872317312010/open-engineering-agent-lab/tree/0fa22bb490a06822de37bea952bf38402dd369fd/evidence/toolkit/current-loop-design/2026-12-10)。原项目的固定演示有两次提案。报告顶层的成功涵盖了先失败、再修正和重复执行的一致性。只看这个字段会丢掉第一种配置的反例。

| 同步设定带宽与跟踪速率（每秒） | 稳态误差（A） | 超调（A） | 进入并保持在 2% 带内 | 电压越限 | 原项目判定 |
|---:|---:|---:|---:|---:|---|
| 50 | 2.027713 | 0 | 观测结束仍未稳定 | 0 | 未通过 |
| 2000 | 0.000129 | 0.000145 | 阶跃后 1.90 ms | 0 | 通过 |

[固定判据](https://github.com/lse872317312010/open-engineering-agent-lab/blob/6709e916ba91ad9fc2a3cecf027d9e4dd398584d/src/oeal/metrics.py)要求稳态误差不超过 0.05 A、超调不超过 0.5 A、调节时间不超过 5 ms、电压越限为零。未在时窗内稳定记为 null，不能按 0 处理。这里只比较原提案，两项设定同时改变，无法单独归因。

## 从新工作区查回

`OEAL` 指向已获准的本地 OEAL Git 仓库。需要归档提交 `0fa22bb490a06822de37bea952bf38402dd369fd` 下的 `examples/ir/foc-experiment.json` 和 `evidence/toolkit/current-loop-design/2026-12-10` 目录。缺少对象时停止。只读命令只需要 Git 和 Python 3.10+。不联网，不读取工作树改动，不运行仓库中的程序。

```sh
python3 -B -S integrations/oeal_b1.py --oeal "$OEAL"
```

1. 核对固定清单、目标与原账本五个对象的内容摘要，关联两份输入与原始轨迹、两张原验收记录和重复运行记录。每个候选保留 proposal、hypothesis、experiment_sha256、result_sha256、samples_sha256、原判定和指标。
2. 区分 archive_commit（承载公开资料的版本）和 source_commit（当时执行的版本）。原始记录可用 folder 下的 `p3/ledger/<run_record>.json` 与 `p3/ledger/<verification_record>.json` 定位。原始采样、运行机器路径和会话记录不进入本地摘要。摘要校验不能认证作者。
3. 已有 POS 契约依赖时，可用 `./pos --read-only discover --project 电流环` 查本地历史。要将本次核对保存为本地候选，在上述命令中去掉 `-S` 并增加 `--key 新键`。用 `./pos --read-only payload "$REF"` 和 `./pos --read-only receipt "$RID"` 查回。新回执仅记录历史核对，保持 pending。相同键重查时仍须能读取归档。

## 何时需要新实验

固定工况使用合成 PMSM，电阻 0.3 Ω，d、q 轴电感均为 0.8 mH。以 48 V 母线和线性平均逆变器运行 20 ms，在 1 ms 时将 q 轴指令从 0 变为 5 A，d 轴指令与负载为零。控制周期 50 µs，积分步长 5 µs，计算延迟为零。模型中 120 kHz 排程网格不能证明实际开关行为。参数速率单位是 1/s。

[零速脉冲研究](PWM_PERIODIC.md)可帮助核对电阻和电感的量纲。其输入是 d 轴开环电压，不能用该研究的周期末电流、有效值或核验回执替代 B1 的闭环 q 轴响应。两项证据各自保留。

要判断新提交、新工况或新提案是否达标，使用 OEAL 自己的 [current-loop-design](https://github.com/lse872317312010/open-engineering-agent-lab/blob/0fa22bb490a06822de37bea952bf38402dd369fd/plugins/oeal/skills/current-loop-design/SKILL.md)。先冻结目标和判据，再由原生工具在同一受保护会话内执行和验收。只读查询不重新授权旧会话，不执行控制器，不提供实机参数、稳定性证明或设备权限。复现实验和耗时见[验收记录](ACCEPTANCE.md#复用电流环的两次提案)。
