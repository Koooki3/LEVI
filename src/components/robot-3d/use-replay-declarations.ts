"use client";
// Loads a dataset's `meta/levi_replay.json` (declarations.ts) once per dataset
// for the 3D replay panel. A dataset without the file (any dataset LEVI did
// not convert, or converted before the file existed), a failed or slow request
// and a file that does not parse all mean the same now: nothing is declared.
// Only a clean answer is kept (the file, or a 404); a failed or slow request
// is asked again on the next mount, so one network hiccup does not hide the
// declarations for minutes.
import { useEffect, useMemo, useState } from "react";
import {
  NO_DECLARATIONS,
  REPLAY_META_FILE,
  episodeDeclarations,
  parseReplayMeta,
  type EpisodeDeclarations,
  type ReplayMeta,
} from "@/lib/replay/declarations";
import { authHeaders } from "@/utils/auth";
import { buildVersionedUrl } from "@/utils/versionUtils";

/** A request slower than this declares nothing rather than holding the panel. */
export const REPLAY_META_TIMEOUT_MS = 4000;
const TTL_MS = 5 * 60 * 1000;
const MAX_ENTRIES = 32;
const cache = new Map<
  string,
  { promise: Promise<ReplayMeta | null>; expiry: number }
>();

/** `settled`: an answer to keep (the file, a 404, a file that does not parse). */
async function fetchReplayMeta(
  url: string,
): Promise<{ meta: ReplayMeta | null; settled: boolean }> {
  let response: Response;
  try {
    response = await fetch(url, {
      headers: authHeaders(url),
      cache: "no-store",
      signal: AbortSignal.timeout(REPLAY_META_TIMEOUT_MS),
    });
  } catch {
    return { meta: null, settled: false }; // network error or timeout
  }
  if (response.status === 404) return { meta: null, settled: true };
  if (!response.ok) return { meta: null, settled: false };
  try {
    return { meta: parseReplayMeta(await response.json()), settled: true };
  } catch {
    return { meta: null, settled: true };
  }
}

/** The dataset's declarations, cached for a few minutes per dataset. */
export function loadReplayMeta(
  repoId: string,
  version: string,
): Promise<ReplayMeta | null> {
  const url = buildVersionedUrl(repoId, version, REPLAY_META_FILE);
  const now = Date.now();
  const hit = cache.get(url);
  if (hit && now < hit.expiry) return hit.promise;
  const entry = {
    promise: Promise.resolve<ReplayMeta | null>(null),
    expiry: now + TTL_MS,
  };
  entry.promise = fetchReplayMeta(url).then(({ meta, settled }) => {
    // A request that failed is not an answer: ask again next time.
    if (!settled && cache.get(url) === entry) cache.delete(url);
    return meta;
  });
  cache.set(url, entry);
  while (cache.size > MAX_ENTRIES) cache.delete(cache.keys().next().value!);
  return entry.promise;
}

/** For tests. */
export function clearReplayMetaCache() {
  cache.clear();
}

/**
 * What the episode declares, or undefined while the file loads. Without a
 * `repoId` (a caller that has no dataset) nothing is declared, at once.
 */
export function useReplayDeclarations(
  repoId: string | null | undefined,
  version: string | null | undefined,
  episode: number | null | undefined,
): EpisodeDeclarations | undefined {
  const key = repoId ? `${repoId}@${version ?? ""}` : null;
  const [loaded, setLoaded] = useState<{
    key: string;
    meta: ReplayMeta | null;
  } | null>(null);
  useEffect(() => {
    if (!repoId || !key) return;
    let cancelled = false;
    void loadReplayMeta(repoId, version ?? "").then((meta) => {
      if (!cancelled) setLoaded({ key, meta });
    });
    return () => {
      cancelled = true;
    };
  }, [repoId, version, key]);
  return useMemo(() => {
    if (!key) return NO_DECLARATIONS;
    if (!loaded || loaded.key !== key) return undefined;
    return episodeDeclarations(loaded.meta, episode);
  }, [key, loaded, episode]);
}
