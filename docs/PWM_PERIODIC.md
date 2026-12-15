# 周期末采样能代表整个周期吗

在已核验的零速 d 轴实验中，后置脉冲的首周期末值更大。若把同一波形重复很多次，稳态时这个排序仍能在周期边界看到。前置与后置脉冲的形状相同、相位不同，完整周期的均值、有效值和峰峰纹波相同。恒定平均电压能保留均值，不能保留脉冲的纹波和有效值。

结论限于下面的模型和假设。真实负载、开关、轴耦合和控制器可能改变结论。不能据此推断真实损耗、温升或选择设备参数。

## 直接用已有实验

```sh
# 原本地索引
python3 integrations/oeal_periodic.py --ref "$REF" --receipt "$RID"
# 获准的单实验 Git 副本，没有本地索引或第三方 Python 包也能运行
python3 -B -S integrations/oeal_periodic.py --from-git "$STORE" --commit "$COMMIT" \
  --ref "$REF" --receipt "$RID"
# 仅当用户明确要求读取自己的私有 PWM 实验时使用，需要已授权的 gh
python3 -B -S integrations/oeal_periodic.py --from-github --query PWM
# 只有已授权的单个文件和独立留存的校验信息
python3 -B -S integrations/oeal_periodic.py --from-stdin "$SHA256" \
  --ref "$REF" --receipt "$RID" < "$FILE"
```

只选一种来源。原记录需通过[单周期复核](../ecosystem/README.md#已有实验的只读复用)，包括回执关联、数值、来源及假设。多份候选时按提交、完整内容引用 REF 和原始执行回执 RID 选择。一个版本可由多次运行得出。要求精确复现时三项一起固定。GitHub 路径也支持相同的固定参数。私有副本没有执行者签名，不会认证来源身份。

单文件计算只依赖 Python 3.10+ 标准库。按[文件核对规则](../ecosystem/README.md#已有实验的只读复用)提供独立留存的 SHA-256 及完整引用。提交为空，不能据此确认文件所在的仓库或原执行者。只输出推导结果，不接受 `--key`。

本地索引和 Git 来源默认只读。要把结论保存在自己的本地索引，使用装有契约依赖的解释器，去掉 `-S` 并增加 `--key 新键`。registration 返回候选引用、依赖和此次计算回执。Git 副本只在本地关联既有的摘要格式，不会向 Git 写入。后续可用 `./pos --read-only trace 新引用` 与 `./pos --read-only payload 新引用` 查看来源和结果。回执 pending，不提升原资产的可信度。

| analysis.cases 中的字段 | 在同一帧的含义 |
|---|---|
| first_front_end_a | 直接复用原仿真的首周期末值 |
| front_end_a、back_end_a | 前置与后置脉冲的稳态周期末采样。分别是谷值与峰值 |
| common_mean_a | 两种脉冲和恒定电压组的整周期均值 |
| pulse_peak_to_peak_a、pulse_rms_a | 两种脉冲共有的峰峰纹波和有效值 |
| constant_end_a、constant_rms_a、constant_peak_to_peak_a | 恒定电压组的末值、有效值和峰峰纹波 |
| rms_above_constant_pct | 脉冲有效值相对恒定组的增幅，分母为恒定组有效值 |

## 方法与验证

使用 OEAL 固定模型的零速特例，R = 0.3 Ω，L = 0.8 mH。q 轴电压、电流及负载为零。高电平 U = 1 V、低电平 0 V 均为研究假设。T 是周期秒数，D 是占空比，h = DT。恒定组输入 DU。归档为时序证据，未提供实机电流。

以 x₁ 表示原零初态前置脉冲的首周期末值，重复映射为 xₙ₊₁ = exp(−RT/L) xₙ + x₁。用不动点求周期极限，按末值、积分与能量三方面核对。

```text
谷值 = x₁ / (1 − exp(−RT/L))
峰值 = 谷值 exp(−Rh/L) + (U/R) (1 − exp(−Rh/L))
谷值 = 峰值 exp(−R(T−h)/L)
整周期均值 = DU/R
稳态脉冲有效值² = (D U² − U L (峰值 − 谷值) / T) / R²
```

最后一式来自一个周期内储能变化为零，R∫i²dt = U∫高电平 i dt。常值组的有效值等于均值。跨越不同初态、波形、幅值或模型时不要复用这些结论。

[独立测试](../ecosystem/tests/test_periodic.py)以两段指数响应分别积分 i 和 i²，覆盖当前允许的全部整数毫秒和整百分比组合。另在[实验检查](ACCEPTANCE.md#整周期与边界采样)中按原模型逐点仿真对照。日常复用无需再次启动仿真。
