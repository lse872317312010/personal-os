# Android 模拟器回执的本地复核

需要判断某一版脚本是否已有 Android 框架证据时，用下列命令定位候选。先看 index、有无下一页和适用条件。已有引用可以离线读取，无需设备和构建环境。

```sh
./pos --read-only discover --query android-automation
./pos --read-only payload "$REF"
./pos --read-only receipt "$RID"
```

当前仅支持 [cc30d3e 的公开预发布包](https://github.com/lse872317312010/android-automation/releases/tag/milestone-cc30d3e56fe20170c1819104fe9e8e40d9edcd39)。ANDROID 指向包含该提交及所需对象的本地 Git 仓库，RELEASE 指向只含该包六个附件的目录。可选的 XML 是[这次框架检查](https://github.com/lse872317312010/android-automation/actions/runs/48978862437)中 android-framework-contract 附件内的原始 JUnit XML。工作流附件有保留期。缺少 XML 时只能查阅或复核发布包本身。

```sh
# Python 3.11+ 和 POS 契约依赖。没有 --key 时不创建索引
python3 integrations/android_release.py --project "$ANDROID" --release "$RELEASE"
# 同时用原项目工具从 XML 重建回执，保存一份本地候选
python3 integrations/android_release.py --project "$ANDROID" --release "$RELEASE" \
  --junit "$XML" --key framework-001
```

1. 附件、脚本和原项目两个校验器均固定 SHA-256。只使用已核对的临时副本，约需 50 MiB。临时目录外不写入项目或附件。不会联网、安装或运行 APK、调用脚本和设备。
2. 原项目校验器核对清单、提交、框架回执、独立脚本和 APK 内脚本。给定 XML 时还要按原生规则复核每项测试，将重建回执与发布回执比较，允许 Windows 文本换行。无法读取或核验失败时停止，不会静默略过 XML。
3. 返回的 asset 为本地引用 REF，receipt 为本次对账 RID。索引中只保存摘要、公开框架回执和适用条件。payload 中存在 junit 才表示用 XML 重建过。两种证据覆盖不同，对应不同版本，须使用不同的幂等键。重复请求仍重新核对输入。
4. 框架回执的 passed 只说明 partial_T3_framework。POS 记录保持 candidate、sample 和 pending。签名需要独立检查。禁止用它判定设备在线、生产适配器可用、获得设备权限、允许点击或完成应用任务。真机仍按[原项目验收](https://github.com/lse872317312010/android-automation/blob/cc30d3e56fe20170c1819104fe9e8e40d9edcd39/evidence/README.md)处理，未导入旧应用的行动或结果。

复测可设置 ANDROID_AUTOMATION_ROOT、ANDROID_MILESTONE、ANDROID_JUNIT 三个本地路径，再运行 `python3 -m unittest ecosystem.tests.test_android_release -v`。缺少材料时跳过原生复核，其他测试只用合成数据。
