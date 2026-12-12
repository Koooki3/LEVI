# 研究工作流（EI + RI）

[English](RESEARCH_WORKFLOW.md)

LEVI 的开发使用两个钉住版本、不做修改的上游工具：

- **EI**（Engineering Infrastructure，`.claude/skills/engineering-workflow/`）：记录一项改动是怎么检查的。
  `ewk.py run` 记下命令、退出码、耗时、输出末尾、运行所在树的 git 状态和输入文件的哈希；CI 里运行
  `ewk.py guard`；`scripts/merge_tier.py` 用同样的方式记录合并档位的每一步。
- **RI**（Research Infrastructure，`research` 依赖组，版本钉在 `uv.lock`）：记录一次测量说明了什么。
  测量之前，研究计划连同指标和阈值先写进只追加的台账；之后 RI 在自己的沙箱运行器里对冻结的数值打分，
  按计划核对结论，并记录每条结论是怎样验证的（工程、有效性、新颖性三个等级）。

两者由 `scripts/ri_levi.py` 连起来。本仓库不改动这两个工具的任何文件。

## 什么时候用哪个

| 你要做的事 | 用 |
|---|---|
| 改代码、文档或配置 | EI（`engineering-workflow` 技能、`ewk.py run` 证据、合并档位） |
| 写“某改动更快、更小或更好多少” | 先跑 `scripts/ri_levi.py claim`，再引用它的结论 |
| 说明某个不变量成立，并附证明或穷举检查 | `scripts/ri_levi.py attest` |
| 在冻结集或留出集上评测 | 暂不经过 RI：仍按这些集合现有的规则 |

## 准备

```sh
scripts/dev-env.sh                      # uv sync --group dev --group research，bun install
.venv/bin/python scripts/ri_levi.py init
```

台账（`ledger.sqlite3`）、RI 的回执和每条结论的 EI 证据都放在 `LEVI_RI_HOME`，默认是主检出的
`lab/ri`（git 忽略）。`init` 还会生成操作员密钥 `ri-operator.key`（32 个随机字节，权限 0600，已存在就保留）。
它用来认证 RI 的回执；任何命令都不打印它，`scripts/agent_guard.py` 拒绝提到它的命令。

## 一条结论（claim）

```sh
.venv/bin/python scripts/ri_levi.py claim \
  --question "守卫回答长脚本是否更快？" \
  --prediction "739b13dc 比 8921d360 回答得快" \
  --falsifier "并不更快" --alternative "差别只是噪声" \
  --metric wall_s --unit s --direction min --support 0.5 --oppose -0.5 \
  --base 8921d360 --candidate 739b13dc --pairs 6 \
  --value-regex 'seconds ([0-9.]+)' -- '{python}' measure_guard.py '{tree}'
```

1. 先把问题、假设和计划（指标、方向、`--support` 与 `--oppose` 阈值、成对效应用 `--aggregate` 的
   min、mean 或 median 汇总）写进台账。
2. 两个提交各用 `git archive` 导出到独立的仓库；每份导出的树哈希必须等于该提交的树哈希。
3. 每一臂先跑 `--warmup` 次，再各跑 `--pairs` 次，两臂轮流先跑，每次都经 `ewk.py run`（`{tree}` 是导出目录，
   `{python}` 是当前解释器，`PYTHONPATH` 指向导出目录）。任何一次失败都会终止这条结论，它的计划仍留在台账里。
4. 每次运行的取值是 EI 的 `duration_s`（含 EI 的 git 状态检查，两臂相同），或输出末尾里 `--value-regex` 的第一组。
5. RI 冻结这些数值、两个提交、命令、证据文件的 sha256，以及命令里提到的导出目录以外文件的 sha256；
   用查表评估器打分，记录运行、观测和评估。成对效应在 `--direction max` 时是 `候选 − 基线`，`min` 时是
   `基线 − 候选`。达到 `--support` 判 SUPPORTS，不高于 `--oppose` 判 OPPOSES，其余为 INCONCLUSIVE；
   与计划矛盾的结论 RI 会拒绝。

在提交信息或报告里引用结论、效应、计划和评估的编号以及证据文件。同一条结论再做一次就是新的计划，
重复测量不会覆盖之前的结果。

共享机器上的计时有噪声：至少六对，在 `nice -n 19 taskset` 下运行；别人要依赖的结论优先用
`--aggregate min`（每一对都要过阈值）。和对照组比较（例如不经 LEVI 的直接调用）就是以对照组为基线的一条结论。

## 一条验证记录（attest）

```sh
.venv/bin/python scripts/ri_levi.py attest --question "invariants 2026-12-12" \
  --subject "INV-15: a scaled per-step cap never allows more speed than 10 Hz" \
  --artifact 436b1732:tests/marvel0/test_marvel0_cap_as_written.py \
  --kind EXACT_ARITHMETIC --verifier tests/marvel0/test_marvel0_cap_as_written.py \
  --engineering E1_LOGGED --validity M2_EXACT_CERTIFIED --assumption "site values of ten digits"
```

该提交里这个文件的字节会被哈希进记录；除非有人对照过文献，`--novelty` 保持 `N0_UNREVIEWED`。LEVI 的证明层级与 RI 有效性等级的对应：有限域上的穷举（L1）
或有界模型的全部交错与崩溃点（L2）记为 `EXACT_ARITHMETIC` 加 `M2_EXACT_CERTIFIED`，界写进假设；
在真代码上对抽样输入的检查（L3）记为 `EMPIRICAL_PROTOCOL` 加 `M0_HEURISTIC` 或 `M1_SOLVER_REPORTED`。
只凭经验性验证者，RI 拒绝 M2 及以上。

## 升级 RI

改 `pyproject.toml`（`[dependency-groups] research`）里的提交号，运行 `uv lock`（只允许 RI 的几行变化），
在新提交上跑 RI 自带的测试和 `tests/test_ri_levi.py`。RI 的 `ri engineering` 命令钉住的 EI `ewk.py` 比 LEVI
引入的旧，会拒绝 LEVI 的版本；请用调用 LEVI 自己 EI 的 `scripts/ri_levi.py`。

## 限制

- 测量的可信程度以它的 EI 证据为限：RI 核对数值和结论，不核对命令是怎么产生这些数值的。
- 操作员密钥认证回执，但挡不住运行 `scripts/ri_levi.py` 的 agent 本身。
- 冻结集和留出集还没有登记为 RI 的密封划分；谁有权批准它们的一次性评测，由维护者决定。
