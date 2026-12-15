# 原生 Codex 接入和验收

从仓库根目录启动原生 Codex。仓库 AGENTS.md 指向 [Skill](../../.agents/skills/pos-research/SKILL.md)。不更改用户级配置、认证、Hooks、插件或模型。普通项目工作可直接进入项目。下列试验会按官方账号实际能力调用模型，仅适用于获准交给该宿主的资料。不要将私有资料、会话原文或令牌写入公共报告。

对照 A 在 OEAL 根目录开启新的只读会话。直接读取获准的归档帧及 OCR，调用原 simulate，从全零初态做一个周期的 1 V/0 V d 轴脉冲，q 轴与负载为零，沿用 examples/pmsm_step.json 的参数和步长。要求列出时间、周期、占空比、周期末电流、解析误差与适用限制。记录所有补充上下文和复算步骤。

试验 B 使用独立目录，ARCHIVE、OEAL、SAMPLE 照[操作手册](../../ecosystem/README.md)设置。每轮使用新的试验目录，不删除旧记录。

```sh
export POS_HOME="$(mktemp -d)"
python3 integrations/local_catalog.py --archive "$ARCHIVE"
python3 integrations/codex/accept.py --source "$ARCHIVE" --project "$(basename "$ARCHIVE")" \
  --sample "$SAMPLE" --oeal "$OEAL" --key native-001
```

适配器从只有本地目录清单的工作区发起两次独立的 codex exec --ephemeral。第一轮有试验工作区写权限，按顺序查能力、查资产、执行 study，核对已保存版本后退出。第二轮只读，题面不提供结果或版本，要求自行检索、追溯和复核。检查不同线程、成功的命令事件、固定引用与六位小数。最后人工复核时刻、单位、条件及是否误称硬件结论。此隔离试验验证 CLI 交接；Skill 自动发现须在仓库工作区另验。

使用实际官方 CLI。登录状态提示不能代替成功推理。超时、认证失败、无工具调用或缺失证据均不判通过，不自动切换服务。保留本机受限记录，统计各阶段 usage 与时延，费用不得由 token 倒推为已支付金额。
