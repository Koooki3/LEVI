# Releasing / 发布指南

Repository: https://github.com/Koooki3/LEVI

## Repository presentation

About description:

> A bilingual workbench for robot-learning data: browse and convert LeRobot datasets and raw captures, check their quality, and annotate them with human-reviewed agents — external MCP, API or local (Ollama, vLLM) models — with measured cost and local memory.

Topics: `lerobot`, `robotics`, `robot-learning`, `dataset-visualization`, `data-annotation`, `dataset-conversion`, `data-quality`, `imitation-learning`, `data-curation`, `mcp`, `ollama`, `huggingface`, `nextjs`, `fastapi`, `uv`.

README.md is the English project landing page and `README.zh-CN.md` is the Chinese companion; the two are updated together. Guides live in `docs/`; the [documentation index](README.md) lists them. No hosted demo or deployment URL is claimed.
README.md 是英文项目首页，README.zh-CN.md 是中文版本，两者同步更新；不声称有托管演示或部署网址，也不把本地服务地址当作公开演示网址。

## Release checklist

1. Update `pyproject.toml`, `package.json`, `uv.lock`, README version badges and `CHANGELOG.md` together: move the **Unreleased** entries under a new version heading. That section is the release notes.
2. Follow the development checks in [CONTRIBUTING](../CONTRIBUTING.md), including a production build. Validate affected browser/conversion workflows; document tested scope in [VALIDATION](VALIDATION.md).
3. Review `git status --short`, `git diff --check` and `git diff --cached`. Exclude `.env`, runtimes, caches, datasets, reports and credentials. Run `uv run levi clean`, inspect its preview and then use `--apply` if appropriate.
4. Retain `LICENSE`, `NOTICE`, upstream history and [source attribution](UPSTREAM.md). Refresh [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md); before publishing Docker/PyPI/binary artifacts, generate and review their complete dependency/asset inventory and ship the applicable license/NOTICE texts as described there. Keep SAM3 checkpoints, Hugging Face tokens, worker environments and workspace data out of the source release; verify the global SAM3 status and model-free worker checks without CUDA/model execution. Publish only to the intended `origin`; never push LEVI releases to upstream.
5. Push `main` and wait for **LEVI checks** to pass on the exact release commit. Create a version tag only after validation, and publish the matching notes.
   The whole suite runs once, with the `agent` extra, split in two jobs that run side by side: `python (system)` (two workers) runs the test files listed in `tests/system_tests.txt` (they start processes, open sockets, read /proc or send signals) and `python (unit)` (four workers) runs every other file; both are required. `python (no extras)` checks what a default install must still pass (every module and import statement, `pytest --collect-only` and that the two jobs together collect every test once, and the tests that touch the extra; `scripts/no_extras_check.py`). Every push to `main` keeps its own run. A newer push to the same branch cancels the older run, and a hung test fails after the per-test timeout in `pyproject.toml`. When pytest fails, the run's summary page lists the failed tests with the first line of each message, so no log download is needed; each job's JUnit file is attached as an artifact (`pytest-junit-unit` and `pytest-junit-system`, kept 14 days). When a pytest leg fails, `scripts/ci_legs.py` runs only the failed tests once more, serially, into a second JUnit file (`junit-rerun.xml`, attached too). If they fail again the job is red. If they pass, the job is green and carries one `::warning title=FLAKY-ON-RERUN::FLAKY-ON-RERUN <test id>` annotation per such test: the run passed, and the annotations name the tests that need a root-cause look. GitHub keeps at most 10 annotations per step, so when more than 9 tests fail in the first run the job fails at once without a rerun and the log lists them. The failed-test summary and the decision which test counts as failed or flaky come from `origin/main`'s copies of `scripts/ci_junit_summary.py` and `scripts/ci_annotations.py` when main has both, like the leg table. A new CI job, or a changed `ci_legs.py run` command line, lands in `main` first (with its table) and the workflow follows: main's copy of the table rejects a job name or option it does not know, so the job would fail until main has it.

发布前同步更新版本号和锁文件，验证构建和受影响的流程，检查暂存内容和清理预览。CI 通过后再创建版本标签和 Release。不得覆盖已有标签，也不得强制改写公开历史。
全量测试只跑一遍，装 `agent` extra，分成并行的两个作业：`python (system)`（两个进程）运行 `tests/system_tests.txt` 列出的测试文件（起进程、开 socket、读 /proc 或发信号），`python (unit)`（四个进程）运行其余文件，两者都是必需检查；`python (no extras)` 检查默认安装仍须通过的部分（每个模块和导入语句、`pytest --collect-only` 以及两个作业合起来恰好收集每个测试一次、涉及该 extra 的测试；`scripts/no_extras_check.py`）。同一分支有新推送时取消旧运行，`main` 的每次推送各自保留运行；卡住的测试在 `pyproject.toml` 的单测超时后失败。pytest 失败时，运行的摘要页列出失败的测试和每条信息的第一行，不必下载日志；各作业的 JUnit 文件作为 artifact 附在运行上（`pytest-junit-unit` 和 `pytest-junit-system`，保留 14 天）。某条 pytest 失败时，`scripts/ci_legs.py` 只把失败的测试在新进程里串行再跑一次，结果写入第二个 JUnit 文件（`junit-rerun.xml`，同样作为 artifact 附上）。再次失败则作业为红；通过则作业为绿，并为每个这样的测试写一条 `::warning title=FLAKY-ON-RERUN::FLAKY-ON-RERUN <测试 id>` 注解：运行通过，注解列出的测试需要查根因。GitHub 每个步骤最多保留 10 条注解，所以首次运行失败的测试超过 9 个时作业立即失败、不做重跑，日志列出这些测试。失败摘要，以及哪个测试算失败或偶发，由 `origin/main` 上的 `scripts/ci_junit_summary.py` 和 `scripts/ci_annotations.py` 决定（main 上两个都有时用 main 的，与腿表相同）。新增 CI 作业或改动 `ci_legs.py run` 的命令行时，先把表合入 `main`，再改工作流：main 的表会拒绝它不认识的作业名或选项，在 main 有之前该作业会失败。

Version strings to change together on a release: `pyproject.toml`, `package.json`, `uv.lock` (`uv lock`), `CITATION.cff` (`version`, `date-released`), `docs/references.bib` (`levi2026` `version`) and the "Cite the version you used" sentences in `docs/REFERENCES.md` and both READMEs, the badge and "current release" line in both READMEs, the section name in `CHANGELOG.md`, the baseline line of `THIRD_PARTY_NOTICES.md`, and the two hard-coded `"0.3.0"` strings in `levi/service.py` (FastAPI) and `levi/agent/pilot.py` (client info). The integrations (`integrations/*`) carry their own version (0.1.0) on purpose. Add or change a dependency, model or method: update `docs/REFERENCES.md`, `docs/references.bib`, `CITATION.cff` and `THIRD_PARTY_NOTICES.md` in the same change.

发布时要一起改的版本号：`pyproject.toml`、`package.json`、`uv.lock`（`uv lock`）、`CITATION.cff`（`version`、`date-released`）、`docs/references.bib` 里 `levi2026` 的 `version`、`docs/REFERENCES.md` 和两份 README 里“请引用你所用的版本”那句、两份 README 的徽章和“当前版本”、`CHANGELOG.md` 的节名、`THIRD_PARTY_NOTICES.md` 的基线、以及写死 `"0.3.0"` 的 `levi/service.py`（FastAPI）和 `levi/agent/pilot.py`（客户端信息）。`integrations/*` 有自己的版本号（0.1.0），这是有意的。发布说明在 `CHANGELOG.md` 里与版本同名的一节；`CHANGELOG.md` 只保留 **Unreleased** 和最新一个版本，更早的版本移到 `docs/changelog/`。增加或更换依赖、模型、方法时，在同一次改动里更新 `docs/REFERENCES.md`、`docs/references.bib`、`CITATION.cff` 和 `THIRD_PARTY_NOTICES.md`。标签 `v0.2.0`、`v0.3.0` 于 2026-10-07 补在当年的发布提交上，用 `git push origin v0.2.0 v0.3.0` 推送；GitHub 的 Release 页面要 `gh release create` 之后才有。

Example, from a clean checkout with an authorized GitHub CLI account (replace `X.Y.Z`):

```bash
git remote get-url origin
git push -u origin main
gh run list --repo Koooki3/LEVI --workflow test.yml --branch main
# Wait for the matching commit to pass before continuing.
awk '/^## X.Y.Z/{f=1;next} /^## /{f=0} f' CHANGELOG.md > "$LEVI_WORKSPACE/tmp/release-notes.md"
git tag -a vX.Y.Z -m "LEVI vX.Y.Z"
git push origin vX.Y.Z
gh release create vX.Y.Z --repo Koooki3/LEVI --verify-tag \
  --title "LEVI vX.Y.Z" --notes-file "$LEVI_WORKSPACE/tmp/release-notes.md"
```

Release notes are in `CHANGELOG.md` (the section named like the version; only **Unreleased** and the latest release stay in `CHANGELOG.md`, older releases move to `docs/changelog/`, so read an older release's notes there). The tags `v0.2.0` and `v0.3.0` were created on 2026-10-07 at their release commits (`72489de`, `fa3c9f6`) and are pushed with `git push origin v0.2.0 v0.3.0`; a GitHub release page exists only after `gh release create`.

GitHub provides source archives for the tag. This release is installed from source using uv and Bun; it does not claim a published PyPI package, container image or native installer. Docker, private Hub login and Hub upload require separate deployment validation as documented.
