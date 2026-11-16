import { createCaller, type ApiResult } from "./deploy-api";
import { MARVEL0_REQUEST_MS } from "./marvel0-logic";

export interface ResetHarnessReviewApi {
  catalog(signal?: AbortSignal): Promise<ApiResult>;
  review(id: string, signal?: AbortSignal): Promise<ApiResult>;
}
export function createResetHarnessReviewApi({
  fetchFn,
  deadline = MARVEL0_REQUEST_MS,
}: {
  fetchFn?: (input: string, init?: RequestInit) => Promise<Response>;
  deadline?: number;
} = {}): ResetHarnessReviewApi {
  const call = createCaller({ fetchFn });
  const path = "reset-harness/reviews";
  return {
    catalog: (signal) => call(path, deadline, undefined, signal),
    review: (id, signal) =>
      call(`${path}/${encodeURIComponent(id)}`, deadline, undefined, signal),
  };
}
export const resetHarnessReviewApi = createResetHarnessReviewApi();
