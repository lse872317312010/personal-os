# Personal OS

[![POS ecosystem](https://github.com/lse872317312010/personal-os/actions/workflows/pos-ecosystem.yml/badge.svg?event=pull_request)](https://github.com/lse872317312010/personal-os/actions/workflows/pos-ecosystem.yml)

**Personal OS（POS）为跨项目研究提供统一的命令行入口。** 它把结论与原始文件、代码版本和验收记录关联起来。即使换到新的 Codex 会话，你也能核对实验条件、追溯失败原因，判断哪些结果可以复用。

[快速开始](#快速开始) · [研究示例](#研究示例) · [CLI 手册](ecosystem/README.md) · [Codex 接入](integrations/codex/README.md) · [路线图](docs/ROADMAP.md)

![Codex 负责规划并调用 POS CLI。POS 按版本查找证据，OEAL、QuantOs 等项目负责专业实验与验收。](docs/assets/research-flow.svg)

## 快速开始

首次查询公开目录只需 **Git 和 Python 3.10+**。无需安装第三方包、登录 GitHub 或配置模型。

```sh
git clone https://github.com/lse872317312010/personal-os.git
cd personal-os
python3 -B pos --read-only discover --query "调节时间"
```

在 Windows 上，已安装 Python 3.12 的用户可将 `python3` 换成 `py -3.12`。

查询结果中有两个值得关注的字段。

- `data.capabilities` 包含 `oeal.b1`，其中的 `acceptance` 指向[电流环实验记录](docs/OEAL_B1.md)。
- `data.index` 为 `missing` 表示本机尚无可查的历史索引。你仍然可以查询公开目录。

用同一入口查找回测工具，或查看当前版本的研发目标。

```sh
python3 -B pos --read-only discover --project "回测"
python3 -B pos --read-only intent
```

第一条会找到 [QuantOs](docs/QUANTOS.md) 的合成回测和成本分析工具。以上查询都不会创建工作单或运行实验。

## 研究示例

在仓库根目录启动 Codex，直接提出研究问题。Codex 根据[项目指引](AGENTS.md)和[研究 Skill](.agents/skills/pos-research/SKILL.md) 调用 POS CLI。以下示例使用已获授权的 OEAL 实验记录。

> 上次的 5 A 电流环实验，如果把调节时间上限从 5 ms 收紧到 2 ms，修正方案还有多少余量？请只查已有记录。

[原实验](docs/OEAL_B1.md)记录了两次提案。第一版在观测结束时仍未稳定，修正后的仿真调节时间为 **1.90 ms**。按新上限计算，余量为 **0.10 ms（5%）**。

[新会话的复核记录](docs/ACCEPTANCE.md#oeal-离线接续)显示，Codex 查回了原件，没有重跑仿真。这个结论只适用于原仿真工况，真实电机仍需单独验证。

## 证据与工作单

要查询本机历史或核对原件，先按[环境说明](ecosystem/README.md#本地目录与依赖)安装依赖。访问私有记录还需要所有者授权。

| 你想做什么 | POS 如何处理 | 操作指南 |
| --- | --- | --- |
| 找回先前的研究 | 在已授权的工作区按主题或完整引用查找，核对来源、适用条件和回执 | [个人研究资产](docs/OWNER_ASSETS.md) |
| 比较同一文件的多个版本 | 按路径、来源提交或 SHA-256 筛选。条件不足时保留候选，指定两版后再比较 | [版本查回与对比](ecosystem/README.md#多版本查回) |
| 换机后确认原件是否齐全 | 分别核对索引、Git 对象和已提供的发布附件，列出缺项 | [离线核验](ecosystem/README.md#离线核验原件是否齐全) |
| 比较换机前后的原件 | 按版本区分恢复、失配、附件未核验和索引增减。仅凭两份报告也能离线对照 | [原件核验对照](ecosystem/README.md#对照两次原件核验) |
| 接手中断的工作单 | 在原执行节点查任务状态、尝试和回执，先确认已完成的步骤 | [工作单交接](integrations/codex/README.md#独立接手工作单) |

**数据存放在哪里？** 公开仓库提供代码、项目目录和脱敏案例。个人研究记录按授权保存在本地或所有者的私库。[OEAL 索引](ecosystem/README.md#在新机器上查回-oeal)只保存引用和校验信息，原件仍在来源项目或发布页。恢复索引不会复制原件，也不会迁移正在执行的工作单。

<details>
<summary>根据手头的资料接手一张工作单</summary>

- 只记得研究主题时，在原节点[查询未结工作单](integrations/codex/README.md#只记得研究主题)，核对候选和断点许可。
- 保留了完整提交回复时，用[原始凭证查回领取状态](integrations/codex/README.md#发起宿主关闭后只有提交回复)。结果未知时先核实，避免重复提交。
- 已有单号时，[查看执行时间线](ecosystem/README.md#查看一张单的执行链)，逐次核对尝试、断点和回执。
- 只有 QuantOs 报告时，按[报告位置找回调用](docs/QUANTOS.md#换会话后没有调用键)。

</details>

## 验证与开发

从本仓库根目录运行公开的合成测试。需要 Git 和 Python 3.10+，测试使用临时目录，无需私有资料或模型服务。

```sh
python3 -B -S -m unittest -v ecosystem.tests.portable_study
```

已验证全新 Codex CLI 会话查回原件、保留版本歧义，以及同一台机器上 Windows 与 WSL 的独立复核。**第二台物理机的完整接续仍待验证。** 详见[验收记录](docs/ACCEPTANCE.md)和[完整测试说明](ecosystem/README.md#稳定接口与测试)。

## 文档导航

- **项目设计** · [V2.0 宪法](CONSTITUTION.md) · [项目章程](docs/PROJECT_CHARTER.md) · [项目目录](docs/ECOSYSTEM.md) · [系统架构](docs/ARCHITECTURE.md) · [接口契约](ecosystem/contracts/README.md) · [架构决策](docs/decisions/README.md)
- **研究案例** · [电流环设计](docs/OEAL_B1.md) · [PWM 稳态分析](docs/PWM_PERIODIC.md) · [回测成本拆分](docs/QUANTOS.md#成本能解释全部差距吗) · [媒体归档](docs/MEDIA_ARCHIVE.md)
- **运行与恢复** · [公开 PWM 接续试验](docs/PORTABLE_PWM.md) · [本机备份与恢复](docs/LOCAL_RECOVERY.md) · [变更记录](CHANGELOG.md)

### 个人策略与反馈应用

同一仓库还包含一个独立应用，用于制定计划、记录行动和复盘结果。Web 版使用 Flutter 与个人网关，Android 版保留独立的数据存储和验收流程。[启动应用](docs/STRATEGY_APP.md) · [Web 验证状态](docs/WEB_STATUS.md) · [应用与 POS 的边界](docs/DOMAIN_APPLICATIONS.md)
