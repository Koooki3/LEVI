"use client";
// Loads a dataset's `meta/levi_replay.json` (declarations.ts) once per dataset
// for the 3D replay panel. A dataset without the file (any dataset LEVI did
// not convert, or converted before the file existed), a failed or slow request
// and a file that does not parse all mean the same: nothing is declared.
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

async function fetchReplayMeta(url: string): Promise<ReplayMeta | null> {
  try {
    const response = await fetch(url, {
      headers: authHeaders(url),
      cache: "no-store",
      signal: AbortSignal.timeout(REPLAY_META_TIMEOUT_MS),
    });
    if (!response.ok) return null;
    return parseReplayMeta(await response.json());
  } catch {
    return null;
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
  const promise = fetchReplayMeta(url);
  cache.set(url, { promise, expiry: now + TTL_MS });
  while (cache.size > MAX_ENTRIES) cache.delete(cache.keys().next().value!);
  return promise;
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
