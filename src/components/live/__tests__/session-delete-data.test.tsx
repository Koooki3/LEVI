import { click, render, setupDom } from "@/components/ds/__tests__/dom";
import { describe, expect, mock, test } from "bun:test";
import { act } from "react";
import type { DeletionPlan, ManagementRequest } from "../management-actions";

mock.module("next/link", () => ({
  default: ({ children, ...props }: Record<string, unknown>) => (
    <a {...(props as object)}>{children as never}</a>
  ),
}));
const { LiveDeleteButton } = await import("../management-actions");
setupDom();
const target = {
  kind: "session" as const,
  root: "/fake-rollouts",
  group: "model",
  task_folder: "task",
  run_id: "run-a",
  session_id: "session-a",
};
const scope: DeletionPlan = {
  schema: "levi.live.session-data-plan.v1",
  ready_for_deletion: false,
  identity: {
    root: target.root,
    group: target.group,
    task_folder: target.task_folder,
    run_id: target.run_id,
    session_id: target.session_id,
  },
  files: 3,
  bytes: 1024,
  paths: [],
  source_candidates: ["/fake-rollouts/model/task/demo_0000"],
  derived: {
    exclusive: [
      {
        kind: "annotation",
        path: "/fake-workspace/annotation/episode_000000.json",
      },
    ],
    member_updates: [
      {
        kind: "value_members",
        path: "/fake-workspace/values/v1",
        remove_indices: [0],
        retain_indices: [1],
      },
    ],
    retained: [{ path: "/fake-workspace/shared-library", reason: "shared" }],
    pending: ["writer_descendants_not_verified"],
  },
  retained: [],
  blockers: ["writer_descendants_not_verified"],
};
const button = (host: HTMLElement, text: string) =>
  Array.from(document.body.querySelectorAll("button")).find(
    (node) => node.textContent?.trim() === text,
  ) ?? null;

describe("session source deletion preview", () => {
  test("ticking the data option previews rollout and exclusive derived scope; unavailable proof has no Delete action", async () => {
    const calls: unknown[] = [];
    const request: ManagementRequest = async <T,>(
      method: string,
      path: string,
      body: unknown,
    ) => {
      calls.push({ method, path, body });
      return scope as T;
    };
    const { host } = await render(
      <LiveDeleteButton
        target={target}
        title="fake session"
        request={request}
      />,
    );
    await click(button(host, "Delete session"));
    await click(document.body.querySelector("input[type=checkbox]"));
    expect(
      (document.body.querySelector("input[type=checkbox]") as HTMLInputElement)
        .checked,
    ).toBe(true);
    expect(calls).toHaveLength(0);
    await click(button(host, "Preview deletion"));
    expect(calls).toEqual([
      {
        method: "POST",
        path: "live/sessions/deletion-plan",
        body: {
          root: target.root,
          group: target.group,
          task_folder: target.task_folder,
          session_id: target.session_id,
          run_id: target.run_id,
          delete_data: true,
        },
      },
    ]);
    expect(document.body.textContent).toContain("No files were deleted.");
    expect(document.body.textContent).toContain(
      "/fake-rollouts/model/task/demo_0000",
    );
    expect(document.body.textContent).toContain("/fake-workspace/values/v1");
    expect(document.body.textContent).toContain(
      "/fake-workspace/shared-library",
    );
    expect(button(host, "Delete")).toBeNull();
    expect(document.body.querySelector("[role=alertdialog]")).toBeNull();
    await click(button(host, "Close"));
    expect(calls).toHaveLength(1);
  });
  test("the default is record-only: the data option is unticked and keeps the second human confirmation", async () => {
    const calls: { method: string; body: unknown }[] = [];
    const request: ManagementRequest = async <T,>(
      method: string,
      _path: string,
      body: unknown,
    ) => {
      calls.push({ method, body });
      return {
        confirmation: "record-only-token",
        files: 0,
        bytes: 0,
        paths: [],
      } as T;
    };
    const { host } = await render(
      <LiveDeleteButton
        target={target}
        title="fake session"
        request={request}
      />,
    );
    await click(button(host, "Delete session"));
    expect(
      (document.body.querySelector("input[type=checkbox]") as HTMLInputElement)
        .checked,
    ).toBe(false);
    await click(button(host, "Preview deletion"));
    expect(calls[0].body).toMatchObject({
      run_id: "run-a",
      delete_data: false,
    });
    expect(document.body.querySelector("[role=alertdialog]")).toBeTruthy();
    expect(document.body.textContent).toContain(
      "Only the evaluation session record",
    );
    expect(calls).toHaveLength(1);
    await click(button(host, "Delete"));
    expect(calls[1]).toMatchObject({
      method: "DELETE",
      body: {
        delete_data: false,
        run_id: "run-a",
        confirmation: "record-only-token",
      },
    });
  });
  test.each(["foreign-root", "missing-members", "unproven-ready"])(
    "rejects %s source response rather than showing confirmation",
    async (kind) => {
      const bad = structuredClone(scope);
      if (kind === "foreign-root") bad.identity!.root = "/foreign";
      else if (kind === "missing-members") bad.derived = undefined;
      else {
        bad.ready_for_deletion = true;
        bad.confirmation = "not-authorized";
      }
      const request: ManagementRequest = async <T,>() => bad as T;
      const { host } = await render(
        <LiveDeleteButton
          target={target}
          title="fake session"
          request={request}
        />,
      );
      await click(button(host, "Delete session"));
      await click(document.body.querySelector("input[type=checkbox]"));
      await click(button(host, "Preview deletion"));
      expect(document.body.textContent).toContain(
        "The deletion scope changed. Preview again.",
      );
      expect(button(host, "Delete")).toBeNull();
    },
  );
  test("late preview from another root cannot reappear after target changes", async () => {
    let resolve!: (value: DeletionPlan) => void;
    const request: ManagementRequest = <T,>() =>
      new Promise<T>((done) => {
        resolve = (value) => done(value as T);
      });
    const { host, rerender } = await render(
      <LiveDeleteButton target={target} title="root A" request={request} />,
    );
    await click(button(host, "Delete session"));
    await click(document.body.querySelector("input[type=checkbox]"));
    // Don't await an unresolved request inside act.
    await act(async () => {
      (button(host, "Preview deletion") as HTMLButtonElement).click();
    });
    await rerender(
      <LiveDeleteButton
        target={{ ...target, root: "/root-B" }}
        title="root B"
        request={request}
      />,
    );
    await act(async () => resolve(scope));
    expect(document.body.textContent).not.toContain(
      "/fake-rollouts/model/task/demo_0000",
    );
    expect(document.body.querySelector("[role=alertdialog]")).toBeNull();
    expect(button(host, "Delete")).toBeNull();
  });

  test("blockers, pending codes and retained reasons are shown; unverified derived ownership is not read as zero", async () => {
    const unverified: DeletionPlan = {
      ...scope,
      blockers: [
        "writer_descendants_not_verified",
        "derived_membership_unverified",
      ],
      derived: {
        exclusive: [],
        member_updates: [],
        retained: [],
        pending: ["derived_membership_unverified"],
        reason: "Annotation payload differs from its episode identity",
      },
      retained: [
        { path: "/fake-rollouts/model/task/demo_0001", reason: "another_run" },
        {
          kind: "mirror",
          path: "/fake-workspace/captures/x",
          reason: "shared_membership_update_pending",
        },
      ],
    };
    const request: ManagementRequest = async <T,>() => unverified as T;
    const { host } = await render(
      <LiveDeleteButton
        target={target}
        title="fake session"
        request={request}
      />,
    );
    await click(button(host, "Delete session"));
    await click(document.body.querySelector("input[type=checkbox]"));
    await click(button(host, "Preview deletion"));
    const text = document.body.textContent ?? "";
    expect(text).toContain("Why deletion is blocked");
    expect(text).toContain(
      "Evaluation writers and their child processes are not verified as stopped",
    );
    expect(text).toContain(
      "Derived annotation, Value and analysis ownership could not be verified",
    );
    expect(text).toContain(
      "Annotation payload differs from its episode identity",
    );
    expect(text).toContain("Belongs to another run");
    expect(text).toContain("Shared with other sessions");
    expect(text).toContain(
      "Exclusive annotation and analysis files: not verified",
    );
    expect(text).toContain("Shared members requiring updates: not verified");
    expect(text).not.toContain("Exclusive annotation and analysis files: 0");
  });
});
