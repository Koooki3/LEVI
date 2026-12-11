"use client";
import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { ArrowUpRight, Trash2 } from "lucide-react";
import {
  Button,
  Checkbox,
  ConfirmDialog,
  Dialog,
  Icon,
  useToast,
} from "@/components/ds";
import { useLocale } from "@/components/levi-locale";
import { leviRequest } from "@/components/levi-api";
import type { LiveLink } from "./embedding";

export type ManagementRequest = <T>(
  method: "POST" | "DELETE",
  path: string,
  body: unknown,
) => Promise<T>;

export interface DeletionPlan {
  schema?: string;
  confirmation?: string;
  ready_for_deletion?: boolean;
  identity?: {
    root: string;
    group: string;
    task_folder: string;
    session_id: string;
    run_id: string;
  };
  source_files?: string[];
  source_candidates?: string[];
  derived?: {
    exclusive: { kind: string; path: string }[];
    member_updates: {
      kind: string;
      path: string;
      remove_indices: number[];
      retain_indices: number[];
    }[];
    retained: { kind?: string; path: string; reason: string }[];
    pending: string[];
    reason?: string;
  };
  retained?: { kind?: string; path: string; reason: string }[];
  blockers?: string[];
  files: number;
  bytes: number;
  paths: string[];
}

export type LiveDeletionTarget =
  | {
      kind: "session";
      root: string;
      group: string;
      task_folder: string;
      session_id: string;
      run_id?: string | null;
    }
  | { kind: "dataset"; name: string };

function deletionRequest(target: LiveDeletionTarget, deleteFiles: boolean) {
  if (target.kind === "session") {
    return {
      path: "live/sessions",
      body: {
        root: target.root,
        group: target.group,
        task_folder: target.task_folder,
        session_id: target.session_id,
        ...(target.run_id
          ? { run_id: target.run_id, delete_data: deleteFiles }
          : {}),
      },
    };
  }
  return {
    path: `live/datasets/${encodeURIComponent(target.name)}`,
    body: { delete_files: deleteFiles },
  };
}

/** Machine codes of the data-deletion preview, with a sentence for the person. */
const SCOPE_CODES: Record<string, string> = {
  writer_descendants_not_verified:
    "Evaluation writers and their child processes are not verified as stopped",
  exclusive_derived_membership_not_implemented:
    "Removing exclusive derived members is not implemented",
  staging_and_recovery_not_implemented:
    "Staged removal and recovery are not connected",
  rescan_tombstones_not_implemented:
    "Protection against re-discovery after removal is not implemented",
  derived_membership_unverified:
    "Derived annotation, Value and analysis ownership could not be verified",
  annotation_publication_and_history_update_required:
    "Annotation publication history needs an update",
  shared_annotation_membership_update_required:
    "Shared annotation membership needs an update",
  value_payload_filter_and_publication_required:
    "Value tables need filtering and republishing",
  published_analysis_reference_update_required:
    "Published analysis references need an update",
  unknown_annotation_membership: "Annotation ownership is unknown",
  another_run: "Belongs to another run",
  another_episode: "Belongs to another episode",
  not_an_episode_directory: "Not an episode folder",
  exact_revision_application_pending: "Shared session record",
  shared_membership_update_pending: "Shared with other sessions",
  reference_and_manifest_ownership_verification_pending:
    "Published results not verified as owned by this session",
  shared_or_unknown_annotation_metadata:
    "Shared or unknown annotation metadata",
};

export function LiveDeleteButton({
  target,
  title,
  blocked,
  onChanged,
  request = leviRequest,
}: {
  target: LiveDeletionTarget | null;
  title: string;
  blocked?: string;
  onChanged?: () => void;
  request?: ManagementRequest;
}) {
  const { t } = useLocale();
  const toast = useToast();
  const [choose, setChoose] = useState(false);
  const [deleteFiles, setDeleteFiles] = useState(false);
  const [plan, setPlan] = useState<DeletionPlan | null>(null);
  const [busy, setBusy] = useState(false);
  const locked = useRef(false);
  const [error, setError] = useState("");
  const generation = useRef(0);
  const targetKey = JSON.stringify(target);
  const planKey = useRef("");
  const scopeKey = targetKey + ":" + deleteFiles;
  useEffect(() => {
    generation.current++;
    locked.current = false;
    setPlan(null);
    setChoose(false);
    setBusy(false);
    setError("");
  }, [targetKey]);
  // The object became unsafe to delete (a session started again, a pipeline
  // took work) while a dialog was open: that preview no longer holds.
  useEffect(() => {
    if (blocked && !locked.current) {
      setPlan(null);
      setChoose(false);
    }
  }, [blocked]);
  const label =
    target?.kind === "dataset" ? "Delete pipeline" : "Delete session";
  const reason =
    blocked ||
    (!target
      ? t("Deletion is unavailable: the session identity is missing.")
      : "");
  const consequence =
    target?.kind === "dataset"
      ? deleteFiles
        ? "The pipeline record, mirrored data and viewer files will be deleted. Original rollout files are kept; delete individual source episodes from the local viewer when needed."
        : "Only the pipeline record will be deleted. Mirrored data, viewer files and original rollout files are kept."
      : "Only the evaluation session record will be deleted. Its episodes, annotation pipeline and original rollout files are kept.";

  async function preview() {
    if (!target || locked.current) return;
    locked.current = true;
    setBusy(true);
    setError("");
    setPlan(null);
    planKey.current = "";
    const call = deletionRequest(target, deleteFiles);
    const current = ++generation.current;
    try {
      const result = await request<DeletionPlan>(
        "POST",
        `${call.path}/deletion-plan`,
        call.body,
      );
      if (current !== generation.current) return;
      if (target.kind === "session" && target.run_id && deleteFiles) {
        const identity = result.identity;
        if (
          !identity ||
          identity.root !== target.root ||
          identity.group !== target.group ||
          identity.task_folder !== target.task_folder ||
          identity.session_id !== target.session_id ||
          identity.run_id !== target.run_id ||
          result.ready_for_deletion !== false ||
          result.schema !== "levi.live.session-data-plan.v1" ||
          !Number.isSafeInteger(result.files) ||
          result.files < 0 ||
          !Number.isSafeInteger(result.bytes) ||
          result.bytes < 0 ||
          !Array.isArray(result.source_candidates) ||
          !result.source_candidates.every((path) => typeof path === "string") ||
          !result.derived ||
          !Array.isArray(result.derived.exclusive) ||
          !Array.isArray(result.derived.member_updates) ||
          !Array.isArray(result.derived.retained) ||
          !result.derived.exclusive.every(
            (row) => typeof row.path === "string",
          ) ||
          !result.derived.member_updates.every(
            (row) => typeof row.path === "string",
          ) ||
          !result.derived.retained.every((row) => typeof row.path === "string")
        ) {
          throw new Error(t("The deletion scope changed. Preview again."));
        }
      }
      planKey.current = scopeKey;
      setPlan({ ...result, paths: result.paths ?? result.source_files ?? [] });
      setChoose(false);
    } catch (e) {
      if (current === generation.current)
        setError(e instanceof Error ? e.message : String(e));
    } finally {
      if (current === generation.current) {
        locked.current = false;
        setBusy(false);
      }
    }
  }

  async function apply() {
    if (
      !target ||
      !plan ||
      !plan.confirmation ||
      plan.ready_for_deletion === false ||
      planKey.current !== scopeKey ||
      locked.current ||
      blocked
    )
      return;
    locked.current = true;
    setBusy(true);
    setError("");
    const call = deletionRequest(target, deleteFiles);
    const current = ++generation.current;
    try {
      const result = await request<{ cleanup_pending?: boolean }>(
        "DELETE",
        call.path,
        {
          ...call.body,
          confirmation: plan.confirmation,
        },
      );
      if (current !== generation.current) return;
      setPlan(null);
      const dataset = target.kind === "dataset";
      toast.show(
        result?.cleanup_pending
          ? {
              title: t(
                dataset
                  ? "Pipeline removed, but some files still need cleanup."
                  : "Session removed, but some files still need cleanup.",
              ),
              description: title,
              tone: "warning",
              duration: null,
            }
          : {
              title: t(dataset ? "Pipeline deleted" : "Session deleted"),
              description: title,
              tone: "success",
            },
      );
      onChanged?.();
    } catch (e) {
      if (current !== generation.current) return;
      setPlan(null);
      const message = e instanceof Error ? e.message : String(e);
      setError(message);
      // The inline text lives in the Actions menu, which may be closed now.
      toast.show({
        tone: "danger",
        title: t(
          target.kind === "dataset"
            ? "The pipeline was not deleted"
            : "The session was not deleted",
        ),
        description: message,
        duration: null,
      });
    } finally {
      if (current === generation.current) {
        locked.current = false;
        setBusy(false);
      }
    }
  }

  return (
    <>
      <Button
        variant="ghost"
        size="sm"
        icon={Trash2}
        disabled={!!reason}
        loading={busy}
        aria-label={`${t(label)}: ${title}`}
        onClick={() => {
          setError("");
          if (
            target?.kind === "dataset" ||
            (target?.kind === "session" && target.run_id)
          ) {
            setDeleteFiles(false);
            setChoose(true);
          } else void preview();
        }}
      >
        {t(label)}
      </Button>
      {reason && <span className="pg-live-action-note">{reason}</span>}
      {error && !choose && (
        <span className="pg-live-action-note pg-live-bad" role="alert">
          {error}
        </span>
      )}
      <Dialog
        container={typeof document === "undefined" ? undefined : document.body}
        open={choose}
        title={`${t(label)}: ${title}`}
        onClose={() => {
          if (!locked.current) setChoose(false);
        }}
        hideClose={busy}
        closeOnScrim={!busy}
        footer={
          <>
            <Button disabled={busy} onClick={() => setChoose(false)}>
              {t("Cancel")}
            </Button>
            <Button loading={busy} onClick={() => void preview()}>
              {t("Preview deletion")}
            </Button>
          </>
        }
      >
        <p>
          {t(
            target?.kind === "session"
              ? "Remove this session from the live list. Original rollout files are kept unless you tick the option below to preview their deletion scope."
              : "Remove this pipeline from the live list. Original rollout files are kept.",
          )}
        </p>
        <Checkbox
          checked={deleteFiles}
          disabled={busy}
          onChange={(e) => setDeleteFiles(e.target.checked)}
          label={t(
            target?.kind === "session"
              ? "Also delete rollout and exclusive annotation, Value and analysis files"
              : "Also delete mirrored data and viewer files",
          )}
          description={t(
            target?.kind === "session"
              ? "Shared items and unavailable ownership checks will be listed in the preview. Leave it unchecked to remove only the session record."
              : "This frees local space and cannot be undone. Original rollout files are kept.",
          )}
        />
        {error && (
          <p className="pg-live-bad" role="alert">
            {error}
          </p>
        )}
      </Dialog>
      <Dialog
        container={typeof document === "undefined" ? undefined : document.body}
        open={
          !!plan &&
          plan.ready_for_deletion === false &&
          planKey.current === scopeKey
        }
        title={`${t("Deletion scope")}: ${title}`}
        onClose={() => setPlan(null)}
        footer={<Button onClick={() => setPlan(null)}>{t("Close")}</Button>}
      >
        <p role="status">
          {t(
            "Deletion is unavailable because ownership or active writers could not be verified. No files were deleted.",
          )}
        </p>
        {plan && <ScopeBody plan={plan} t={t} />}
      </Dialog>
      <ConfirmDialog
        container={typeof document === "undefined" ? undefined : document.body}
        open={
          !!plan &&
          plan.ready_for_deletion !== false &&
          !!plan.confirmation &&
          planKey.current === scopeKey
        }
        title={`${t(label)}: ${title}`}
        tone="danger"
        busy={busy}
        confirmLabel={t("Delete")}
        onConfirm={() => void apply()}
        onCancel={() => {
          if (!locked.current) setPlan(null);
        }}
        description={
          <>
            {t(consequence)}
            <br />
            {plan && (
              <>
                {t("Deletion preview: {files} file(s), {size} MiB")
                  .replace("{files}", String(plan.files))
                  .replace("{size}", (plan.bytes / 1048576).toFixed(2))}
                {plan.paths.length > 0 && (
                  <span className="pg-live-deletion-paths">
                    {plan.paths.map((path) => (
                      <code key={path}>{path}</code>
                    ))}
                  </span>
                )}
              </>
            )}
          </>
        }
      />
    </>
  );
}

/** The viewer link when the dataset view is ready, else null. A row shows
 * "Open in the viewer" as its primary action only then; otherwise the action
 * and its reason sit in the row's actions menu. */
export function viewerLink(
  url: string | null | undefined,
  status: string | null | undefined,
  fallback?: LiveLink | null,
): LiveLink | null {
  if (
    ["pending", "error", "preparing", "building", "refreshing"].includes(
      status ?? "",
    )
  )
    return null;
  return url
    ? { href: url, external: !url.startsWith("/") }
    : (fallback ?? null);
}

export function ViewerAction({
  url,
  status,
  fallback,
  dataset,
  updatedAt,
  onChanged,
  request = leviRequest,
}: {
  url?: string | null;
  status?: string | null;
  fallback?: LiveLink | null;
  dataset?: string;
  updatedAt?: number | null;
  onChanged?: () => void;
  request?: ManagementRequest;
}) {
  const { t } = useLocale();
  const [busy, setBusy] = useState(false);
  const [requested, setRequested] = useState(false);
  const [error, setError] = useState("");
  const locked = useRef(false);
  useEffect(() => {
    setRequested(false);
    setError("");
  }, [status, url, dataset, updatedAt]);
  const pending = status === "pending" || status === "error";
  const preparing =
    requested || ["preparing", "building", "refreshing"].includes(status ?? "");
  const ready = viewerLink(url, status, fallback);
  const link = preparing ? null : ready;
  async function prepare() {
    if (!dataset || locked.current || requested) return;
    locked.current = true;
    setBusy(true);
    setError("");
    try {
      const result = await request<{ running?: boolean }>(
        "POST",
        `live/datasets/${encodeURIComponent(dataset)}/prepare`,
        {},
      );
      // A worker can finish before this response, or the prepare may do
      // nothing. Only a confirmed running process warrants a local wait.
      // A later catalogue timestamp clears that wait even if it failed and
      // the server's status remained "error" throughout the retry.
      setRequested(result.running === true);
      onChanged?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      locked.current = false;
      setBusy(false);
    }
  }
  if (link) {
    const content = (
      <>
        {t("Open in the viewer")}
        <Icon icon={ArrowUpRight} />
      </>
    );
    const className = "ds-btn ds-btn--secondary ds-btn--sm ds-focus";
    return link.external ? (
      <a
        className={className}
        href={link.href}
        target="_blank"
        rel="noopener noreferrer"
      >
        {content}
      </a>
    ) : (
      <Link className={className} href={link.href}>
        {content}
      </Link>
    );
  }
  return (
    <span className="pg-live-view-unavailable">
      <Button size="sm" disabled>
        {t("Open in the viewer")}
      </Button>
      {pending && dataset && !preparing && (
        <Button
          size="sm"
          variant="ghost"
          loading={busy}
          onClick={() => void prepare()}
        >
          {t("Prepare dataset viewer")}
        </Button>
      )}
      <span className="pg-live-action-note">
        {preparing
          ? t("The dataset viewer is being prepared.")
          : status === "error"
            ? t("The dataset viewer could not be prepared.")
            : t("The dataset viewer is not ready yet.")}
      </span>
      {error && (
        <span className="pg-live-action-note pg-live-bad" role="alert">
          {error}
        </span>
      )}
    </span>
  );
}

function codeText(t: (key: string) => string, code: string) {
  return SCOPE_CODES[code] ? t(SCOPE_CODES[code]) : code;
}

function ScopeBody({
  plan,
  t,
}: {
  plan: DeletionPlan;
  t: (key: string) => string;
}) {
  const pending = plan.derived?.pending ?? [];
  const unverified = pending.includes("derived_membership_unverified");
  const reasons = [
    ...(plan.blockers ?? []),
    ...pending.filter((code) => !(plan.blockers ?? []).includes(code)),
  ];
  const kept = [...(plan.retained ?? []), ...(plan.derived?.retained ?? [])];
  const updates = plan.derived?.member_updates ?? [];
  return (
    <>
      {reasons.length > 0 && (
        <>
          <p>{t("Why deletion is blocked")}:</p>
          <ul data-testid="deletion-blockers">
            {reasons.map((code) => (
              <li key={code}>{codeText(t, code)}</li>
            ))}
          </ul>
        </>
      )}
      {unverified && plan.derived?.reason && (
        <p className="pg-live-bad">{plan.derived.reason}</p>
      )}
      <p>
        {t("Rollout files")}: {plan.files} · {(plan.bytes / 1048576).toFixed(2)}{" "}
        MiB
      </p>
      <details>
        <summary>{t("Source folders")}</summary>
        <span className="pg-live-deletion-paths">
          {plan.source_candidates?.map((path) => (
            <code key={path}>{path}</code>
          ))}
        </span>
      </details>
      <p>
        {t("Exclusive annotation and analysis files")}:{" "}
        {unverified ? t("not verified") : (plan.derived?.exclusive.length ?? 0)}
      </p>
      {!unverified && (
        <details>
          <summary>{t("Exclusive items")}</summary>
          <span className="pg-live-deletion-paths">
            {plan.derived?.exclusive.map((row, i) => (
              <code key={`${i}:${row.kind}:${row.path}`}>{row.path}</code>
            ))}
          </span>
        </details>
      )}
      <p>
        {t("Shared members requiring updates")}:{" "}
        {unverified ? t("not verified") : updates.length}
      </p>
      {updates.length > 0 && (
        <details>
          <summary>{t("Shared members to be updated")}</summary>
          <span className="pg-live-deletion-paths">
            {updates.map((row, i) => (
              <code key={`${i}:${row.kind}:${row.path}`}>{row.path}</code>
            ))}
          </span>
        </details>
      )}
      <details>
        <summary>{t("Items kept or requiring further checks")}</summary>
        <span className="pg-live-deletion-paths">
          {kept.map((row, i) => (
            <span key={`${i}:${row.kind ?? ""}:${row.path}`}>
              <code>{row.path}</code> {codeText(t, row.reason)}
            </span>
          ))}
        </span>
      </details>
    </>
  );
}
