"""Local HTTP service for datasets, review, conversion, diagnostics and annotations."""

import os
import re
import shutil
from contextlib import asynccontextmanager
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from . import children, jobs, links
from .agent.store import StoreUnavailable
from .auth import hub_token, token
from .catalog import (
    DEMOS,
    aliases,
    atomic,
    canonical_id,
    display_name,
    known,
    local_root,
    read,
    register,
    remove_entry,
    resolve_name,
    review_path,
    with_base,
)
from .conversion import registry
from .conversion.options import Options
from .describe import describe
from .diagnostics import CHECKS
from .paths import CACHE, PROJECT, ROOT, STATE, configure, inside
from .revision import dataset_revision
from .sync import SYNC

configure()
from backend.app import app as annotation_app


@asynccontextmanager
async def lifespan(app):
    # Workers left running by a service that was killed rather than stopped.
    children.reclaim()
    jobs.recover_interrupted()
    from .pool import jobs as pool_jobs

    pool_jobs.recover_interrupted()
    from .agent.store import Store

    Store(STATE).recover()
    from .harness.closure import sweep

    # Runs that ended while no process was closing them still get their
    # ledger, cost profile and triage.
    try:
        sweep(Store(STATE))
    except Exception:
        import logging

        logging.getLogger("levi").exception("closing finished runs at startup failed")
    from .agent.pilot import recover
    from .agent.runtime import Workbench

    recover(Workbench(STATE))
    from .segmentation.live import discard_orphans

    # Unsaved live-overlay rows of a service that was killed.
    discard_orphans()
    marker = STATE / "server.pid"
    marker.write_text(str(os.getpid()))
    SYNC.start()
    from .samples import on_service_start

    # A new workspace's DROID test sample, or one a stopped service left
    # half-downloaded; a background worker, never a wait here.
    on_service_start()
    from .inference.gpu import Watch

    # Off-peak GPU: unload the local model the moment someone else computes.
    gpu_watch = Watch(Store(STATE), workbench=Workbench(STATE)).start()
    from .live import resumer

    # A live workspace only: the person's runs the live gate stopped go on by
    # themselves once it has stayed open (None, and no thread, anywhere else).
    gate_resumer = resumer.start(ROOT, lambda: (Store(STATE), Workbench(STATE)))
    from .marvel0 import stack_api

    # The product LEVI only: the health monitor M runs while the arm stack
    # runs (None, and no thread, in any other instance).
    monitor_auto = stack_api.start_auto()
    from .marvel0 import aeri_activity

    # A hosted AERI terminal D that outlived the previous service has lost its
    # keyboard: it is sent one Ctrl+C and watched (nothing, in any other
    # workspace). Never stops the service from starting.
    aeri_activity.adopt_on_start()
    try:
        yield
    finally:
        # First, before anything else stops: a hosted terminal D gets the Stop a
        # person presses and the time for its 7/7 wrap-up (up to about 130 s;
        # ``levi stop`` refuses while one runs, so this is a forced stop, a
        # SIGTERM of the unit or a restart). What is left after the wait is the
        # launcher's hang-up chain. Never a bare kill.
        aeri_activity.shutdown_hosted()
        from .marvel0 import preview

        # The camera preview lets the cameras go while this process can still
        # wait for its worker to exit (children.stop_owned below is the backstop).
        preview.shutdown()
        if monitor_auto:
            monitor_auto.close()
        if gate_resumer:
            gate_resumer.close()
        gpu_watch.close()
        SYNC.stop()
        from .agent.runtime import stop

        stop()
        from .agent.pilot import shutdown

        shutdown()
        jobs.stop_workers()
        pool_jobs.stop_workers()
        from .segmentation import live as segmentation_live

        # Stop live overlays and discard their unsaved rows: saving needs an
        # annotation transaction, which shutdown does not open (a live view
        # saves when the page stops it or it goes idle).
        segmentation_live.stop_all()
        # Whatever is still running in a group this service started (a SAM3
        # worker, most of all, which holds the GPU).
        children.stop_owned()
        if marker.exists() and marker.read_text() == str(os.getpid()):
            marker.unlink()


app = FastAPI(title="LEVI", version="0.3.0", lifespan=lifespan)
from .agent.api import router as agent_router

app.include_router(agent_router)
from .agent.pilot_api import router as pilot_router

app.include_router(pilot_router)
from .inference.api import router as inference_router

app.include_router(inference_router)
from .live.api import router as live_router

app.include_router(live_router)
from .automatic.api import router as automatic_router

app.include_router(automatic_router)
from .automatic.campaign.api import router as campaign_router

app.include_router(campaign_router)
from .dataset_api import router as dataset_router

app.include_router(dataset_router)
from .pool.api import router as pool_router

app.include_router(pool_router)
from .marvel0.api import router as marvel0_router

app.include_router(marvel0_router)
from .robot_studio.api import router as robot_studio_router

app.include_router(robot_studio_router)
from .marvel0.speech_api import router as marvel0_speech_router

app.include_router(marvel0_speech_router)


@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
def api_landing():
    # A fixed launcher-provided destination avoids trusting Host/forwarded headers.
    target = os.environ.get("LEVI_FRONTEND_URL", "http://127.0.0.1:7860")
    parsed = urlsplit(target)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username
        or parsed.password
    ):
        target = "http://127.0.0.1:7860"
    target = escape(target, quote=True)
    return HTMLResponse(f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>LEVI · API service</title><link rel="icon" href="/favicon.ico">
<style>body{{margin:0;background:#10211c;color:#eeeadd;font:17px/1.65 system-ui,sans-serif;display:grid;min-height:100vh;place-items:center}}
main{{max-width:680px;margin:24px;padding:36px;border:1px solid #496153;border-radius:20px}}
a{{display:inline-block;background:#c4ec78;color:#10211c;padding:12px 20px;border-radius:10px;overflow-wrap:anywhere}}
code{{color:#c4ec78}}small{{color:#bdc9bc}}</style></head>
<body><main><small>LEVI / ROBOT DATA ATELIER</small>
<h1>This is the LEVI API service</h1><p>这是 LEVI 的内部 API 服务，不是数据集工作台。</p>
<p>Open the Web UI to browse, annotate and convert datasets:<br>请打开网页入口浏览、标注和转换数据：</p>
<a href="{target}">Open LEVI / 打开 LEVI · {target}</a>
<p>Start both services / 完整启动：<code>uv run levi</code></p>
<small>For remote access, forward the Web UI port, not the API port.<br>
远程访问请将网页端口转发到前端，而非 API 端口。</small>
</main></body></html>""")


@app.api_route("/favicon.ico", methods=["GET", "HEAD"], include_in_schema=False)
def api_icon():
    return FileResponse(PROJECT / "src/app/icon.svg", media_type="image/svg+xml")


@app.get("/api/levi/health")
def health():
    return {
        "service": "levi-api",
        "status": "ok",
        **(
            {"instance": os.environ["LEVI_CORE_INSTANCE"]}
            if os.getenv("LEVI_CORE_INSTANCE")
            else {}
        ),
    }


@app.middleware("http")
async def local_request(request: Request, call_next):
    # Single-user localhost service. Reject browser cross-origin write attempts.
    origin = request.headers.get("origin")
    if (
        request.method not in ("GET", "HEAD", "OPTIONS")
        and origin
        and origin.rstrip("/")
        not in {
            os.getenv("LEVI_FRONTEND_URL", "http://127.0.0.1:7860").rstrip("/"),
            str(request.base_url).rstrip("/"),
        }
    ):
        return JSONResponse(
            {"detail": "Cross-origin writes are disabled"}, status_code=403
        )
    from .agent.legacy import expected_revision
    from .agent.security import external_principal

    auth = request.headers.get("authorization", "")
    agent_api = request.url.path.startswith("/api/levi/agent/v1/")
    # A Bearer token is only claimed to be a LEVI Agent credential on the Agent
    # API. Everywhere else the browser may be carrying someone else's -- a
    # signed-in Hugging Face session attaches one to every dataset request --
    # and refusing those would lock the web UI out of its own local datasets.
    agent_credential = False
    if auth.startswith("Bearer "):
        try:
            external_principal(auth[7:])
            agent_credential = True
        except PermissionError:
            if agent_api:
                return JSONResponse(
                    {"detail": "Invalid LEVI Agent credential"}, status_code=401
                )
        if agent_credential and not agent_api:
            return JSONResponse(
                {"detail": "External agents must use scoped capabilities"},
                status_code=403,
            )
    ui_secret = os.getenv("LEVI_UI_TOKEN")
    if (
        ui_secret
        and not agent_credential
        and request.url.path not in {"/", "/favicon.ico", "/api/levi/health"}
    ):
        import secrets

        if not secrets.compare_digest(
            request.headers.get("x-levi-ui-token", ""), ui_secret
        ):
            return JSONResponse(
                {"detail": "Use the LEVI Web UI or a scoped Agent token"},
                status_code=401,
            )
    revision_context = expected_revision.set(
        request.headers.get("x-levi-annotation-revision")
    )
    context = hub_token.set(request.cookies.get("hf_access_token"))
    try:
        return await call_next(request)
    except ValueError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=400)
    finally:
        hub_token.reset(context)
        expected_revision.reset(revision_context)


@app.exception_handler(ValueError)
async def value_error(request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(StoreUnavailable)
async def store_unavailable(request, exc):
    return JSONResponse(
        {"detail": "The live workspace's store is busy; try again in a moment"},
        status_code=503,
    )


@app.exception_handler(PermissionError)
async def permission_error(request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=403)


from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError


@app.exception_handler(RequestValidationError)
async def agent_validation_error(request, exc):
    if request.url.path.startswith("/api/levi/agent/"):
        return JSONResponse(
            {"detail": "Invalid Agent request; check the capability schema"},
            status_code=422,
        )
    return await request_validation_exception_handler(request, exc)


class Register(BaseModel):
    path: str
    # A raw capture only: build its browsing view again even though the
    # capture did not change (a view built by an older LEVI; views.py).
    rebuild_view: bool = False


class Review(BaseModel):
    repo_id: str
    flagged: list[int] = Field(default_factory=list, max_length=100000)
    notes: str = Field(default="", max_length=20000)


class JobPlan(BaseModel):
    stage: str
    source: str
    fps: float = Field(default=10, ge=1, le=240)
    source_fps: float = Field(default=30, ge=1, le=240)
    options: Options = Field(default_factory=Options)
    # Optional caller-chosen output directory (still confined to
    # LEVI_WORKSPACE); omit for `<source>_<target>_<timestamp>/` directly
    # under LEVI_WORKSPACE, like every other dataset.
    output: str | None = None


class Diagnostic(BaseModel):
    repo_id: str
    max_episodes: int = Field(default=20, ge=0, le=10000)
    checks: list[str] = Field(default_factory=lambda: CHECKS.copy())
    decode_video: bool = False


@app.get("/api/levi/catalog")
def catalog():
    return {
        "demos": DEMOS,
        # Each entry with what it is and what LEVI can do with it.
        "local": [_entry(item) for item in known().values()],
        # Read-only links to other workspaces (the live service's): what is
        # linked, so the page can say where those datasets come from.
        "linked": links.status(),
        "sync": {"enabled": SYNC.interval > 0, "last_scan": SYNC.last_scan},
        # Legacy hash ids → current names, so the UI can carry over state
        # (e.g. flagged episodes) stored under an old id.
        "aliases": aliases(),
        "workspace": str(ROOT),
        "conversion_available": bool(
            shutil.which("ffmpeg") and shutil.which("ffprobe")
        ),
        "conversion_engine": "levi.builtin.v1",
        "stages": jobs.STAGES,
    }


@app.post("/api/levi/catalog")
def add_dataset(payload: Register):
    """A LeRobot dataset is registered directly; a raw capture gets a
    browsing view built in the background (``view_status``), again on
    ``rebuild_view`` (an unchanged capture's view is otherwise reused, and
    reported as ``view_outdated`` when an older LEVI built it)."""
    root = inside(payload.path)
    if (root / "meta/info.json").exists():
        return register(payload.path)
    from .views import request

    return request(root, rebuild=payload.rebuild_view)


def _entry(item: dict) -> dict:
    """A catalog entry as the UI sees it: what it is, and its live revision
    (read from disk now, so it is current even between sync scans)."""
    item = with_base(item)
    root = item.get("view") if item.get("kind") == "raw" else item.get("path")
    live = dataset_revision(Path(root)) if root and Path(root).exists() else None
    return {
        **item,
        "format": describe(item),
        "revision": live,
        "local_file_management": True,
    }


@app.get("/api/levi/catalog/{name}")
def catalog_entry(name: str):
    """One dataset; polled by an open viewer to notice changes on disk."""
    try:
        resolved = resolve_name("local/" + name)
    except ValueError:
        resolved = None
    item = known().get(resolved) if resolved else None
    if item is None:
        raise HTTPException(404, "Dataset is not registered (it may have been removed)")
    return _entry(item)


@app.delete("/api/levi/catalog/{name}")
def remove_dataset(name: str):
    """Unregister a dataset. Files on disk, annotations and reviews stay."""
    links.refuse_write(name)
    removed = remove_entry(name)
    if removed is None:
        raise HTTPException(404, "Dataset is not registered")
    return {"removed": name}


class NamespaceCreate(BaseModel):
    namespace: str = Field(min_length=1, max_length=64)


@app.get("/api/levi/catalog/{name}/namespaces")
def list_namespaces(name: str):
    """Namespaces of a dataset: one source, separate products per experiment."""
    from .catalog import namespaces

    return {"base": name, "namespaces": [_entry(i) for i in namespaces(name)]}


@app.post("/api/levi/catalog/{name}/namespaces")
def add_namespace(name: str, payload: NamespaceCreate):
    """Create (or return) ``<name>--<namespace>``; nothing is copied."""
    from .catalog import create_namespace

    try:
        return _entry(create_namespace(name, payload.namespace))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/levi/samples")
def samples_status():
    from . import samples

    return samples.status()


class SampleDraw(BaseModel):
    size: int = Field(default=500, ge=1, le=5000)
    workers: int | None = Field(default=None, ge=1, le=8)


@app.post("/api/levi/samples/droid_raw")
def samples_draw(body: SampleDraw | None = None):
    """Draw (or resume) a DROID raw test sample in the background."""
    from . import samples

    body = body or SampleDraw()
    try:
        draw = samples.start(body.size, body.workers, reason="requested")
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"draw": draw, **samples.status()}


@app.post("/api/levi/samples/droid_raw/cancel")
def samples_cancel(discard: bool = False):
    """Stop a background draw; ``?discard=true`` also deletes its partial folder."""
    from . import samples

    try:
        result = samples.cancel(discard)
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {**result, **samples.status()}


@app.get("/api/levi/sync")
def sync_status():
    return SYNC.status()


@app.post("/api/levi/sync")
def sync_now():
    """Scan the workspace now instead of waiting for the next interval."""
    return {"changes": SYNC.scan(), **SYNC.status()}


@app.api_route("/api/levi/files/{slug}/{path:path}", methods=["GET", "HEAD"])
def dataset_file(slug: str, path: str):
    root = local_root("local/" + slug)
    # The route parameter is already URL-decoded. Check components before
    # Path/resolve can erase traversal, including private runs under assets.
    assets = {"meta", "data", "videos", "images"}
    parts = path.split("/")
    if parts[0] not in assets or any(p in {".", "..", ".aeri"} for p in parts):
        raise HTTPException(403, "Not a dataset asset")
    try:
        full = inside(path, root)
        relative = full.relative_to(root.resolve())
    except (ValueError, OSError) as exc:
        raise HTTPException(403, "Not a dataset asset") from exc
    # Allow links between public asset directories, but never links into a
    # private sidecar tree, including a registered root already inside one.
    if not relative.parts or relative.parts[0] not in assets or ".aeri" in full.parts:
        raise HTTPException(403, "Not a dataset asset")
    if full.suffix not in (
        ".json",
        ".jsonl",
        ".parquet",
        ".mp4",
        ".png",
        ".jpg",
        ".jpeg",
    ):
        raise HTTPException(403, "Not a dataset asset")
    if not full.is_file():
        raise HTTPException(404, "Asset not found")
    # Starlette FileResponse implements HEAD and byte Range requests. Files
    # can change while LEVI runs (levi/sync.py): browsers must revalidate
    # (cheap, via ETag/Last-Modified) instead of reusing a stale copy.
    return FileResponse(full, headers={"Cache-Control": "no-cache"})


@app.get("/api/levi/review")
def get_review(repo_id: str):

    home, key = links.target(display_name(repo_id, None), STATE)
    response = JSONResponse(
        read(review_path(repo_id), {"repo_id": repo_id, "flagged": [], "notes": ""})
    )
    from .agent.store import ReadStore

    response.headers["X-LEVI-Annotation-Revision"] = ReadStore(home).head(key)
    return response


@app.post("/api/levi/review")
def save_review(payload: Review):
    from .agent.legacy import expected_revision, transaction
    from .agent.store import dataset_lock

    if any(ep < 0 for ep in payload.flagged):
        raise ValueError("Episode IDs must be non-negative")
    home, name = links.target(display_name(payload.repo_id, None), STATE)
    with (
        dataset_lock(home, name),
        transaction(home, name, expected=expected_revision.get()) as revision,
    ):
        value = {**payload.model_dump(), "repo_id": canonical_id(payload.repo_id)}
        value["flagged"] = sorted(set(value["flagged"]))
        atomic(review_path(payload.repo_id), value)
    response = JSONResponse(value)
    response.headers["X-LEVI-Annotation-Revision"] = revision
    return response


@app.get("/api/levi/review/export")
def export_review(repo_id: str):
    import json

    value = json.loads(get_review(repo_id).body)
    value["schema"] = "levi.review.v1"
    value["excluded_episode_ids"] = value["flagged"]
    return JSONResponse(
        value,
        headers={"Content-Disposition": 'attachment; filename="levi-review.json"'},
    )


@app.post("/api/levi/jobs/plan")
def plan(payload: JobPlan):
    job = jobs.plan(
        payload.stage,
        payload.source,
        payload.fps,
        payload.source_fps,
        # Only what the caller set, so the target's defaults fill the rest.
        payload.options.model_dump(exclude_unset=True),
        payload.output,
    )
    atomic(STATE / "jobs" / (job["id"] + ".json"), job)
    return job


@app.post("/api/levi/jobs/{job_id}/run")
def run_job(job_id: str):
    if not re.fullmatch(r"[\w-]+", job_id):
        raise ValueError("Invalid job ID")
    job = read(STATE / "jobs" / (job_id + ".json"), None)
    if not job:
        raise HTTPException(404, "Plan not found")
    return jobs.launch(job)


@app.get("/api/levi/jobs")
def list_jobs():
    result = []
    paths = [p for p in (STATE / "jobs").glob("*.json") if p.name.count(".") == 1]
    for path in sorted(paths, reverse=True)[:50]:
        try:
            value = read(path, {})
        except ValueError:
            continue  # a just-reserved id whose plan isn't written yet
        progress = path.with_suffix(".progress.json")
        if progress.exists():
            try:
                value["progress"] = read(progress, None)
            except ValueError:
                pass  # replaced atomically; a failed read is only a race
        log = path.with_suffix(".log")
        if log.exists():
            with log.open("rb") as stream:
                stream.seek(max(0, log.stat().st_size - 32000))
                value["log"] = stream.read().decode("utf-8", errors="replace")
        result.append(value)
    return result


@app.get("/api/levi/convert/formats")
def convert_formats():
    """Supported inputs, outputs, their combinations, and known gaps."""
    return registry.capabilities()


class Inspect(BaseModel):
    source: str
    options: Options = Field(default_factory=Options)


@app.post("/api/levi/convert/inspect")
def convert_inspect(payload: Inspect):
    """Start an inspection job: format detection, the requirement checklist
    and per-target compatibility, with progress (hundreds of ffprobe calls
    on a large capture). Poll /api/levi/jobs for the result."""
    options = payload.options.model_dump(exclude_unset=True)
    job = jobs.plan(
        "inspect",
        payload.source,
        payload.options.fps,
        payload.options.source_fps,
        options,
    )
    atomic(STATE / "jobs" / (job["id"] + ".json"), job)
    return jobs.launch(job)


@app.post("/api/levi/diagnostics")
def diagnostics(payload: Diagnostic):
    if set(payload.checks) - set(CHECKS):
        raise ValueError("Unknown diagnostic check")
    root = local_root(payload.repo_id)
    if root is None:
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", payload.repo_id):
            raise ValueError("Invalid Hub dataset ID")
        import httpx
        from huggingface_hub import HfApi, snapshot_download
        from huggingface_hub.errors import (
            DisabledRepoError,
            HfHubHTTPError,
            OfflineModeIsEnabled,
            RepositoryNotFoundError,
        )
        from huggingface_hub.utils import filter_repo_objects

        from .auth import credential_scope
        from .hub_snapshots import snapshot

        # Metadata plus parquet; video download is explicit and can be large.
        patterns = ["meta/**", "data/**/*.parquet"]
        if payload.decode_video:
            patterns.append("videos/**")
        # Every diagnostic asks the Hub, with the caller's credential, which commit
        # is current and how large the files are: a changed dataset is a new
        # snapshot, and a credential without access fails here as before.
        credential = token()
        try:
            info = HfApi().dataset_info(
                payload.repo_id, token=credential, files_metadata=True
            )
        except (OfflineModeIsEnabled, httpx.TransportError, HfHubHTTPError) as error:
            # Hub unreachable or failing (offline mode, network, 429, 5xx): like
            # before, an earlier download is inspected as it is. Access errors
            # (401, 403, 404, gated, disabled) are re-raised even when an
            # earlier download exists.
            old = CACHE / payload.repo_id.replace("/", "__")
            if isinstance(error, HfHubHTTPError):
                status = error.response.status_code
                reason = f"HTTP {status}"
                down = (status == 429 or status >= 500) and not isinstance(
                    error, (RepositoryNotFoundError, DisabledRepoError)
                )
            else:
                reason, down = type(error).__name__, True
            if not down or not (old / "meta" / "info.json").is_file():
                raise
            report = _inspect(payload, old)
            report["cache_note"] = f"Hub unreachable ({reason}): inspected {old}"
            return report
        files = filter_repo_objects(
            info.siblings or [], allow_patterns=patterns, key=lambda s: s.rfilename
        )

        def download(folder):
            snapshot_download(
                payload.repo_id,
                token=credential,
                repo_type="dataset",
                revision=info.sha,
                local_dir=folder,
                allow_patterns=patterns,
            )

        # A size-limited cache (levi/hub_snapshots.py): the snapshot stays leased
        # while it is inspected, and old ones are evicted instead of piling up.
        with snapshot(
            payload.repo_id,
            patterns,
            download,
            CACHE,
            revision=info.sha,
            sizes=[s.size for s in files],
            listed=len(info.siblings or []),
            scope=credential_scope(credential),
        ) as (folder, note):
            report = _inspect(payload, folder)
            if note:
                report["cache_note"] = note
            return report
    return _inspect(payload, root)


def _inspect(payload: Diagnostic, root):
    from .harness.quality import inspect

    # The same inspection MCP's quality.inspect runs; the report is kept with
    # the dataset, one per hour, instead of overwriting a single file.
    return inspect(
        STATE,
        display_name(payload.repo_id, None),
        root,
        repo_id=canonical_id(payload.repo_id),
        checks=payload.checks,
        max_episodes=payload.max_episodes,
        decode_video=payload.decode_video,
    )


# ------------------------------------------------------------ training manifest
# Which frames of a dataset enter a learner's loss (levi/training_manifest.py,
# docs/TRAINING_MANIFEST.md). Always written under the workspace's exports.


class TrainingManifest(BaseModel):
    # An unknown field is a 422, never ignored: pydantic's default would drop
    # `tempo` or `prompt_template` and answer 200 with a manifest that has
    # neither. This body takes the operation's parameters and the scope only;
    # the tempo step and the prompt template are on the command line and in
    # build() (docs/TRAINING_MANIFEST.md).
    model_config = ConfigDict(extra="forbid")

    repo_id: str
    operation: str
    params: dict[str, float | str] = Field(default_factory=dict)
    tasks: list[str] | None = None
    episodes: list[int] | None = Field(default=None, max_length=100000)
    anchored_run: str | None = Field(default=None, max_length=128)
    anchored_tasks: list[str] | None = None
    allow_candidate_anchored: bool = False
    recap_revision: str | None = Field(default=None, max_length=64)
    allow_stale: bool = False


@app.get("/api/levi/manifest/operations")
def manifest_operations():
    from .training_manifest import operations

    return {"operations": operations()}


@app.get("/api/levi/manifest")
def manifest_list(repo_id: str):
    from .training_manifest import listing

    return {"manifests": listing(repo_id)}


@app.post("/api/levi/manifest")
def manifest_build(payload: TrainingManifest):
    from .training_manifest import build

    # A manifest is written under this workspace's exports from this
    # workspace's labels and reviews: a live dataset's are in its own.
    links.refuse_write(display_name(payload.repo_id, None))
    result = build(
        payload.repo_id,
        payload.operation,
        payload.params,
        tasks=payload.tasks,
        episodes=payload.episodes,
        anchored_run=payload.anchored_run,
        anchored_tasks=payload.anchored_tasks,
        allow_candidate_anchored=payload.allow_candidate_anchored,
        recap_revision=payload.recap_revision,
        allow_stale=payload.allow_stale,
    )
    # The per-episode table stays in manifest.json on disk.
    return {k: v for k, v in result.items() if k != "episodes"}


# ------------------------------------------------------------ report
# A read-only view of LEVI_REPORT_DIR (levi/report.py); the page polls
# /version and refetches the document only when it changed.


@app.get("/api/levi/report")
def report(request: Request, lang: str = "en"):
    from . import report as technical_report

    marker = technical_report.version(lang)
    headers = {"ETag": marker["etag"], "Cache-Control": "no-cache"}
    if request.headers.get("if-none-match") == marker["etag"]:
        return Response(status_code=304, headers=headers)
    return JSONResponse(technical_report.load(lang), headers=headers)


@app.get("/api/levi/report/version")
def report_version(lang: str = "en"):
    from . import report as technical_report

    return JSONResponse(
        technical_report.version(lang), headers={"Cache-Control": "no-store"}
    )


@app.api_route("/api/levi/report/assets/{path:path}", methods=["GET", "HEAD"])
def report_asset(path: str):
    from . import report as technical_report

    try:
        full, kind = technical_report.asset(path)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    return FileResponse(
        full,
        media_type=kind,
        headers={
            "Cache-Control": "no-cache",
            "X-Content-Type-Options": "nosniff",
            # An SVG opened on its own must not run script in LEVI's origin.
            "Content-Security-Policy": "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; sandbox",
        },
    )


app.mount("/annotations", annotation_app)
