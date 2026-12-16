# 在干净工作区接续公开 PWM 核验

只用于两组固定的[公开合成数据](../ecosystem/tests/synthetic_5ms_linux.json)。目标是让提交端和两个执行端可以先后退出，每端只依赖当前代码、Python 3.10+ 和一个独立保存的 POS 任务目录。每次由人明确发起，单独核验一组。可在没有模型服务、领域源码、第三方 Python 包及本机 POS_HOME 的工作区运行。

旧的 `job-…` 工作单仍固定在原节点。不要把旧单、SQLite、实验副本或快照放进这个目录。查旧单遵循[原节点接手规则](../integrations/codex/README.md#独立接手工作单)。普通研究复核可直接走[已有实验](../ecosystem/README.md#已有实验的只读复用)，无需建立可接续的工作。

## 只负责接手

须由所有者指定同一份可信、唯一且保留完整历史的目录 `STORE`。本地目录方式只用于同一台机器的本地文件系统。原工作区可以消失，目录本身必须保留。不要把副本作为新权威，不要同时运行两个同步副本。

1. 只获准查看时只用只读命令。只有目录、忘记单号时先查 `list`。已有单号直接查 `status`。多个候选先确认用户指定哪张，不能按先后顺序代选。若保留了任何一次回复的 `head`，在 status 后附加 `--contains "$PRIOR"`，核对它确实属于该条历史。相同单号不能证明两份记录相同。
2. 只有 `state=queued` 或 `state=paused` 且已明确授权这张单下一步时，才将刚核对的完整 `head` 作为 `EXPECTED`，运行一次 step。确认是所需的公开样本、受支持的设备和本次操作范围。该参数仅防止状态变化后误领。它没有授权作用。
3. 重新查状态核对回执。命令失联、返回错误或响应不完整时也只查，不能凭未收到回复重发。若已领取但无结果，只报告未知。不要尝试释放旧领取、覆盖记录或复制目录重跑。

```sh
python3 -B -S pos --read-only portable --store "$STORE" list
python3 -B -S pos --read-only portable --store "$STORE" status "$JOB"
```

以下两条是获准继续**一步**时的执行和只读复核。

```sh
python3 -B -S pos portable --store "$STORE" step "$JOB" --expect "$EXPECTED"
python3 -B -S pos --read-only portable --store "$STORE" status "$JOB" --contains "$EXPECTED"
```

| 查到的 state | 已知结果与限制 |
|---|---|
| queued | 已提交，尚未领取。仅生成计划不算提交 |
| claimed | 这一步已有人领取。进程可能在计算、已消失或未拿到领取确认。result_unknown 为 true，receipt 为空，较早回执仍在 receipts |
| paused | 第一组通过，整体 pending。一次新的获准 step 只核第二组 |
| completed | 必须两组回执和摘要均匹配，最后一份回执 execution 为 completed、verification 为 passed。范围仅为仿真 |
| failed | 读本次 failure。核验不符为 verification，超出计算预算或时钟异常为 budget。后者的专业结论仍未知 |
| cancelled | 已取消，保留早先已完成的步骤和回执，不能继续 |

每份回复都指向特定版本。查看 progress、attempts、cases、receipts 和最后的 head。查询只核对已登记记录与固定参考，未重新计算轨迹，也不能确认当前进程是否存活。worker 是每次操作新生成的匿名随机标识，worker_present 留空。默认每页 50 个单号，more 为真时用 --limit 和 --offset 继续，翻页时可能已有新单。

## 仅新建合成试验

先选一个独立于检出的专用空目录。POSIX 由本人独占，权限 0700，须支持本地硬链接。Windows 需所有者确认目录访问权限，使用支持同目录无覆盖重命名的本地文件系统。禁止指向真实工作目录、自动同步盘或会被两个写端各自复制的路径。以下第一条不打开目录，返回拟提交的 task.id 与 persisted=false。先单独留存这个 ID 为 JOB。仅获明确提交授权时才运行第二条。

```sh
python3 -B -S pos --read-only portable plan
python3 -B -S pos portable --store "$STORE" submit "$JOB"
```

成功须收到 persisted=true、task.migration=Portable、state=queued 和完整 submitted_head。若已提交但丢失回复，按留存的单号查询原目录。仅获明确取消授权且尚未领取下一步时，可用已核对的当前版本执行 `python3 -B -S pos portable --store "$STORE" cancel "$JOB" --expect "$EXPECTED"`。取消和领取竞争同一位置。

## 记录与证据

按[权威状态分工](ARCHITECTURE.md)，此项在 POS 内验证一份独立的本地事务记录。原节点队列无法安全地搬到新目录，普通实验投影也没有领取状态。因此只对新建的公开试验单使用追加文件。每张试验单仅有一个权威目录，不同时写入 SQLite。验证器、公开数值和标准回执沿用已有实现。

* 固定 5 ms 首周期，视频取帧 2 s、7 s，分别为 40% 和 80% 占空比，d 轴先 1 V 后 0 V、全零初态、q 轴与负载为零。每组 501 点，由[既有解析验证器](../ecosystem/verification.py)逐点核对。两组误差均须不超过 10⁻⁸ A，跨平台最大误差摘要的舍入差限 10⁻¹⁴ A。没有重新执行 OEAL、OCR 或硬件实验。
* 工作单以 pos.portable-pwm/1 记录，固定样本摘要、原实验版本和回执、零付费预算与核验版本。每步前台计算限 30 秒，计时不含文件访问与回复传输。超出预算拒绝签发通过回执。没有常驻进程、定时接单、超时接管或对外传输。
* 每份记录为以换行结尾的规范 JSON，最多 4,096 字节。单号格式为 pwm- 加 32 位小写十六进制。文件名由单号、序号和 json 后缀以点相连。正常历史依次是提交、领取一、结果一、领取二、结果二。每一条引用上一条原始字节的 SHA-256，head 是本条摘要。第一条还绑定一次随机实例。结果包含 pos.receipt/1。取消或失败终止历史。
* 只有当前进程独占创建领取记录且读回确认成功，才进入计算。两个执行者争同一位置时只有一个能创建。已存在的位置不覆盖。遇到未知领取时不会重派。每次查询核对完整前缀、尝试编号、回执及引用，额外保留的旧摘要可发现缺失后缀或同号错库。摘要不能认证作者，无法防止能改写整个目录的管理者伪造、回滚或复制出第二个写端。
* 目录不可用时停止，不能靠空目录证明原单不存在。若不再需要此试验，停止调用并保留目录，原索引和旧 CLI 不受影响。跨机器的唯一领取和云电脑回收仍需在单独获准、支持条件写入的独立存储上验收。见[已测范围](ACCEPTANCE.md#脱离原工作区的公开核验)。
