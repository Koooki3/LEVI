// Runs frontend test files in isolated `bun test` processes, batching pure
// `.test.ts` unit files (no `mock.module`, no DOM/React/global-state hooks) to
// cut process-startup overhead while keeping per-file isolation everywhere else.
//
// Why: `mock.module(...)` (next/navigation, next/link, ...) is global to a bun
// process and is not undone between files, so files touching module mocks, DOM
// globals, or process state run one file per process. Pure `.test.ts` files run
// in small batches and automatically fall back to one-file-per-process on any
// failure or timeout so error output and GitHub `::error` annotations stay
// file-granular.
//
//   bun run scripts/test-isolated.ts [substring ...]   (same as `bun run test`)
//   LEVI_TEST_JOBS=4   workers run at the same time (default: half the CPUs, 2..6)
//   LEVI_TEST_FILE_TIMEOUT_S=60   a task still running after this is killed and
//                      counted as failed (default 120 s x LEVI_TEST_TIME_SCALE)
//   LEVI_TEST_NO_BATCH=1   disable batching and run every file in its own process
//
// The last lines report wall time, summed time, and the slowest entries.
// `--times` disables batching and lists every file individually.
import { Glob } from "bun";
import { readFileSync, statSync } from "node:fs";
import { cpus } from "node:os";

const args = process.argv.slice(2);
const showAllTimes = args.includes("--times");
const filters = args.filter((a) => a !== "--times");
const files = [...new Glob("src/**/*.test.{ts,tsx}").scanSync(".")]
  .filter((f) => !filters.length || filters.some((x) => f.includes(x)))
  .sort();
if (!files.length) {
  console.error("no test files match");
  process.exit(1);
}
function parseCpuListCount(text: string): number {
  let count = 0;
  for (const part of text.trim().split(",")) {
    const trimmed = part.trim();
    if (!trimmed) continue;
    const dash = trimmed.indexOf("-");
    if (dash === -1) {
      const n = Number(trimmed);
      if (Number.isInteger(n) && n >= 0) count += 1;
      continue;
    }
    const lo = Number(trimmed.slice(0, dash));
    const hi = Number(trimmed.slice(dash + 1));
    if (Number.isInteger(lo) && Number.isInteger(hi) && hi >= lo) {
      count += hi - lo + 1;
    }
  }
  return count;
}

function defaultJobsForCpus(availableCpus: number): number {
  const n = Math.max(1, Math.floor(availableCpus));
  // Under 4-core taskset affinity, 6 workers over-subscribe real-timer DOM tests;
  // leave one core of headroom when pinned to <=4 CPUs.
  if (n <= 4) return Math.max(1, n - 1);
  return Math.min(6, Math.max(2, Math.floor(n / 2)));
}

function availableCpus(): number {
  try {
    const status = readFileSync("/proc/self/status", "utf8");
    const match = status.match(/^Cpus_allowed_list:\s*(.+)$/m);
    if (match) {
      const count = parseCpuListCount(match[1]);
      if (count > 0) return count;
    }
  } catch {
    // Non-Linux hosts fall back to os.cpus().length.
  }
  return cpus().length;
}

const jobs = Math.max(
  1,
  Number(process.env.LEVI_TEST_JOBS) || defaultJobsForCpus(availableCpus()),
);

// A file whose process never exits (a synchronous loop, a handle that keeps it
// alive) used to hold the whole run until the CI job's 20 min limit cancelled it
// without naming the file (2026-12-11, CI runs 48823524987 and 48828161245).
const timeScale = Number(process.env.LEVI_TEST_TIME_SCALE) || 1;
const fileLimitS =
  Number(process.env.LEVI_TEST_FILE_TIMEOUT_S) || 120 * timeScale;
const onGitHub = process.env.GITHUB_ACTIONS === "true";
const disableBatch = showAllTimes || process.env.LEVI_TEST_NO_BATCH === "1";
const BATCH_SIZE = 16;
const ISOLATE_RX =
  /mock\.module|happy-dom|@testing-library|global-registrator|\bdocument\b|\bwindow\b|process\.env|process\.on|globalThis|\bglobal\.|\blocalStorage\b|\bspyOn\b|setSystemTime|useFakeTimers|installFakeAudio/;

type Result = { file: string; code: number; out: string; ms: number };
// bun colours its summary when FORCE_COLOR is set (agent shells do), which used
// to turn every count into 0; strip the escapes before matching.
const stripAnsi = (text: string) => text.replace(/\u001b\[[0-9;]*m/g, "");
const count = (text: string, word: string) =>
  Number(
    stripAnsi(text).match(new RegExp(`^\\s*(\\d+) ${word}$`, "m"))?.[1] ?? 0,
  );

function isPureUnitFile(file: string): boolean {
  if (disableBatch || !file.endsWith(".test.ts")) return false;
  return !ISOLATE_RX.test(readFileSync(file, "utf8"));
}

async function runFiles(batch: string[], label: string): Promise<Result> {
  const t0 = Date.now();
  const proc = Bun.spawn(
    [process.execPath, "test", ...batch.map((f) => `./${f}`)],
    {
      stdout: "pipe",
      stderr: "pipe",
      env: process.env,
    },
  );
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    proc.kill(9);
  }, fileLimitS * 1000);
  const [out, err] = await Promise.all([
    new Response(proc.stdout).text(),
    new Response(proc.stderr).text(),
  ]);
  const code = await proc.exited;
  clearTimeout(timer);
  if (timedOut) {
    const note = `\nkilled: ${label} did not finish within ${fileLimitS} s (LEVI_TEST_FILE_TIMEOUT_S)`;
    return {
      file: label,
      code: 124,
      out: out + err + note,
      ms: Date.now() - t0,
    };
  }
  return { file: label, code, out: out + err, ms: Date.now() - t0 };
}

// A GitHub workflow command: one annotation per failing file, its last lines.
function annotate(r: Result) {
  const tail = stripAnsi(r.out).trimEnd().split("\n").slice(-30).join("\n");
  const message = tail
    .slice(-4000)
    .replace(/%/g, "%25")
    .replace(/\r/g, "%0D")
    .replace(/\n/g, "%0A");
  console.log(
    `::error file=${r.file},title=frontend test file failed::${message}`,
  );
}

const isolated: string[] = [];
const pure: string[] = [];
for (const f of files) {
  if (isPureUnitFile(f)) pure.push(f);
  else isolated.push(f);
}

// Schedule isolated files largest-first (LPT) before pure unit batches so
// slow suites (autonomy-*, stack-panel, speech-panel) start immediately and
// do not create a late tail after other workers finish.
const priority = (f: string) =>
  /autonomy-macro-run|autonomy-prepare|autonomy-run|autonomy-inventory-run|autonomy-start-run|stack-panel/.test(
    f,
  )
    ? 1
    : 0;
isolated.sort(
  (a, b) => priority(b) - priority(a) || statSync(b).size - statSync(a).size,
);
const work: string[][] = isolated.map((f) => [f]);
for (let i = 0; i < pure.length; i += BATCH_SIZE) {
  work.push(pure.slice(i, i + BATCH_SIZE));
}

const results: Result[] = [];
const started = Date.now();
let next = 0;
await Promise.all(
  Array.from({ length: Math.min(jobs, work.length) }, async () => {
    while (next < work.length) {
      const batch = work[next++];
      if (batch.length === 1) {
        const r = await runFiles(batch, batch[0]);
        results.push(r);
        if (r.code) {
          console.log(
            `\n=== FAILED ${r.file} (${(r.ms / 1000).toFixed(1)} s) ===`,
          );
          console.log(r.out.trimEnd());
          if (onGitHub) annotate(r);
        }
        continue;
      }
      const label = `batch[${batch.length} pure .test.ts: ${batch[0]} .. ${batch[batch.length - 1]}]`;
      const r = await runFiles(batch, label);
      if (r.code === 0 && count(r.out, "pass") > 0) {
        results.push(r);
        continue;
      }
      // Fall back to one process per file so failures/timeouts report exact files.
      let anySingleFailed = false;
      for (const file of batch) {
        const single = await runFiles([file], file);
        results.push(single);
        if (single.code) {
          anySingleFailed = true;
          console.log(
            `\n=== FAILED ${single.file} (${(single.ms / 1000).toFixed(1)} s) ===`,
          );
          console.log(single.out.trimEnd());
          if (onGitHub) annotate(single);
        }
      }
      if (!anySingleFailed) {
        console.warn(
          `\n[warn] ${label} exited ${r.code} in batch mode but all ${batch.length} files passed in isolation`,
        );
      }
    }
  }),
);

const pass = results.reduce((n, r) => n + count(r.out, "pass"), 0);
const fail = results.reduce((n, r) => n + count(r.out, "fail"), 0);
const bad = results.filter((r) => r.code);
const wall = Date.now() - started;
const summed = results.reduce((n, r) => n + r.ms, 0);
const byTime = [...results].sort((a, b) => b.ms - a.ms);
const batchNote = pure.length
  ? ` (${pure.length} pure .test.ts in ${Math.ceil(pure.length / BATCH_SIZE)} batches, ${isolated.length} isolated)`
  : "";
console.log(
  `\ntime: ${(wall / 1000).toFixed(1)} s wall, ${(summed / 1000).toFixed(1)} s summed over runs${batchNote}` +
    (showAllTimes ? "" : `; slowest ${Math.min(5, byTime.length)}:`),
);
for (const r of showAllTimes ? byTime : byTime.slice(0, 5)) {
  console.log(`  ${(r.ms / 1000).toFixed(1).padStart(6)} s  ${r.file}`);
}
console.log(
  `\n${pass} pass, ${fail} fail across ${files.length} files, ${jobs} at a time` +
    (bad.length ? `; failing files: ${bad.map((r) => r.file).join(", ")}` : ""),
);
// A run where every file passed but nothing was counted means bun's summary
// changed format (colour once turned every count into 0): say so and fail
// instead of reporting "0 pass" as success.
if (!bad.length && pass === 0) {
  console.error(
    "no test results were counted although every file exited 0: bun's summary format changed (see count() above)",
  );
  process.exit(1);
}
process.exit(bad.length ? 1 : 0);
