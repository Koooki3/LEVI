# 研究工作流（EI + RI）

[English](RESEARCH_WORKFLOW.md)

LEVI 的开发使用两个钉住版本、不做修改的上游工具：

- **EI**（Engineering Infrastructure，`.claude/skills/engineering-workflow/`）：记录一项改动是怎么检查的。
  `ewk.py run` 记下命令、退出码、耗时、输出末尾、运行所在树的 git 状态和输入文件的哈希；CI 里运行
  `ewk.py guard`；`scripts/merge_tier.py` 用同样的方式记录合并档位的每一步。
- **RI**（Research Infrastructure，`research` 依赖组，版本钉在 `uv.lock`）：记录一次测量说明了什么。
  测量之前，研究计划连同指标和阈值先写进只追加的台账；之后 RI 在一个带资源限制的子解释器里，用查表评估器
  对冻结的数值打分，按计划核对结论，并记录每条结论是怎样验证的（工程、有效性、新颖性三个等级）。

两者由 `scripts/ri_levi.py` 连起来。本仓库不改动这两个工具的任何文件。

## 什么时候用哪个

| 你要做的事 | 用 |
|---|---|
| 改代码、文档或配置 | EI（`engineering-workflow` 技能、`ewk.py run` 证据、合并档位） |
| 在决策、提交说明、报告或对外文字里写“某改动更快、更小或更好多少” | 先跑 `scripts/ri_levi.py claim`，再引用它的结论（调试过程中的临时计时不需要） |
| 说明某个不变量成立，并附证明或穷举检查 | `scripts/ri_levi.py attest` |
| 在冻结集或留出集上评测 | 暂不经过 RI：仍按这些集合现有的规则 |

## 准备

```sh
scripts/dev-env.sh                      # uv sync --group dev --group research，bun install
.venv/bin/python scripts/ri_levi.py init
```

台账（`ledger.sqlite3`）、RI 的回执和每条结论的 EI 证据都放在 `LEVI_RI_HOME`，默认是主检出的
`lab/ri`（git 忽略）。`init` 还会生成操作员密钥 `ri-operator.key`（32 个随机字节，权限 0600，要么完整写入、
要么不写，已存在就保留；长度不对的密钥会被拒绝，不会被替换）。它用来认证 RI 的回执；任何命令都不打印它，
`scripts/agent_guard.py` 拒绝提到它的命令。`claim` 和 `attest` 默认处理本检出的提交；`--repo PATH`
指定另一个 git 仓库。

## 一条结论（claim）

```sh
.venv/bin/python scripts/ri_levi.py claim \
  --question "守卫回答长脚本是否更快？" \
  --prediction "739b13dc 比 8921d360 回答得快" \
  --falsifier "并不更快" --alternative "差别只是噪声" \
  --metric wall_s --unit s --direction min --support 0.5 --oppose -0.5 \
  --base 8921d360 --candidate 739b13dc --pairs 6 \
  --value-regex 'seconds ([0-9.]+)' -- '{python}' "$PWD/measure_guard.py" '{tree}'
```

1. 运行任何东西之前，问题、假设和计划先写进台账：指标、方向、`--support` 与 `--oppose`、`--aggregate`
   （成对效应的 min、mean 或 median），以及一份说明的 sha256。这份说明写明两个提交和它们的树、命令、
   `--pairs`、`--warmup`、`--timeout`、`--value-regex`、方法文件的 sha256（命令里的绝对路径和每个
   `--method-file`）、EI 的 `ewk.py`，以及解释器和依赖集合。
2. 同一个问题下，同一个指标已经在同样两棵树上测过时，必须用 `--again "<理由>"` 说明为什么再测，否则拒绝
   （改写假设的措辞不算新的测试）。每条结论都在输出和评估里给出这是第几次尝试，以及这个问题下同一指标
   之前各计划的结论；`status` 列出所有计划，包括没做完的。
3. 两个提交各用 `git archive` 导出到独立的仓库；每份导出的树哈希必须等于该提交的树哈希。`{python}` 是一个
   新建的解释器：有本检出已安装的依赖，但没有 LEVI 项目本身，所以 `levi`、`scripts`、`tests` 只能从导出
   目录（`PYTHONPATH`）导入；第一次运行前，会逐个检查两份导出的每个顶层包导入到哪里。命令如果用隔离模式
   （`-I`）或干净环境启动 Python，这种命令导入 LEVI 时直接失败，测不到本检出的代码。PATH 里不保留其他虚拟环境的 bin 目录；命令的程序如果
   位于这样的目录，写计划之前就拒绝：那里的控制台脚本（`pytest`、`levi`）会运行那个环境里的代码，请改写成
   `'{python}' -m pytest`。两臂共用本检出的依赖。
4. 每一臂先跑 `--warmup` 次，再各跑 `--pairs` 次，两臂轮流先跑，每次都经 `ewk.py run`（`{tree}` 是导出目录）。
   第一次没通过的运行就终止这条结论，报出退出码和输出末尾；它的计划留在台账里，列为未完成。收到 SIGTERM
   或 Ctrl-C 时，正在运行的命令会被停掉，这条结论的工作目录会被删除。
5. 每次运行的取值是 EI 的 `duration_s`（含 EI 的 git 状态检查，两臂相同），或输出末尾里 `--value-regex`
   的第一组。命令里的相对路径在导出目录里运行；提交之外的方法脚本要写绝对路径。
6. 测量结束后再算一次方法文件的哈希，有变化就拒绝这条结论。RI 冻结数值、说明和证据文件的 sha256，打分，
   记录运行、观测和评估。成对效应在 `--direction max` 时是 `候选 − 基线`，`min` 时是 `基线 − 候选`。
   `--aggregate min` 时，每一对都达到 `--support` 判 SUPPORTS，每一对都不高于 `--oppose` 判 OPPOSES；
   mean 或 median 时比较这个汇总值；其余为 INCONCLUSIVE；RI 没有给这次运行打分时为 INVALID。
   与计划矛盾的结论 RI 会拒绝。

在提交信息或报告里引用结论、效应、第几次尝试、计划和评估的编号以及证据文件。

共享机器上的计时有噪声：至少六对，在 `nice -n 19 taskset` 下运行；别人要依赖的结论优先用
`--aggregate min`（每一对都要过阈值）。和对照组比较（例如不经 LEVI 的直接调用）就是以对照组为基线的一条结论。

LEVI 自身的评测轮（原 `LEVI/lab/AGENTS.md` R10、R13）：每轮配一个不经 LEVI 的对照组（同模型、解码、片段、评分，不同时占 GPU），作为结论的基线；记录质量、墙钟、本地 token 与外部 token（分开记）和阻塞问题；目标是每单位时间的标注质量。改动来自测试集错误分析、且近几轮增益低于约 0.02 时，不开下一轮，收束并报告。轮次流程见 `LEVI/lab/levi-hub/manual/experiment-record.md`。

## 一条验证记录（attest）

```sh
.venv/bin/python scripts/ri_levi.py attest --question "invariants 2026-12-12" \
  --subject "INV-15: a scaled per-step cap never allows more speed than 10 Hz" \
  --artifact 436b1732:tests/marvel0/test_marvel0_cap_as_written.py \
  --covers levi/marvel0/command.py --log "$PWD/inv15.log" \
  --kind EXACT_ARITHMETIC --verifier tests/marvel0/test_marvel0_cap_as_written.py \
  --engineering E1_LOGGED --validity M2_EXACT_CERTIFIED \
  --assumption "site values of at most four significant digits"
```

记录的 note 写明提交和它的树；记录里有该提交中这个文件的 sha256，note 里还有每个 `--covers` 文件在该提交
中的 sha256、每个 `--log` 文件的 sha256。`--supersedes <编号>` 指明新记录更正的是哪一条：台账只追加。
除非有人对照过文献，`--novelty` 保持 `N0_UNREVIEWED`。

LEVI 的证明层级与 RI 有效性等级的对应：有限域上的穷举（L1）或有界模型的全部交错与崩溃点（L2）记为
`EXACT_ARITHMETIC` 加 `M2_EXACT_CERTIFIED`，域或界写进假设和主题；在真代码上对抽样输入的检查（L3）记为
`EMPIRICAL_PROTOCOL` 加 `M0_HEURISTIC` 或 `M1_SOLVER_REPORTED`。一部分域穷举、其余抽样的检查记成两条。
只凭经验性验证者，RI 拒绝 M2 及以上。

## 端到端演练

在临时目录与临时仓库（`LEVI_RI_HOME`、`LEVI_E2E_*`）上依次运行 `init`、`claim`、`attest` 与 `status`：

<!-- levi:e2e requires=ri -->
```sh
python scripts/ri_levi.py init
python scripts/ri_levi.py claim --repo "$LEVI_E2E_REPO" \
  --question "doc-e2e sample" \
  --prediction "candidate reads a smaller value than base" \
  --falsifier "candidate is not smaller" \
  --alternative "values are equal" \
  --metric score --unit pts --direction min --support 0.5 --oppose -0.5 \
  --base "$LEVI_E2E_BASE" --candidate "$LEVI_E2E_CAND" \
  --pairs 2 --warmup 0 --value-regex 'value ([0-9.]+)' \
  -- '{python}' -c "print('value', open('value.txt').read())"
python scripts/ri_levi.py attest --repo "$LEVI_E2E_REPO" \
  --question "doc-e2e sample" \
  --subject "doc-e2e sample attestation" \
  --artifact "$LEVI_E2E_CAND:scripts/value.py" \
  --covers scripts/value.py --log "$LEVI_E2E_LOG" \
  --kind EXACT_ARITHMETIC --verifier tests/test_doc_e2e.py \
  --engineering E1_LOGGED --validity M2_EXACT_CERTIFIED \
  --assumption "bounded scratch repository"
python scripts/ri_levi.py status
```

## 升级 RI

改 `pyproject.toml`（`[dependency-groups] research`）里的提交号，运行 `uv lock`（只允许 RI 的几行变化），
在新提交上跑 RI 自带的测试和 `tests/test_ri_levi.py`。RI 的 `ri engineering` 命令钉住的 EI `ewk.py`
（sha256 `eea81538…`）和 LEVI 引入的（sha256 见 `.claude/skills/engineering-workflow/ORIGIN.json`）不同，会拒绝 LEVI 的版本；请用调用 LEVI 自己 EI 的
`scripts/ri_levi.py`。

## 限制

- 测量的可信程度以它的 EI 证据为限：RI 核对数值和结论，不核对命令是怎么产生这些数值的。
- 操作员密钥认证回执，但挡不住运行 `scripts/ri_levi.py` 的 agent 本身，也挡不住共用这台机器账户的人。
  守卫拒绝提到密钥文件名的命令（包括搜索这个名字）；通配符和变量能绕过它。
- 中断的结论，计划一直是未完成：RI 只在 OPPOSES 的评估之后才允许收回计划。
- 冻结集和留出集还没有登记为 RI 的密封划分；它们的一次性评测将由 agent 总管批准（维护者 2026-12-12 的决定）。
