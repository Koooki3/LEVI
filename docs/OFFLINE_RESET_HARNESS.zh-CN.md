# 离线复位与重新抓取 harness

[English](OFFLINE_RESET_HARNESS.md)

入口位于现有 `/marvel_workstation` 的 Autonomy 步骤，名称为**离线复位演练**。
卡片在运行卡片的下面，开始按钮直接可见，前面没有折叠开关；加载时只读取离线目录（一次 GET），点击之前不写入任何东西。它使用独立 API 和固定 fake 执行器；现有真机操作
和停止区继续保留。修改或构建此分支不会自动部署到运行中的工作站。

## 实际执行的流程

演练从上一任务的合成终态出发：

1. 观察并绑定场景、对象与观测序号。
2. 按 seed 在合成场景区域内随机选择放置目标。
3. 确认空爪证据后请求张开，用新测量确认张开；接近经过验证的抓取位，确认到位后才闭合。
   抬起后同时检查测量夹爪状态和物体随动证据。
4. 清除旧策略动作块，更新 epoch，取得新观测。
5. 持物证据与任务匹配后，交给对应复位策略。
6. 放到随机目标、释放，再用新观测确认落点、开爪和物夹分离。

不能先把物体移到目标再开始抓取，也不能把命令返回成功等同于已经放好。
`holding` 保存交接前的持物证据，`final_observation` 保存释放后的终态证据。
缺失、过期、串 run 或串 epoch 的证据会阻断流程。最多抓取两次，持物未知立即停止。
停止在技能之间生效；它不是物理急停，也不会让真机回 Home。交接不调用 `env.reset()`。

观测和技能提议准备完成后、派发每个技能前，还会再次检查停止请求。在准备开爪、接近、
闭爪、抬升或释放期间收到停止请求，该技能不会启动。这种协作式检查不能中断已经开始的技能。

张开和闭合分别需要测量证据，未充分张开不等于已经闭合。合成适配器以归一化开度
`>=0.9` 表示张开、`<=0.3` 表示闭合；中间开度不能请求抬升。这些只是离线场景阈值，
不是真机审核过的限值。张开与闭合证据同时为真会被拒绝。持物证明保存前后两次采集时间；
交接绑定最后一次证明的序号和采集时间，要求证明序号、时间递增，且两次采集均处于现有
100 ms 观测时效窗口。即使交接的新观测新鲜，缺失时间或已经过期的持物证明也不能通过。

## 模型接口和当前能力边界

`Planner.propose(skill, target)` 返回类型明确的 `SkillProposal`，限定已知技能和目标。
当前提供方是 **scripted**，尚未调用大模型。后续可让 LLM 通过此接口提出技能计划，
但不能直接执行代码、裸关节动作或未校验坐标。

网页场景卡的观测、动作与策略都是合成的；没有接入相机、几何可达性求解、
接触物理或真机适配器。“不可达”是故障注入。打开历史记录是在网页重看证据，不会重放
硬件命令。外部模型调用次数确为 0；token 数未知，记录为 `null`，不虚构为 0。

所有结果始终标明 `execution_mode="offline"`、`adapter="fake"`、
`physical_execution=false`、`handoff.physical_allowed=false`。
离线交接通过不会解锁真机，也没有往原 AERI dispatcher 增加真实复位模式。

### 真实 reset 策略的录制观测对照

新增 `scripts/offline_reset_policy.py` 作为独立离线入口。它用 checkpoint 配套源码快照和
原始转换加载本地 `reset_r1_step20000`，固定 `(10,32)` 噪声推理。输入是事先提取的
双 RGB 和状态 NPZ，不连接实时相机或策略服务。推理需提供 `--samples`、`--checkpoint`、
`--openpi-root`、`--tokenizer` 与新 `--output` 目录。不改权重、不下载、不下发动作。
模型的夹爪输入保持原训练所用命令状态，实测开度单列为诊断数据。

`levi.automatic.policy_replay` 每条原始回合选首次闭爪前、首次闭爪、闭爪后八行三个观测，
使用 CSV 时间而不是按 FPS 推算墙钟。两条历史 reset 指令不在 checkpoint 的训练指令表，
因此明确标为未见指令。历史动作块和采样噪声未保存，新推理不能称为精确重放当时输出。

`regrasp_gate.advance_regrasp` 与合成流程使用同一套类型化阶段检查，只请求独立技能，
不会顺带放行未经验证的模型位姿。录制数据缺少独立空爪、抓取几何或持物证据时返回
unknown 并拒绝执行。这不代表抓取成功率提高；更改动作后继续读原录像也不构成闭环。
`GateObservation` 的可选 `closed_measured` 放在 `source` 后，保留原位置参数兼容，
缺省为未知。闭爪命令或 `open_measured=false` 都不能提供闭合或持物证明。
harness 的阈值是合成值（张开 ≥ 0.9、闭合 ≤ 0.3），只适用于 `synthetic_measurement`；真机夹爪用
[实测持物事实](AUTOMATIC_PIPELINE.zh-CN.md#实测持物事实leviautomaticholdingpy)里按物体登记的持物带，
其来源为 `verified_measurement`。

## 逐项证据与完整缓存审计

`FactEvidence` 为每项三态判断绑定目标物体、观测／帧标识、采集时间、策略 epoch、来源和
provenance 引用。几何和持物证据还要求状态机、观测、事实中的当前标定版本一致。
这些字段记录提供方的声明，不认证提供方，也不独立证明感知正确；
`independently_verified` 始终为 false。

| 判断 | 要求的提供方方法 |
| --- | --- |
| `empty_verified` | `scene_empty_verifier` |
| `open_measured`、`closed_measured` | `gripper_measurement` |
| `approach_verified`、`at_grasp_pose` | `calibrated_geometry_verifier` |
| `holding_verified` | `object_following_verifier` |

`recorded_measurement` 来源的裸布尔值保持未知；旧合成布尔值只作为明确标记的 fixture；`verified_measurement` 的裸布尔值（持物事实的生产契约，`evidence_kind="verified_measurement_booleans"`）照旧通过，报告仍写明 `independently_verified=false`。
缺失、过期、未来、重复、矛盾或串到其他对象的事实会拒绝整个证据包，新观测不能刷新旧事实。
开度或闭爪命令不构成物体随动证据。即使证据包一致，也只请求离线技能，不放行真机或原始模型动作。

正式报告命令现在检查已保存动作块的每一行。`--cached-audit` 额外为每个动作块运行十二种
明确标为合成的证据序列，替代此前归档目录中的临时审计脚本。完整录制检查保存在
`rows[].recorded.decisions`；`rows[].gate` 保留为首行兼容摘要。每行动作独立对照同一个
已保存观测，并不是执行动作后获得的新观测序列。合成检查验证软件行为，不是抓取成功。

```bash
python scripts/render_reset_policy_report.py \
  --predictions /saved/inference/reports/predictions.json \
  --samples /saved/inputs/samples.json \
  --cached-audit --output /new/review
```

历史 `sample.prompt_in_training` 来自录制时服务的指令表；
`record.prompt_seen_in_training` 来自本次所评估 checkpoint 的指令表。报告分别保留两者，
并使用与推理相同的 `normalized_prompt` 从 `runtime.trained_prompts` 重新核对后者。
原句与有效指令分别绑定，两份指令表的 membership 可以合理地不同。缺失或非法的
checkpoint 指令表、伪造的 membership 标记会拒绝生成报告。

命令要求样本 × seed 完整覆盖、checkpoint／指令身份一致、输入哈希匹配，并保留原始输出。
不新增模型调用，`success_rate` 为 null。归档曾被主动搬迁时，可显式加入 `--relocated-inputs`，
按旧清单相对路径在新的 samples 目录中定位 NPZ；仍检查全部哈希，不重写旧来源元数据。

### 读取原始测量并导入审核声明

报告命令加 `--recorded-measurements` 后，会实际读取原始 `source/gripper_state.csv`，
读取前后检查保存的哈希，并核对连续帧号、选定行、时间和实测宽度。缺失或变化的 CSV
会被拒绝，只有归档 NPZ 不足以替代。开度比例和相机映射原样保留，不引入未经验证的
真机阈值；张开、闭合、空爪、几何与持物分类缺证据时仍为未知。

可选 `--recorded-evidence /new/evidence.json` 同时启用该模式。严格格式为
`levi.reset_policy.recorded_evidence.v1`，其 `entries` 中每项有
`context`（由 `recorded_evidence.context_for_sample(sample)` 构造）和 `facts`。
每项事实包括 `fact`、布尔或 null 的 `value`、规定的 `method` 及
`proof: {path, sha256}`。证明文件必须使用侧文件目录内的规范相对路径。
导入核对完整样本、NPZ、目标、观测／帧、逻辑采集时间、epoch 和既有标定；未知字段、
重复项、路径逃逸和证明字节变化都会被拒绝。外部分类声明要求样本显式给出目标身份；
缺目标时只为原始测量保留明确标记的样本别名，不把它当作物体身份。几何／持物声明
还要求样本已有标定上下文。

这些仍是**未经独立验证的外部声明**：哈希只绑定读取了哪些字节，不证明内容或作者真实。
该适配器不调用相机、感知验证器、控制器或模型。每行动作仍独立使用同一保存观测；
离线技能请求不会授权真机或模型动作。默认旧报告保持兼容。

## 自选录制片段与帧

省略选择清单时仍使用原两任务、每任务五片段及三个闭爪相关时间点。可选严格清单支持同一
`reset_r1_pi05`／`reset_r1_step20000` 录制格式的其他任务：

```json
{
  "schema": "levi.reset_policy.selection.v1",
  "episodes": [
    {"path": "task_name/demo_0017", "frames": [1, 3, 12]},
    {"path": "another_task/demo_0002", "frames": [7]}
  ]
}
```

```bash
python scripts/offline_reset_policy.py --prepare-only \
  --source-root /approved/recordings --selection-manifest /approved/selection.json \
  --output /new/prepared-inputs
```

路径相对源目录，帧号从 1 开始。路径穿越、越界软链接、重复片段／帧、非法选择、缺输入和
CSV 时钟错位都会被拒绝。显式选择也支持没有闭爪事件的短片段，阶段为 `selected_frame`。
保留原指令和基于命令的模型状态。覆盖统计只描述所选录制；seen／unseen 依据保存的 server
metadata，不是本次重新检查 checkpoint。输入变化时不会发布最终 `samples.json`；失败目录
可能保留部分派生文件，不能当作完整输入集使用。

## 不启动网页即可运行

在此 checkout 中使用已有 Python 环境：

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python -B -m levi.automatic.offline_report \
  --workspace ./lab/offline-reset-check --seed 42
```

七个场景包括正常随机复位、第一次空抓后重试、持物未知、旧观测、策略不匹配、不可达与停止。
报告同时检查预期成功和预期拒绝，写入指定 workspace 的 `reset-harness-report.json`，
并保留每条运行记录。同一 workspace 重复相同请求会返回旧结果；验证新代码版本应换新目录。
不需要服务器、GPU 或权重；共享机器人主机仍遵守其资源和 CPU 使用规则。

### Fake 正向／复位角色往返

仅 Python 的 `run_scenario(..., role_contract=True)` 额外贯通
forward → re-grasp → reset → forward，并绑定 fake profile/job、策略身份、
checkpoint 引用和指令。切换要求新观测、递增 epoch 和清除旧动作块；派发准备完成后
再次检查停止。`fake://` 引用不会读取权重。常规矩阵报告增加独立禁网子进程生成的
`fake_roles`，同时保存预期完成与拒绝检查；角色检查失败会保留在报告中。

原有七个网页场景和请求格式保持不变。fake forward 派发只验证身份，不模拟正向任务
物理过程；这不代表真实策略切换，也不启用工作站 `reset_policy=true`。

## 连续录制与生产代码契约检查

`scripts/offline_reset_contract.py` 是查看连续测量与生产切换契约的新入口，
取代该用途下的模拟角色报告；原有网页七种模拟演练保留。它读取完整 CSV／视频序列，
保留录制时钟断点，将选中的模型输入绑定到原始行和解码图像像素。命令、实测夹爪开度
与 checkpoint 提议分别记录。缺失的目标身份、标定、采集时间戳和抓取分类事实保持未知；
外部复核声明仅与文件绑定，并未经过真实性认证。新技能请求没有执行凭据时，后续阶段反馈
暂停，原录制后续帧不能视作新动作的反馈。

```sh
python scripts/offline_reset_contract.py \
  --samples /path/to/prepared/samples.json \
  --predictions /path/to/completed/reports/predictions.json \
  --output /path/to/new-review \
  --contracts --review-id recorded-reset-contract \
  --publish-workspace /path/to/isolated-workspace
```

该命令不调用模型。预测须来自已经完成的离线推理，满足完整样本／seed 覆盖和输入哈希绑定。
输出与发布目录必须与原始录制分离，已有报告不覆盖。`sequence.json` 保存完整测量与选定
提议审计；`contracts.json` 保存注入契约运行；`review.json` 是 Autonomy 卡片读取的有界摘要；
`index.html` 可直接查看。worker 失败时保留失败回执，不发布成功摘要。

`--contracts` 在禁用网络的子进程中执行真实 `PolicySwitcher`、`SwitchingPolicy`、
桥接 `Policy` 和 `Orchestrator`，其 profile、job、观测、动作和 I/O 都是明确的合成输入。
先在 Home 准备服务而不获取执行令牌，独立 re-grasp 后清除旧块并核验新鲜持物交接；
下一 epoch 由现有 orchestrator 分配。停止、过期持物、身份／epoch 错配和服务丢失仍拒绝；
acquire 时重查已准备角色，推理返回后再检查动作块是否可接收。这是软件契约验证，
尚未接入生产 re-grasp 提供方，也不证明真实抓持，不启用 `reset_policy=true`。

Autonomy 离线卡片展开后才读取已保存报告，显示录制帧数、时钟断点、原命令变化、未知事实、
软件检查和已保存推理耗时。读取不能启动策略、读取任意路径或授予真机执行权限。
模拟 fixture 保留明确标签。JSON schema 校验不是真实性认证，报告应由可信本地程序生成。

## API 与运行恢复

新增只读 `GET /reviews` 和 `GET /reviews/{review_id}`：返回有界摘要与损坏条目问题；固定目录为
`$LEVI_WORKSPACE/offline-reset-harness/reviews/<review_id>/review.json`，不接受任意路径。
所有 GET 路由（含 `/reviews`）是有意开放的只读面：与已有的运行状态一样不设身份守卫、不改任何数据，
只返回固定目录内、有大小上限且经校验的摘要。

前缀为 `/api/levi/marvel0/reset-harness`。

| 方法 | 路径后缀              | 输入与结果                                      |
| ---- | --------------------- | ----------------------------------------------- |
| GET  | 空                    | 场景、最近 50 条运行、损坏记录提示              |
| POST | `/runs`               | `{request_id, scenario_id, seed}`，返回排队记录 |
| GET  | `/runs/{run_id}`      | 查询阶段和证据，包括终态                        |
| POST | `/runs/{run_id}/stop` | `{request_id}`，持久保存停止请求                |

写接口沿用现有网页身份检查，拒绝 Bearer agent 凭据和真机参数。seed 必须为
`[0, 2^32)` 内的整数。同一 request_id 绑定场景和 seed，重复提交不会再次执行，
内容冲突返回 409。

网页运行数据位于 `$LEVI_WORKSPACE/offline-reset-harness`，未设置时采用现有 workspace
默认目录。同一时刻最多一个固定子进程，最多保留 1000 条，不自动删记录。worker 活动时
新请求返回 409。子进程只收到最小环境、禁用 GPU，并在自己进程内禁止 socket；网页进程
网络不受影响。状态原子写入，启动期间持锁。不会根据磁盘上的 PID 杀进程；缺少完成证据
的退出标为失败，不自动重跑。损坏记录保留并单列，不阻塞其余记录查询。

历史读取也会核对成功持物和释放证明与 run、物体、epoch、目标及已保存阶段事件的一致性。
证明为空、互相矛盾或串到其他 run 时，会单列为损坏记录，不能继续显示成功。
旧版 v1 历史可以同时缺少两项持物采集时间；只缺一项则无效，不补造缺失时间。
历史证明按记录内部的一致性检查，不按当前墙钟重新判定过期。这不是对整份伪造记录的
真实性认证，也不授予执行权限。

## 代码与验证

- [状态机](../levi/automatic/offline_harness.py)、[场景](../levi/automatic/offline_scenarios.py)、
  [独立 worker](../levi/automatic/offline_worker.py)。
- [运行管理](../levi/marvel0/reset_harness.py)、[API](../levi/marvel0/reset_harness_api.py)、
  [Autonomy 卡片](../src/components/marvel0/reset-harness-card.tsx)。
- [状态测试](../tests/automatic/test_offline_harness.py)、
  [交接测试](../tests/automatic/test_offline_handoff.py)、
  [真实子进程与 API 测试](../tests/marvel0/test_reset_harness.py)。

接入真实提供方前，感知、标定、抓取几何、碰撞、控制器限值和人工审核的执行许可
需要单独验证。这些软件测试不构成真机抓取或复位成功的证据。
