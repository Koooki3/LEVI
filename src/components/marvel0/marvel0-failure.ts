// The marvel0's refusals in words: what a failed call to one of the action
// routes (`deploy`, `deploy/stop`, `command/preview`, and the site and guard
// answers in front of them) says to a person, in the page's language. The
// server's stable `code` and the facts it sends along (`extra`) are worded from
// the catalogue; a code the page does not know shows the server's sentence as
// written (English, whatever the page's language) and is marked so by the
// caller. Pure: no React and no fetching.
import type { ApiFailure } from "./deploy-api";
import type { SiteView } from "./catalog-logic";
import { list, num, rec, str, type Worded } from "./marvel0-json";
import type { Say } from "./marvel0-logic";

export interface FailureContext {
  /** The call was a write: with no answer, it may still have been accepted. */
  write?: boolean;
  /** The site view, for the limits a refusal names (null: not read). */
  site?: SiteView | null;
}

type Params = Record<string, string | number | Say>;

/** The characters a task instruction or a note cannot contain (besides the
 * quotes and the backslash the sentence names): the page lists them, so it is
 * a parameter of the sentence, not part of its text. */
export const FORBIDDEN_CHARS = "' \" \\ $ ` !";

const BY_CODE: Record<string, string> = {
  network: "marvel0.err.network",
  validation: "marvel0.err.validation",
  person_only: "marvel0.err.person_only",
  ui_token: "marvel0.err.ui_token",
  site_missing: "marvel0.err.site_missing",
  site_invalid: "marvel0.err.site_invalid",
  request_id_invalid: "marvel0.err.request_id_invalid",
  confirm_required: "marvel0.err.confirm_required",
  model_unknown: "marvel0.err.model_unknown",
  fraction_not_allowed: "marvel0.err.fraction_not_allowed",
  cfg_scale_not_allowed: "marvel0.err.cfg_scale_not_allowed",
  cfg_scale_out_of_range: "marvel0.err.cfg_scale_out_of_range",
  unverified_not_accepted: "marvel0.err.unverified_not_accepted",
  busy: "marvel0.err.busy",
  request_id_used: "marvel0.err.request_id_used",
  state_dir_unusable: "marvel0.err.state_dir_unusable",
  checkpoint_invalid: "marvel0.err.checkpoint_invalid",
  runtime_files_missing: "marvel0.err.runtime_files_missing",
  source_file_missing: "marvel0.err.source_file_missing",
  source_changed: "marvel0.err.source_changed",
  net_table_unreadable: "marvel0.err.net_table_unreadable",
  port_taken: "marvel0.err.port_taken",
  already_running: "marvel0.err.already_running",
  client_connected: "marvel0.err.client_connected",
  systemd_unreadable: "marvel0.err.systemd_unreadable",
  policy_unit_exists: "marvel0.err.policy_unit_exists",
  arm_lock_held: "marvel0.err.arm_lock_held",
  arm_lock_unknown: "marvel0.err.arm_lock_unknown",
  aeri_run_live: "marvel0.err.aeri_run_live",
  aeri_registry_unreadable: "marvel0.err.aeri_registry_unreadable",
  gpu_lock_foreign: "marvel0.err.gpu_lock_foreign",
  env_unreadable: "marvel0.err.env_unreadable",
  gpu_unreadable: "marvel0.err.gpu_unreadable",
  gpu_insufficient: "marvel0.err.gpu_insufficient",
  start_failed: "marvel0.err.start_failed",
  start_unconfirmed: "marvel0.err.start_unconfirmed",
  nothing_to_stop: "marvel0.err.nothing_to_stop",
  foreign_listener_not_stoppable: "marvel0.err.foreign_listener_not_stoppable",
  unit_mismatch: "marvel0.err.unit_mismatch",
  stop_failed: "marvel0.err.stop_failed",
  stop_incomplete: "marvel0.err.stop_incomplete",
  invalid_type: "marvel0.err.invalid_type",
  inference_mode_invalid: "marvel0.err.inference_mode_invalid",
  inference_mode_conflict: "marvel0.err.inference_mode_conflict",
  vlash_overlap_out_of_range: "marvel0.err.vlash_overlap_out_of_range",
  vlash_overlap_not_allowed: "marvel0.err.vlash_overlap_not_allowed",
  vlash_model_incompatible: "marvel0.err.vlash_model_incompatible",
  chunk_accel_requires_plain: "marvel0.err.chunk_accel_requires_plain",
  chunk_accel_requires_10hz: "marvel0.err.chunk_accel_requires_10hz",
  chunk_accel_requires_binarized_gripper:
    "marvel0.err.chunk_accel_requires_binarized_gripper",
  chunk_accel_rule_needs_switch: "marvel0.err.chunk_accel_rule_needs_switch",
  chunk_accel_rule_invalid: "marvel0.err.chunk_accel_rule_invalid",
  chunk_accel_v3_mode_disabled: "marvel0.err.chunk_accel_v3_mode_disabled",
  chunk_accel_lambda_invalid: "marvel0.err.chunk_accel_lambda_invalid",
  chunk_accel_first_close_cap_invalid:
    "marvel0.err.chunk_accel_first_close_cap_invalid",
  chunk_accel_alpha_invalid: "marvel0.err.chunk_accel_alpha_invalid",
  chunk_accel_alpha_arm_mismatch: "marvel0.err.chunk_accel_alpha_arm_mismatch",
  chunk_accel_rule_arm_preset: "marvel0.err.chunk_accel_rule_arm_preset",
  chunk_accel_v3_field_needs_v3: "marvel0.err.chunk_accel_v3_field_needs_v3",

  min_z_not_positive: "marvel0.err.min_z_not_positive",
  min_z_below_floor: "marvel0.err.min_z_below_floor",
  min_z_below_task_table: "marvel0.err.min_z_below_task_table",
  min_z_above_home: "marvel0.err.min_z_above_home",
  prompt_unknown_for_model: "marvel0.err.prompt_unknown_for_model",
  max_steps_out_of_range: "marvel0.err.out_of_range",
  eval_num_out_of_range: "marvel0.err.out_of_range",
  rtc_horizon_out_of_range: "marvel0.err.out_of_range",
  control_hz_unsupported: "marvel0.hz.err.unsupported",
  rollout_group_invalid: "marvel0.err.rollout_group_invalid",
  unknown_field: "marvel0.err.unknown_field",
  command_self_check: "marvel0.err.command_self_check",
};

const PROMPT_REASON: Record<string, string> = {
  empty: "marvel0.err.prompt.empty",
  too_long: "marvel0.err.prompt.too_long",
  forbidden_char: "marvel0.err.prompt.forbidden_char",
  leading_dash: "marvel0.err.prompt.leading_dash",
  control_char: "marvel0.err.prompt.control_char",
};
/** A task instruction's refusal reason (`prompt_reason` of the site module,
 * as the server names it) in words; for a page that checks a sentence before
 * the form does (the voice card's "sentence as heard"). The length shown is
 * the default one: this page has no site view at hand. */
export function promptReasonSay(reason: string): Say {
  return {
    key: PROMPT_REASON[reason] ?? "marvel0.err.prompt.generic",
    params: { n: 300, chars: FORBIDDEN_CHARS },
  };
}

const NOTE_REASON: Record<string, string> = {
  empty: "marvel0.err.note.empty",
  too_long: "marvel0.err.note.too_long",
  forbidden_char: "marvel0.err.note.forbidden_char",
  leading_dash: "marvel0.err.note.leading_dash",
  control_char: "marvel0.err.note.control_char",
};

const ACTION: Record<string, string> = {
  deploy: "marvel0.deploy.action.deploy",
  stop: "marvel0.deploy.action.stop",
};

/** A fact as text; "?" when the server did not send it, so a sentence never
 * shows a bare `{placeholder}`. */
function show(value: unknown): string | number {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value === "string" && value) return value;
  return "?";
}

function paramsOf(f: ApiFailure): Params {
  const x = f.extra;
  switch (f.code) {
    case "site_missing":
      return { path: show(x.looked_at) };
    case "confirm_required":
      return { phrase: show(x.phrase) };
    case "source_changed":
      return { file: show(x.file) };
    case "port_taken":
      return { port: show(x.port) };
    case "client_connected":
      return { n: show(x.established) };
    case "policy_unit_exists":
      return {
        units: list(x.units)
          .map((unit) => str(unit, 120))
          .filter((unit): unit is string => unit !== null)
          .join(", "),
      };
    case "aeri_run_live":
      return { run_id: show(x.run_id) };
    case "gpu_insufficient": {
      const fraction = num(x.fraction);
      return {
        fraction: fraction === null ? "?" : fraction.toFixed(2),
        total: show(x.total_mib),
        required: show(x.required_mib),
        reserved: show(x.reserved_mib),
        margin: show(x.margin_mib),
        free: show(x.free_mib),
      };
    }
    case "stop_failed":
      return { code: show(x.exit_code) };
    case "stop_incomplete":
      return { unit: show(x.unit) };
    case "busy": {
      const action = str(rec(x.operation)?.action, 20);
      return {
        action: {
          key: (action && ACTION[action]) || "marvel0.deploy.action.other",
        },
      };
    }
    case "control_hz_unsupported":
      return {
        options:
          list(x.options)
            .map((option) => num(option))
            .filter((option): option is number => option !== null)
            .join(", ") || "?",
      };
    case "chunk_accel_alpha_arm_mismatch":
      return { alpha: show(x.alpha) };
    case "chunk_accel_first_close_cap_invalid":
      return { lambda: show(x.lambda_max) };
    case "min_z_below_floor":
    case "min_z_below_task_table":
      return { floor: show(x.floor) };
    case "min_z_above_home":
      return { home: show(x.home) };
    case "max_steps_out_of_range":
    case "eval_num_out_of_range":
    case "rtc_horizon_out_of_range":
      return { min: show(x.min), max: show(x.max) };
    default:
      if (f.code.startsWith("http_")) return { status: f.status };
      return {};
  }
}

/** The key of the sentence for a refusal about a task instruction or a note:
 * by its `reason`, else the general one. */
function reasonKey(
  f: ApiFailure,
  ctx: FailureContext,
): [string, Params] | null {
  const reason = str(f.extra.reason, 40) ?? "";
  const site = ctx.site;
  if (f.code === "prompt_invalid")
    return [
      PROMPT_REASON[reason] ?? "marvel0.err.prompt.generic",
      { n: site?.caps.promptMaxChars ?? 300, chars: FORBIDDEN_CHARS },
    ];
  if (f.code === "note_invalid")
    return [
      NOTE_REASON[reason] ?? "marvel0.err.note.generic",
      { n: site?.caps.noteMaxChars ?? 200, chars: FORBIDDEN_CHARS },
    ];
  return null;
}

/** A failed call in words. A write with no answer says it is not known whether
 * the request arrived (`ctx.write`). */
export function sayFailure(
  f: ApiFailure,
  ctx: FailureContext = {},
): Worded<Say> {
  const text = f.message;
  const reasoned = reasonKey(f, ctx);
  if (reasoned) return { say: { key: reasoned[0], params: reasoned[1] }, text };
  if (f.code === "network" && ctx.write)
    return { say: { key: "marvel0.err.network_write" }, text };
  if (f.code.startsWith("http_"))
    return {
      say: { key: "marvel0.err.http", params: paramsOf(f) },
      text,
    };
  const key = BY_CODE[f.code];
  if (!key) return { say: null, text };
  const params = paramsOf(f);
  return {
    say: Object.keys(params).length ? { key, params } : { key },
    text,
  };
}

/** The refusal of a stop. A client that is connected is worded for the stop
 * buttons, which have the Force stop button; the rest is as for any call. */
export function sayStopRefusal(
  f: ApiFailure,
  ctx: FailureContext = {},
): Worded<Say> {
  if (f.code === "client_connected")
    return {
      say: {
        key: "marvel0.err.client_connected_stop",
        params: paramsOf(f),
      },
      text: f.message,
    };
  return sayFailure(f, ctx);
}

/** The server's own words that go with a refusal worth showing (English): what
 * `systemd-run` said when it did not start the unit, and what a proxy or a
 * broken network said when there was no usable answer. */
export function failureDetail(f: ApiFailure): string | null {
  if (f.code === "start_failed") return str(f.extra.detail);
  if (f.code === "network" || f.code.startsWith("http_")) return str(f.message);
  return null;
}

const FORM_CODES = new Set([
  "invalid_type",
  "min_z_not_positive",
  "min_z_below_floor",
  "min_z_below_task_table",
  "min_z_above_home",
  "prompt_unknown_for_model",
  "prompt_invalid",
  "max_steps_out_of_range",
  "eval_num_out_of_range",
  "rtc_horizon_out_of_range",
  "control_hz_unsupported",
  "rollout_group_invalid",
  "note_invalid",
  "unknown_field",
  "model_unknown",
  "chunk_accel_requires_plain",
  "chunk_accel_requires_10hz",
  "chunk_accel_requires_binarized_gripper",
  "chunk_accel_rule_needs_switch",
  "chunk_accel_rule_invalid",
  "chunk_accel_v3_mode_disabled",
  "chunk_accel_lambda_invalid",
  "chunk_accel_first_close_cap_invalid",
  "chunk_accel_alpha_invalid",
  "chunk_accel_alpha_arm_mismatch",
  "chunk_accel_rule_arm_preset",
  "chunk_accel_v3_field_needs_v3",
]);

/** The refusals of a form, by the field each is about: LEVI's own form codes
 * name their field, and FastAPI lists the fields of a body it did not accept.
 * A refusal about nothing in the form (the site file, the guard, a failed
 * self-check) is on no field. */
export function fieldMessages(
  f: ApiFailure,
  ctx: FailureContext,
): Record<string, Worded<Say>> {
  const out: Record<string, Worded<Say>> = {};
  if (f.code === "validation") {
    for (const entry of f.fields)
      out[entry.field] = {
        say: { key: BY_CODE.invalid_type },
        text: entry.message,
      };
    return out;
  }
  if (f.field && FORM_CODES.has(f.code)) out[f.field] = sayFailure(f, ctx);
  return out;
}
