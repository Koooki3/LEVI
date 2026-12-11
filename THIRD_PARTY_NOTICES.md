# Third-party notices / 第三方来源与许可证清单

## Scope and baseline / 范围与基线

This is the source-release inventory for LEVI v0.3.0, refreshed on 2026-09-13, again on 2026-10-06 for the frontend icon, animation and test dependencies, and on 2026-10-07 for the licence scan below and the scholarly references ([REFERENCES](docs/REFERENCES.md), [CITATION.cff](CITATION.cff)). The dependency baseline remains the v0.3.0 lock and source commit; this release adds canonical dataset-version handling, task indexing/filtering, and cache-isolation hardening.

当前清单覆盖源码来源、随附或使用的素材、直接依赖及构建/运行工具。它不是尚未发布的 Docker、PyPI 或二进制产物的完整传递依赖清单；当前正式发行提供源码，不包含安装后的环境、依赖目录或数据集视频。未来发布这些产物前，必须按下文流程生成并维护实际分发清单与许可证文本。

[LICENSE](LICENSE) applies to LEVI's code; [NOTICE](NOTICE) and [UPSTREAM](docs/UPSTREAM.md) record the inherited visualizer source. Third-party components retain their own licenses. The labels below are an index, not a substitute for the complete copyright, license and NOTICE texts that apply to a distributed component.

## Source and assets / 源码与素材

| Component / 组件 | Source and terms / 来源与条款 | Use / 使用方式 |
| --- | --- | --- |
| LeRobot Dataset Visualizer | [Hugging Face upstream](https://github.com/huggingface/lerobot-dataset-visualizer/tree/dc59887796fd41f37040c0df6b10e6f6a30a1854), Apache-2.0 | Modified source is included; retain upstream history, LICENSE and NOTICE. Original acknowledgement: @Mishig25 and LeRobot PR #1055. |
| Demo screenshots | `docs/assets/ui-*.png` (interface screenshots, light and dark, English and Chinese), `docs/assets/home-en.png`, `docs/assets/home-zh.png`, `docs/assets/insights-zh.png`; the viewer shots show frames of [lerobot/svla_so101_pickplace](https://huggingface.co/datasets/lerobot/svla_so101_pickplace) (Apache-2.0 on its dataset card at the 2026-10-06 check); the older shots show footage from [samanthalhy/so100_strawberry_2](https://huggingface.co/datasets/samanthalhy/so100_strawberry_2) and [samanthalhy/eval_so100_smol_strawberry_2](https://huggingface.co/datasets/samanthalhy/eval_so100_smol_strawberry_2), whose dataset cards declared Apache-2.0 at the baseline check | Screenshots of the LEVI interface with public footage; the datasets are not bundled and keep their own licenses. The two strawberry datasets have since been removed from the Hub. |
| Default demonstrations | [lerobot/svla_so101_pickplace](https://huggingface.co/datasets/lerobot/svla_so101_pickplace), [lerobot/aloha_static_coffee](https://huggingface.co/datasets/lerobot/aloha_static_coffee) | Listed in the interface and streamed on demand; nothing is bundled. |
| Robot URDFs/meshes | [lerobot/robot-urdfs](https://huggingface.co/buckets/lerobot/robot-urdfs); model-specific source terms | Loaded remotely; not included in the source archive. Record each actual model, revision and license before bundling it. |
| Studio environment HDRI | [Studio Small 03 by Greg Zaal / Poly Haven](https://polyhaven.com/a/studio_small_03), [CC0](https://polyhaven.com/license); [Drei asset revision](https://github.com/pmndrs/drei-assets/blob/456060a26bbeb8fdf79326f224b6d99b8bcce736/hdri/studio_small_03_1k.hdr) | Loaded remotely by `Environment preset="studio"` in URDF playback; not included in the source archive. |
| External lerobot-doctor service | External service linked from the workbench; see [UPSTREAM](docs/UPSTREAM.md) | Linked rather than vendored; LEVI's own diagnostics are separate source code. |
| SAM3 adapter source | [facebookresearch/sam3](https://github.com/facebookresearch/sam3/tree/660a5e9e1b8b4c02c0ad97229b88a09a6e4ff5b7), pinned Git dependency; [SAM License](https://github.com/facebookresearch/sam3/blob/main/LICENSE) | Installed only in integrations/sam3; adapter code and checkpoints are not bundled. |
| SAM3 checkpoint mirror | [1038lab/sam3](https://huggingface.co/1038lab/sam3), sam3.pt; mirror/model-page terms apply | Downloaded at runtime after the user authenticates; never committed or included in source release. |
| RLinf RECAP value-model code | [RLinf/RLinf](https://github.com/RLinf/RLinf) commit `807e5fd`, Apache-2.0 | Vendored in `integrations/recap_value/levi_recap_worker/rlinf/` (value model, processing, advantage helpers; changes marked in the files) and `integrations/recap_value/vendor/rlinf/compute_advantages.py` (tests only); each folder keeps the LICENSE. |
| Engineering-Infrastructure `engineering-workflow` skill | [Koooki3/Engineering-Infrastructure](https://github.com/Koooki3/Engineering-Infrastructure) commit `5552f0b`, Apache-2.0 | Vendored unmodified in `.claude/skills/engineering-workflow/` with its LICENSE for coding agents working on this repository (guard, evidence and lifecycle scripts); not part of the product. `scripts/ei_vendor.py` updates it; `.ewk.json` configures it. |
| openpi `transformers_replace` | [Physical-Intelligence/openpi](https://github.com/Physical-Intelligence/openpi) `src/openpi/models_pytorch/transformers_replace` (as shipped in `rlinf-openpi==0.1.1`), Apache-2.0 | Vendored unmodified in `integrations/recap_value/vendor/openpi_transformers_replace/` with its LICENSE; `setup.sh` copies it over `transformers==4.53.2` in the worker environment only. |


## Direct Python dependencies / Python 直接依赖

Runtime dependencies (extras such as `uvicorn[standard]` introduce additional transitive dependencies):

| Package | Version | Declared license |
| --- | --- | --- |
| [python-dotenv](https://pypi.org/project/python-dotenv/1.2.3/) | 1.2.3 | BSD-3-Clause |
| [fastapi](https://pypi.org/project/fastapi/0.141.1/) | 0.141.1 | MIT |
| [uvicorn](https://pypi.org/project/uvicorn/0.52.4/) | 0.52.4 | BSD-3-Clause |
| [pydantic](https://pypi.org/project/pydantic/2.13.5/) | 2.13.5 | MIT |
| [pandas](https://pypi.org/project/pandas/2.3.3/) | 2.3.3 | BSD-3-Clause |
| [pyarrow](https://pypi.org/project/pyarrow/23.0.1/) | 23.0.1 | Apache-2.0 |
| [huggingface-hub](https://pypi.org/project/huggingface-hub/1.30.0/) | 1.30.0 | Apache-2.0 |
| [numpy](https://pypi.org/project/numpy/2.4.6/) | 2.4.6 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| [opencv-python-headless](https://pypi.org/project/opencv-python-headless/4.14.0.94/) | 4.14.0.94 | Apache-2.0; bundled components: see LICENSE-3RD-PARTY.txt |

Optional Agent runtime (`uv sync --locked --extra agent`), locked in `uv.lock`:

| Package | Version | Declared license / source |
| --- | --- | --- |
| pydantic-ai-slim (openai extra) | 1.107.6 | MIT — https://github.com/pydantic/pydantic-ai |
| mcp | 1.30.0 | MIT — https://github.com/modelcontextprotocol/python-sdk |
| openai (adapter import; transitive SDK) | 3.16.2 | Apache-2.0 — https://github.com/openai/openai-python |

These packages are installed, not vendored. LEVI's adapters and skills are project code. Lockfile entries include the transitive dependency versions/artifact hashes; container or binary releases still require the full actual-platform inventory and license texts described below. No checkpoint is included by the Agent extra.

Optional DROID raw reader (`uv sync --locked --extra droid`): `h5py` 3.16.0, [source](https://github.com/h5py/h5py), BSD-3-Clause. The installed distribution also carries HDF5, LZF and other native-library notices in its `License-File` entries; review those files and the exact wheel before bundling. No DROID dataset files are included in the source release.

Development/test dependencies:

| Package | Version | Declared license |
| --- | --- | --- |
| [pytest](https://pypi.org/project/pytest/9.1.1/) | 9.1.1 | MIT |
| [httpx](https://pypi.org/project/httpx/0.28.1/) | 0.28.1 | BSD-3-Clause |
| [playwright](https://pypi.org/project/playwright/1.62.0/) | 1.62.0 | Apache-2.0 |
| [ruff](https://pypi.org/project/ruff/0.16.6/) | 0.16.6 | MIT |

Read the installed distribution's `METADATA`, `License-File` entries and accompanying license/NOTICE files. NumPy's complete expression is preserved above; NumPy, PyArrow and OpenCV wheels may also carry native libraries and additional notices. Record the exact platform wheel and its bundled components for a binary/container release. Do not classify all files in those wheels using only the package's top-level license.

## Direct JavaScript dependencies / JavaScript 直接依赖

Runtime dependencies:

| Package | Version | Declared package license |
| --- | --- | --- |
| [@huggingface/hub](https://www.npmjs.com/package/@huggingface/hub/v/2.11.0) | 2.11.0 | MIT |
| [@react-three/drei](https://www.npmjs.com/package/@react-three/drei/v/10.7.7) | 10.7.7 | MIT |
| [@react-three/fiber](https://www.npmjs.com/package/@react-three/fiber/v/9.5.0) | 9.5.0 | MIT |
| [hyparquet](https://www.npmjs.com/package/hyparquet/v/1.25.0) | 1.25.0 | MIT |
| [next](https://www.npmjs.com/package/next/v/15.5.25) | 15.5.25 | MIT |
| [react](https://www.npmjs.com/package/react/v/19.2.4) | 19.2.4 | MIT |
| [react-dom](https://www.npmjs.com/package/react-dom/v/19.2.4) | 19.2.4 | MIT |
| [lucide-react](https://www.npmjs.com/package/lucide-react/v/1.52.0) | 1.52.0 | ISC |
| [motion](https://www.npmjs.com/package/motion/v/14.0.0) | 14.0.0 | MIT |
| [react-markdown](https://www.npmjs.com/package/react-markdown/v/10.1.0) | 10.1.0 | MIT |
| [recharts](https://www.npmjs.com/package/recharts/v/2.15.4) | 2.15.4 | MIT |
| [remark-gfm](https://www.npmjs.com/package/remark-gfm/v/4.0.1) | 4.0.1 | MIT |
| [three](https://www.npmjs.com/package/three/v/0.182.0) | 0.182.0 | MIT |
| [urdf-loader](https://www.npmjs.com/package/urdf-loader/v/0.12.6) | 0.12.6 | Apache-2.0 |

Development/build dependencies:

| Package | Version | Declared package license |
| --- | --- | --- |
| [@eslint/eslintrc](https://www.npmjs.com/package/@eslint/eslintrc/v/3.3.3) | 3.3.3 | MIT |
| [@happy-dom/global-registrator](https://www.npmjs.com/package/@happy-dom/global-registrator/v/20.14.5) | 20.14.5 | MIT |
| [@tailwindcss/postcss](https://www.npmjs.com/package/@tailwindcss/postcss/v/4.1.18) | 4.1.18 | MIT |
| [@types/bun](https://www.npmjs.com/package/@types/bun/v/1.3.10) | 1.3.10 | MIT |
| [@types/node](https://www.npmjs.com/package/@types/node/v/20.19.33) | 20.19.33 | MIT |
| [@types/react](https://www.npmjs.com/package/@types/react/v/19.2.14) | 19.2.14 | MIT |
| [@types/react-dom](https://www.npmjs.com/package/@types/react-dom/v/19.2.3) | 19.2.3 | MIT |
| [@types/three](https://www.npmjs.com/package/@types/three/v/0.182.0) | 0.182.0 | MIT |
| [eslint](https://www.npmjs.com/package/eslint/v/9.39.2) | 9.39.2 | MIT |
| [eslint-config-next](https://www.npmjs.com/package/eslint-config-next/v/15.5.25) | 15.5.25 | MIT |
| [happy-dom](https://www.npmjs.com/package/happy-dom/v/20.14.5) | 20.14.5 | MIT |
| [prettier](https://www.npmjs.com/package/prettier/v/3.8.2) | 3.8.2 | MIT |
| [tailwindcss](https://www.npmjs.com/package/tailwindcss/v/4.1.18) | 4.1.18 | MIT |
| [typescript](https://www.npmjs.com/package/typescript/v/5.9.3) | 5.9.3 | Apache-2.0 |

Evidence is in each installed `node_modules/<package>/package.json` and its license files. The table identifies direct dependencies only: transitive, optional/platform packages and modules embedded under paths such as `next/dist/compiled` need their own artifact-level inventory. Build dependencies must also be included when actually shipped; the current Dockerfile copies the entire frontend `node_modules` tree into its final image.

## Build and runtime tools / 构建与运行工具

| Component | Version selection | Notice source / 分发时应核对的来源 |
| --- | --- | --- |
| Bun | 1.3.10 in bootstrap and Dockerfile | [Bun license and linked-library notices](https://github.com/oven-sh/bun/blob/bun-v1.3.10/LICENSE.md): Bun itself is MIT; the binary also embeds JavaScriptCore/WebKit and other components with their own terms. |
| uv | User-installed for source setup; Dockerfile selects 0.10.9 | [uv 0.10.9 license files](https://github.com/astral-sh/uv/tree/0.10.9): preserve the selected release's licenses and embedded dependency notices. |
| CPython | `>=3.11,<3.14`; Dockerfile uses floating `python:3.11-slim` | [Python license](https://docs.python.org/3/license.html); record the exact interpreter, image digest, OS packages and their notices per target. |
| FFmpeg / ffprobe and codecs | System packages; Dockerfile installs `ffmpeg` with apt | [FFmpeg licensing](https://ffmpeg.org/legal.html) depends on the build and enabled components. LEVI requests `libx264` encoding; inspect the actual FFmpeg, codec and OS package licenses rather than assuming a single permissive license. |
| Hatchling | Isolated build dependency in `pyproject.toml`, not pinned in `uv.lock` | [Hatch license](https://github.com/pypa/hatch/blob/master/LICENSE.txt), MIT. Capture/pin the actual build-environment version and its dependencies before publishing packages. |
| Playwright browser binaries | Selected/downloaded separately for browser tests | Not included in the source archive. If distributed later, inventory the exact browser build, third-party notices and accompanying native libraries. |

## Licences that need attention / 需要留意的许可证

A scan of the locked environments of `main` on 2026-10-07 (the scan covers the worker environments and Pilot added after v0.3.0; offline: the installed distributions' metadata and licence files). It finds no GPL, AGPL, SSPL, non-commercial or unlicensed package among the direct and transitive packages of the core, agent and development sets, but these items are not plain permissive licences. They are installed or downloaded, not vendored; a Docker image, wheel or bundle that includes them must ship their licence texts (see the next section).

2026-10-07 对锁定环境做了离线扫描（读已安装发行包的元数据和许可证文件）：核心、agent 和开发依赖（含传递依赖）里没有 GPL、AGPL、SSPL、非商用或无许可证的包，但下列项目不是普通的宽松许可证。它们是安装或下载的，不随源码分发；包含它们的 Docker 镜像、wheel 或打包产物必须附带许可证文本（见下一节）。

| Item / 项目 | Terms / 条款 | Where / 位置 |
| --- | --- | --- |
| `certifi`, `tqdm` | MPL-2.0 (`tqdm`: MPL-2.0 AND MIT) | Core Python environment; also all worker environments / 核心及各 worker 环境 |
| `opencv-python-headless` 4.14.0.94 (core; the worker environments carry their own copies: 4.11.0.86 in SAM3, 5.0.0.93 in segmentation) | Apache-2.0 wheel that bundles FFmpeg libraries (LGPL-2.1-or-later), libvpx, libaom, dav1d, OpenSSL and others; see the wheel's `LICENSE-3RD-PARTY.txt` | Core Python environment / 核心环境 |
| `numpy` (core and worker environments) | The wheels bundle `libgfortran` (GPL-3.0 with the GCC runtime exception) and `libquadmath` (LGPL-2.1-or-later). `uv.lock` locks numpy 2.4.6 and, for Python 3.12 and later, 2.5.3 | Core Python environment / 核心环境 |
| `@img/sharp-libvips-*` | LGPL-3.0-or-later: prebuilt libvips and its libraries, pulled in by Next.js's optional `sharp` image optimiser (`@img/sharp-*` itself is Apache-2.0). LEVI does not rely on image optimisation, but the Dockerfile copies the whole `node_modules` | Frontend / 前端 |
| `lightningcss`, `axe-core` | MPL-2.0, development-only; shipped in the image because the Dockerfile copies the whole `node_modules` including development packages | Frontend / 前端 |
| `caniuse-lite` | CC-BY-4.0 (browser-support data; attribution required on redistribution; its LICENSE stays in `node_modules`) | Frontend / 前端 |
| `webgl-constants` | `package.json` has no `license` field; its LICENSE file is MIT (Copyright 2019 Tim van Scherpenzeel) | Frontend (via `@react-three/drei`) / 前端 |
| NVIDIA CUDA runtime wheels (`nvidia-*-cu12`: cuBLAS, cuDNN, cuFFT, cuRAND, cuSOLVER, cuSPARSE, cuSPARSELt, nvJitLink, cuda-runtime, cuda-nvrtc, cuda-cupti, cuFile, nvshmem; and `cuda-bindings`) | NVIDIA's own licences (proprietary; they are not open source). The metadata of the locked wheels gives `nvidia-nccl-cu12` as BSD-3-Clause and `nvidia-nvtx-cu12` as Apache-2.0 | Installed with the CUDA 12.8 Torch wheels in the SAM3, segmentation and RECAP worker environments / 三个 worker 环境 |
| PyAV 16.1.0 (RECAP worker) and 18.1.0 (segmentation worker), and their wheel contents | PyAV is BSD-3-Clause; its wheels bundle FFmpeg libraries including GPL-2.0-or-later `libx264`/`libx265` and LGPL libraries. The worker only decodes video | RECAP value and segmentation worker environments / RECAP 与分割 worker 环境 |
| `@anthropic-ai/claude-agent-sdk` (0.3.274), `@openai/codex` (0.154.0) | Transitive packages of the optional Pilot adapters: the first is under Anthropic's terms (proprietary), the second is Apache-2.0. They are installed on the user's machine, not redistributed by LEVI; read each package's terms before bundling Pilot | `integrations/pilot` / Pilot 集成 |

Not covered by an offline scan: 67 optional other-platform binaries in `bun.lock` (for example `@img/sharp-*`, `@next/swc-*`, `lightningcss-*` for other systems) and the Pilot packages' own `node_modules` (not installed in the source checkout). Run the scan again on the real artifact before a bundled release.

离线扫描没有覆盖：`bun.lock` 里 67 个其他平台的可选二进制包，以及 Pilot 包自己的 `node_modules`（源码检出里没装）。发布打包产物前，对真实产物重新扫描。

## Generate and maintain distribution notices / 生成与维护分发清单

Before a Docker, PyPI (sdist/wheel), executable or other bundled release:

1. Build the exact candidate for every supported target from its release commit. Record lockfile hashes, platform, build tool versions, base-image digests and artifact hashes. Refresh this source inventory when dependencies, assets or provenance change.
2. Generate a machine-readable dependency inventory/SBOM from the **actual artifact and build environment**. Include direct/transitive packages, extras, optional/native dependencies, compiled/vendored code, interpreters, OS packages, codecs, fonts, icons and other redistributed assets. Mark build-only components separately; do not omit a development dependency that was copied into the final artifact.
3. For each included component, record name, exact version/revision, origin, license expression, copyright holder/notices, license-text locations, local modifications and whether it is bundled or only downloaded at runtime. Cross-check scanner output against package license files and bundled-library notices. Missing or conflicting terms remain unresolved until reviewed; do not silently label them MIT or Apache-2.0.
4. Generate and review the matching `THIRD_PARTY_NOTICES.md` plus complete applicable license/NOTICE texts. Include the required materials inside the distributed wheel/sdist/image/binary bundle and alongside release downloads. Preserve any required source or relinking materials for the exact redistributed build. An SBOM or a table of license names alone does not replace these materials.
5. Inspect the final archive/image contents to verify that the notices and referenced files are present. Record artifact hashes and the review result in the release evidence. Repeat after dependency, base-image, bundling or build-option changes.

未来正式分发前，按实际产物逐一生成机器可读清单，核对传递依赖及原生库，并将完整许可证和适用 NOTICE 随产物交付。对扫描器无法识别的条目保留待核对状态，不能只凭直接依赖表宣称分发清单完整。

This procedure is a release requirement documented in [RELEASING](docs/RELEASING.md); it is not an automated license gate in the current CI. No Docker/PyPI/binary redistribution inventory is claimed complete by this source-only update.

### SAM3 integration dependencies

The SAM3 worker declares its own uv environment and is intentionally absent from the core uv.lock. It adds huggingface-hub for runtime download from the 1038lab/sam3 mirror. Its exact Torch/torchvision wheels, CUDA runtime, transitive dependencies, native libraries and model checkpoint must be inventoried from the actual environment before publishing a Docker/PyPI/binary artifact. The source release does not claim that inventory is complete.

### Fast segmentation worker dependencies

The fast segmentation worker (`integrations/segmentation`) has its own uv environment and lock, absent from the core uv.lock: Torch and torchvision (CUDA 12.8 wheels), RF-DETR `rfdetr[train]==1.11.0` (Apache-2.0; only the N/S/M segmentation variants, whose COCO weights are downloaded at first use under Apache-2.0 — the XL/2XL variants carry another licence and are never used), supervision (MIT, ByteTrack), pycocotools (BSD-2-Clause), faster-coco-eval and torch-hungarian (Apache-2.0), OpenCV headless (Apache-2.0), nvidia-ml-py (BSD-3-Clause), numpy and pyarrow. Transitive dependencies with their own terms, from the installed packages' metadata: roboflow 1.5.1 (Apache-2.0), hotcoco 1.0.1 (MIT), vernier 0.5.4 (MIT OR Apache-2.0), simplejpeg (MIT) and ultrafast-pycocotools (BSD-2-Clause), pulled in by RF-DETR; PyAV 18.1.0 (`av`, BSD-3-Clause), pulled in by supervision, whose wheels bundle FFmpeg shared libraries under their own licenses (libavcodec and the other FFmpeg libraries report LGPL-3.0-or-later; the bundled libx264 and libx265 are GPL-2.0-or-later, and codec libraries such as libvpx, dav1d, SVT-AV1, opus and LAME have their own terms). The worker decodes video with OpenCV and does not call PyAV; redistributing the worker environment means redistributing those FFmpeg libraries, so check their licenses as for the system FFmpeg above. No AGPL or non-commercial package is part of it. Students distilled in LEVI stay in the user's workspace; the SAM3 teacher that labels their training frames is covered by the SAM License (see above).

### RECAP value worker dependencies

The RECAP value worker (`integrations/recap_value`) has its own uv environment and lock, absent from the core uv.lock: Torch (CUDA 12.8 wheels), transformers 4.53.2 (Apache-2.0, patched in place by `setup.sh`), tokenizers, safetensors, sentencepiece, PyAV (BSD-3-Clause; its wheels bundle FFmpeg libraries under their own licenses), numpy and pyarrow. Value-model checkpoints and the SigLIP2 / Gemma3 base models and tokenizer are user-supplied under their own terms (Gemma models are subject to the Gemma terms of use) and are never committed.

## Optional Pilot integration

`integrations/pilot/package.json` and `bun.lock` pin
`@agentclientprotocol/codex-acp` 1.12.0 and
`@agentclientprotocol/claude-agent-acp` 0.79.0 (Apache-2.0 adapter packages).
Sources: https://github.com/agentclientprotocol/codex-acp and
https://github.com/agentclientprotocol/claude-agent-acp.
Their runtime/SDK dependencies retain their own licenses and service terms;
the adapter license does not relicense Codex/Claude binaries or model services.
Dependencies install locally and are not vendored in LEVI. Generate the complete
locked transitive license inventory before distributing a bundled binary/image.
Happy and OpenCode were reviewed for interaction/architecture only; no code,
assets or hosted services from those projects are included.


## Optional local inference integration (unreleased)

LEVI's Ollama protocol/process adapter is original code. It does not vendor the
Ollama executable or Qwen weights. Ollama is separately installed by the user
([source, MIT](https://github.com/ollama/ollama)); each selected model remains
subject to its own license ([Qwen3.5-4B model card](https://huggingface.co/Qwen/Qwen3.5-4B),
Apache-2.0). Capture the installed service version, full model digest, template and
quantization before distributing a prepared model bundle. No such binary/model
bundle is created by this change. Existing Python and Bun locks are unchanged.
