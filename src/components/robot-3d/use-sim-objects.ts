"use client";
// Loads one episode's simulated object poses (`meta/levi_sim_objects/
// episode_NNNNNN.json`, `sim-objects.ts`) for the 3D replay, only when the
// dataset declares objects for that episode (`meta/levi_replay.json`).
// A missing, failed, slow or malformed file means no objects; only a clean
// answer is cached (as `use-replay-declarations.ts` does), so one network
// hiccup does not hide the objects for minutes.
import { useEffect, useMemo, useState } from "react";
import {
  parseSimObjectsFile,
  simObjectsFile,
  type SimObjectDeclaration,
  type SimObjectsTrack,
} from "@/lib/replay/sim-objects";
import { authHeaders } from "@/utils/auth";
import { buildVersionedUrl } from "@/utils/versionUtils";

/** A request slower than this shows no objects rather than holding the panel. */
export const SIM_OBJECTS_TIMEOUT_MS = 4000;
const TTL_MS = 5 * 60 * 1000;
const MAX_ENTRIES = 16;
const cache = new Map<string, { promise: Promise<unknown>; expiry: number }>();

async function fetchFile(
  url: string,
): Promise<{ body: unknown; settled: boolean }> {
  let response: Response;
  try {
    response = await fetch(url, {
      headers: authHeaders(url),
      cache: "no-store",
      signal: AbortSignal.timeout(SIM_OBJECTS_TIMEOUT_MS),
    });
  } catch {
    return { body: null, settled: false };
  }
  if (response.status === 404) return { body: null, settled: true };
  if (!response.ok) return { body: null, settled: false };
  try {
    return { body: await response.json(), settled: true };
  } catch {
    return { body: null, settled: true };
  }
}

/** The side file at `url` (its JSON, or null), cached like `loadReplayMeta`. */
export function loadSimObjects(url: string): Promise<unknown> {
  const now = Date.now();
  const hit = cache.get(url);
  if (hit && now < hit.expiry) return hit.promise;
  const entry = {
    promise: Promise.resolve<unknown>(null),
    expiry: now + TTL_MS,
  };
  entry.promise = fetchFile(url).then(({ body, settled }) => {
    if (!settled && cache.get(url) === entry) cache.delete(url);
    return body;
  });
  cache.set(url, entry);
  while (cache.size > MAX_ENTRIES) cache.delete(cache.keys().next().value!);
  return entry.promise;
}

/** For tests. */
export function clearSimObjectsCache() {
  cache.clear();
}

/**
 * The episode's object poses: undefined while they load, null when there
 * are none to draw (none declared, or the file is missing or malformed).
 */
export function useSimObjects(
  repoId: string | null | undefined,
  version: string | null | undefined,
  episode: number | null | undefined,
  declared: readonly SimObjectDeclaration[] | undefined,
): SimObjectsTrack | null | undefined {
  const wanted =
    repoId && declared && declared.length > 0 && Number.isInteger(episode)
      ? buildVersionedUrl(repoId, version ?? "", simObjectsFile(episode!))
      : null;
  const [loaded, setLoaded] = useState<{ url: string; body: unknown } | null>(
    null,
  );
  useEffect(() => {
    if (!wanted) return;
    let cancelled = false;
    void loadSimObjects(wanted).then((body) => {
      if (!cancelled) setLoaded({ url: wanted, body });
    });
    return () => {
      cancelled = true;
    };
  }, [wanted]);
  return useMemo(() => {
    if (!wanted || !declared) return null;
    if (!loaded || loaded.url !== wanted) return undefined;
    const track = parseSimObjectsFile(loaded.body, declared);
    return track && track.objects.length > 0 ? track : null;
  }, [wanted, declared, loaded]);
}
