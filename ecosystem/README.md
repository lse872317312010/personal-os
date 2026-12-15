# 在总控工作区复用研究

在仓库根目录运行。CLI 使用 Python 3.10+、SQLite、Git 和 jsonschema。实际仿真还需要 OEAL 的 NumPy 依赖。可在虚拟环境内运行下列命令，Windows 可用 `python pos` 代替 `./pos`。

```sh
python3 -m pip install -r ecosystem/requirements.txt 'numpy>=1.26,<3'
./pos intent
./pos projects --limit 10 --offset 0
./pos capabilities --query pulse
./pos assets --query PWM
./pos status
```

默认索引在仓库根的 `.pos/`，已忽略。长期使用可在启动前将 POS_HOME 指向自己管理的本地专用目录。POSIX 要求所有者独占目录，Windows 需本地用户 ACL。单用户边界，不加密，不开放网络服务。不要存入凭据、私信、公司或客户数据，也不要把该目录同步到其他授权域。已有公开目录不依赖私有项目。

## 从离线材料建立一次可追溯仿真

将 ARCHIVE 设为已经授权的离线证据 Git 仓库，OEAL 设为本地工程仓库，SAMPLE 为其中符合下文格式的教学时序样本 ID。先在来源项目检查暂停和授权，再用其离线校验器验证本地记录。本适配器只读当前提交的 Git 对象，忽略未提交修改，不启动采集、登录、联网回退或发布。

```sh
(cd "$ARCHIVE" && python3 tests/quality/check_evidence.py)
python3 integrations/local_catalog.py --archive "$ARCHIVE"
./pos assets --query PWM
./pos --timeout 30 study --source "$ARCHIVE" --project "$(basename "$ARCHIVE")" \
  --sample "$SAMPLE" --oeal "$OEAL" --key research-001
```

目录初始化只在第一次执行。已有 private.json 时拒绝覆盖。可按 [Project 契约](contracts/project.v1.json) 审查后补充本地数组，项目 ID 和提交须与命令匹配。来源和 OEAL 都需已有 Git 对象，缺失时显式停止。

* 读取 data/evidence.jsonl 的两个 verified_local 帧点，要求同源、周期相同、占空比不同。校验时间、归档 OCR、原媒体摘要及占空比。适配范围只覆盖这种已知格式，不自动下载文件，也不重做 OCR。
* 采用 OEAL 0fa22bb 的 examples/pmsm_step.json 和模型模块。执行前验证四个文件的 Git 路径和 SHA-256，仅在临时导入路径加载固定代码。使用原 simulate 分段衔接，保存完整轨迹。输入中的 1 V 为实验假设。
* 结果包含 asset、source、receipt 和 check。使用新进程查询，REF 为完整 id@version，RID 为回执 ID。

```sh
./pos --read-only assets --query PWM
./pos --read-only show "$REF"
./pos --read-only trace "$REF"
./pos --read-only verify "$REF"
./pos --read-only receipt "$RID"
./pos --read-only payload "$REF"
```

verify 从本地投影独立重算，检查摘要和每个采样，不读取原模型或重新运行仿真。再次验证原始材料时使用新幂等键重新执行 study。原始材料版本变化须另行登记。完整 JSON 产物通过 payload 显式读取。不同条件不应复用同一结论。

## 登记其他成果

`./pos register asset FILE --key KEY` 和 `./pos register receipt FILE --key KEY` 接收[契约](contracts/README.md)限定的单个 JSON 对象。外部资产只接受 candidate，外部回执不允许自称验收通过。不会读取 location 对应的文件或 URL。已有后续版本时增补依赖关系，不覆盖旧版。

接单领域只支持公开样例的受限登记。在 8210b6a 的独立项目上执行以下操作，PIPELINE 为该目录，OUT 为本地私有临时目录的绝对路径。这里校验演示输出字段，无法仅凭输入 JSON 证明命令真正运行过。

```sh
(cd "$PIPELINE" && python3 -m pipeline plan examples/order.json --json > "$OUT/plan.json" &&
 python3 -m pipeline verify examples/order.json examples/evidence.demo.json --json > "$OUT/review.json")
python3 integrations/pipeline_demo.py "$OUT/plan.json" "$OUT/review.json" --key demo-001
./pos receipts --query pipeline
```

## 一次性核验工作单

```sh
./pos submit "$REF" --key handoff-001 --priority 2 --seconds 10
./pos control pause "$JOB" --key pause-001
./pos control resume "$JOB" --key resume-001
./pos worker
./pos task "$JOB"
```

JOB 取自 persisted=true 的 id。重复提交返回原提交凭证，当前状态查 task。worker 仅领取一个排队任务，无常驻服务。只能核验本地已验证的固定输入，任务按优先级再按提交顺序处理。每次尝试保存输入摘要、代次和回执。seconds 为执行后核对的时限，不是进程硬限额。worker 命令成功表示返回状态，仍须检查 state 和回执。

排队时可以 pause、resume、cancel。failed 后人工 retry。进程丢失不自动重发，确认中断后以 reconcile 标记 unknown，核对结果后才可 recheck 同一纯读取任务或 cancel。迟到尝试不能覆盖新状态。没有运行中抢占、跨机租约或资源释放保证。

## 稳定接口与测试

命令返回 pos.cli/1 单个 JSON 对象。成功取 data；错误检查 code 和 error。0 成功，2 参数或契约错误，3 引用不存在，4 冲突、权限或完整性拒绝，5 文件、数据库、工具或超时失败。列表支持 query、limit（1–100）与 offset。全局 --timeout 单位为秒，作用于每次工具和数据库锁等待。--read-only 要求已有索引。写入使用全局幂等键，相同请求返回原结果，不同请求冲突。键不能包含机密。SQLite 在提交成功后才回传结果。

```sh
OEAL_ROOT="$OEAL" python3 -m unittest discover -s ecosystem/tests -v
bash tool/check_contracts.sh
npm --prefix services/agent_gateway test
```

不指定 OEAL_ROOT 会跳过模型集成测试。CI 仅用合成时序和已审查的真实模型。原生验收见[宿主说明](../integrations/codex/README.md)。
