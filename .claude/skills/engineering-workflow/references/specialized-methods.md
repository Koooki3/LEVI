# 按需专项工程方法（Task Type × Risk Tier）

仅在任务类型与风险需要时按需读取，不进入默认首屏上下文。部分方法理念参考 PStack（`cursor/plugins/pstack@b7b93c3`, MIT License, Copyright 2026 Lauren Tan），本文件仅独立表达精选工程方法并按 Engineering-Infrastructure 的授权与证据门禁适配，未搬运上游源码。

## 1. 双维度按需路由（任务类型 × 风险等级）

以 `Fast / Standard / Critical` 风险等级为主轴，叠加任务类型加载专项方法；`concurrency` 与 `release` 禁止走 `Fast`。命令行可用 `ewk.py route --task-type <bug|feature|perf|ui|concurrency|release>` 获取建议组合。

> **本地方法标识说明**：`ewk.py route --task-type` 输出的 `recommended_methods` 均为**本地参考方法标识，而非独立 Skill ID**；Agent 应直接按下列映射读取本地参考章节或执行既有工具，**不得将其误判为缺失 Skill 而触发外部能力检索**。

| Method ID (`recommended_methods`) | 对应本地入口 / 核心动作 |
|---|---|
| `benchmark-checklist` | `references/verification.md` 性能声明与 Benchmark 7 项核查 |
| `hillclimb` | 本文件第 2 节（冻结基线 → `decision.tsv` → 单变量实验循环） |
| `project-local-verification` | 本文件第 3 节（项目本地 `Launch/Doctor/Drive/Evidence/Cleanup` + Feature Map） |
| `visual-parity` | `verification.md` 桌面/UI 截图/录屏前后对照与像素级一致性 |
| `interrogate-evidence` | 本文件第 4 节（独立 worktree 复现 + 五级证据分级） |
| `formal-verification-contract` | 本文件第 5 节（负控制必红 + 覆盖边界与 `sync commit` 契约） |
| `architect-options` | Design 阶段：先比较至少 2 套类型/边界方案，选择状态单一归属者再编码 |
| `blast-radius-proof` | Verify 阶段：针对核心安全假设写可运行检查并实跑证明，不止列举调用方 |
| `property-concurrency-tests` | `verification.md` 状态机/并发属性测试与竞态复现 |
| `isolated-home-verify` | 按全局部署流程先在隔离 HOME 执行 `plan/apply/verify/rollback` |
| `isolated-worktree-integrate` | `references/lifecycle.md` 独立 worktree 集成（`plan`/`integrate`） |
| `rollback-drill` | `references/lifecycle.md` 与 `workflow.md` 回滚演练与旧行为恢复验证 |

| 任务类型 | Fast | Standard | Critical |
|---|---|---|---|
| `bug` | 复现 + 最小修复 + 局部回归 | 计划 + 复现 + 回归 + 真实入口 | 契约 + `interrogate` 五级审查 + 回滚演练 |
| `perf` | `benchmark-checklist` 基础核查 | `benchmark-checklist` + `hillclimb` | `hillclimb` 全周期 + 端到端负载上限 |
| `feature` | 局部改动 + `ewk guard` | 边界设计 + 行为测试 + `ewk check` | `architect` 双形态 + 影响面实跑 + 独立审查 |
| `ui` | 构建 + 相关单测 | 真实入口 + 前后截图/状态对照 | `project-local-verification` + `visual-parity` |
| `concurrency` | 升档为 Standard | 属性/并发测试 + 竞态复现 | `formal-verification-contract` + 独立审查 |
| `release` | 升档为 Standard | 隔离 HOME 验测 + `plan/apply/verify` | 独立 Worktree 集成 + 回滚演练 + 显式授权 |

## 2. Hillclimb 科学化持续性能优化

适用于 `perf × Standard/Critical` 的迭代调优（单次小修走普通修复即可）：

1. **定负载与度量**：明确真实负载维度与单一核心指标、优化方向及停止条件（含最低迭代门槛，防止偶然波动提前停止）。
2. **冻结测量基线**：先用 `verification.md` 的 Benchmark 7 要点审查基线脚本并证明敏感性，多次采样取中位数，记录基线与全绿回归门禁；基线冻结后不得修改。
3. **决策日志**：在 gitignored 目录（如 `.ewk/decision.tsv`）逐行记录 `id / hypothesis / change / before / after / delta / tests / verdict / note`。
4. **单变量循环**：每次只验证一个基于架构瓶颈的假设；同条件重测并跑回归门禁；仅当收益超过噪声且回归全绿时 Keep，否则全量 Revert。
5. **平台期突破**：连续多次被拒时切换优化类别或重新审视架构；若收益微弱或满足停止条件即收敛交付。

## 3. Project-local Verification（项目原生运行验证与 Feature Map）

项目级端到端功能验证模板保留在各业务仓库本地（不塞入全局规则）：

1. **Launch**：从干净数据目录启动隔离实例的精确命令，以及“真正可用”的就绪信号（不仅是进程存活或端口监听）。
2. **Doctor**：只读健康检查（进程、版本/构建 SHA、归属端口、配置隔离）。
3. **Drive**：通过真实用户路径与稳定句柄（ARIA/CLI 命令/HTTP 端点）操作功能，不用内部 setter 或测试后门。
4. **Evidence**：同步记录操作过程、结果状态与持久化副作用。
5. **Cleanup**：仅清理本次拉起的受控实例与临时目录，**严禁删除验证证据**。
6. **Feature Map**：在项目本地维护核心用户旅程清单；生成或更新验证入口后，必须端到端实跑至少一次才算交付。

## 4. Interrogate 对抗性审查与五级证据分级

用于 `Review` 阶段或 Critical 改动：在独立 worktree 中针对真实代码/设计做对抗复现；主审须重跑复现命令并合并同根因发现。所有发现按五级证据标注：

| 等级 | 定义 | 处置 |
|---|---|---|
| `VERIFIED` | 已通过实际运行/复现命令动态证实 | 确认为缺陷，须修复 |
| `STATIC_PROVEN` | 由明确代码路径或逻辑静态证明 | 确认为缺陷，附 `file:line` 证明链 |
| `SUSPECTED` | 存在合理风险但暂未实跑证实 | 保留标注待验证，不夸大为已确认 |
| `BLOCKED` | 缺少运行条件无法验证 | 如实披露阻塞原因 |
| `REJECTED` | 复核证明不成立 | 淘汰并记录理由 |

## 5. Formal Verification 高风险不变量同步契约

适用于状态机、并发竞态、部署事务、关键数据结构：

1. **选最省成本工具**：按性质选 TLA+/模型检查、SMT、属性测试等，并说明选择理由与适用边界。
2. **负控制必红**：故意破坏目标源码（如删检查或调换步骤），证明形式化/属性检查必然失败后恢复。
3. **源码同步契约**：在项目验证说明中明确登记覆盖的文件/函数、约束边界与最近核对的 `sync commit`；当覆盖源码越过该 commit 时，提示重新核对模型与实现一致性。
