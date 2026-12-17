# 决策记录

这里保存对项目范围、产品原则、需求和架构有长期影响的决策。

状态：proposed / accepted / superseded / rejected。

每份记录至少包括背景、决定、理由、影响、未解决问题和日期。后续决策可以supersede或narrow旧决策，但不删除历史。

- [0001 — 需求先于技术](0001-requirements-before-technology.md)
- [0002 — MVP采用最小分析与完整闭环](0002-minimal-analysis-complete-loop.md)：其完整反馈闭环继续有效；App内分析解释被0015取代
- [0003 — 本地权威的加密混合架构](0003-local-authoritative-encrypted-hybrid.md)：本地权威原则保留；Relay和多设备延期
- [0004 — Android 先行的 Flutter + Dart 架构](0004-android-first-flutter-dart.md) 保留设备方向
- [0005 — v1离线恢复包与可信设备迁移](0005-v1-recovery-strategy.md)：恢复协议保留为后续设计资产
- [0012 — 真实同步envelope合同](0012-sync-envelope-format.md)：同步延期
- [0013 — 持久化层合同](0013-persistence-layer-contract.md)
- [0014 — 持久化错误边界](0014-persistence-error-boundary.md)
- [0015 — Android 权威数据与外部 Agent 策略闭环](0015-external-agent-strategy-loop.md)
- [0016 — Agent 接入与 Web 闭环优先](0016-agent-access-and-web-loop-first.md)
- [0017 — Android 逐次确认的 API 直连](0017-android-direct-agent-api.md)
- [0017 — 自动 Agent 接入与本机 Web 闭环](0017-automatic-agent-local-web.md)
- [0018 — Web 产品优先](0018-web-product-first.md)
- [0019 — Web 验证范围](0019-web-validation-only.md)
- [0020 — 按用户意图选择能力，分开记录和推理](0020-intent-and-agent-boundaries.md) 收窄 Web 自动触发条件
- [B2-02 — 受控本地来源入口](B2-02-controlled-source-entry.md)
- [0021 — 以离线证据复用验证公共层](0021-ecosystem.md)
- [0022 — 以 POS Assets 私库作为唯一研究资产仓](0022-owner-assets.md)
