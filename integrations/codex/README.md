# 原生 Codex 接入和验收

从仓库根目录启动原生 Codex。仓库 AGENTS.md 指向 [Skill](../../.agents/skills/pos-research/SKILL.md)。不更改用户级配置、认证、Hooks、插件或模型。普通项目工作可直接进入项目。不要将私有资料、会话原文或令牌写入公共报告。

## 换到新网页工作区

使用已连接个人 GitHub 的干净主线检出。实验必须已获授权保存在同一账号的私有资产库。新对话只给研究问题，例如“继续 personal-os 主线，读取我私有资产库中的 PWM 实验。复核来源、两组结果和未知项，不重新采集或仿真。”题面不提供任何答案。由当前 Codex 执行以下命令，无需再次启动模型。

```sh
python3 -B integrations/github/reuse.py --query PWM
```

* 需要 Python 3.10+ 与当前账号可用的 `gh api` 读权限。仓库名称约定为主项目名加 `-assets`，须由当前用户拥有，可见性为 private 且非 fork。只查询账号、仓库、版本和指定目录，获取唯一命中的文件。不会枚举其他仓库。本次授权不随检出传递。
* 多版本时用 `--list` 代替 `--query PWM`。目录只给出未复核的引用。再用 `--commit SHA --ref REF` 选择明确的版本。权限不足或私有副本缺失时记录阻塞。仅当存在已获授权的 Git 副本时，按[离线步骤](../../ecosystem/README.md)读取。不得从公网搜索私有材料。
* 从成功返回的 data 报告 asset、source、source_revision、receipt、commit 和范围，分别列出两帧的时刻、周期、高电平时长、占空比、样本数、末值与最大绝对误差（A）。明确区分归档读数、电压与初始条件假设、数值仿真及真机未知项。不要将重新计算解析误差表述为重新运行模型。校验摘要不能证明原始采集或作者身份。
* 验收需核对新旧会话确实分离、首次检索成功、证据与旧回执一致、条件完整、无重跑或人工转抄。记录缺测和失败。只有命令行新进程或相同会话内更换目录时，记为工作区恢复。独立的网页验收与原生 CLI 验收分开记录。

## 原生 CLI 对照

下列试验会按官方账号实际能力调用模型，仅适用于获准交给该宿主的资料。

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
