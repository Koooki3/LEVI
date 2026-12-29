import { describe, expect, test } from "bun:test";
import { act } from "react";
import { flush, render, setupDom } from "@/components/ds/__tests__/dom";
import { ToastProvider } from "@/components/ds";
import { LocaleProvider } from "@/components/levi-locale";
import { ConfirmProvider } from "@/components/shell/confirm";
import {
  AgentWorkbenchLazy,
  type AgentDrawerProps,
} from "../agent-workbench-lazy";
import {
  SHELL_EVENTS,
  openAgentConnections,
  openAgentTask,
  toggleAgentWorkbench,
} from "../shell-events";

setupDom();

describe("AgentWorkbenchLazy", () => {
  test("stays unmounted until triggered, then mounts the real AgentWorkbench drawer", async () => {
    const states: boolean[] = [];
    const onState = (event: Event) => {
      const detail = (event as CustomEvent<{ open?: boolean }>).detail;
      if (typeof detail?.open === "boolean") states.push(detail.open);
    };
    window.addEventListener(SHELL_EVENTS.agentState, onState);
    try {
      await render(
        <LocaleProvider>
          <ToastProvider>
            <ConfirmProvider>
              <AgentWorkbenchLazy />
            </ConfirmProvider>
          </ToastProvider>
        </LocaleProvider>,
      );
      expect(document.body.querySelector(".levi-agent-sheet")).toBeNull();

      await act(async () => {
        toggleAgentWorkbench();
      });
      await flush(120);

      expect(document.body.querySelector(".levi-agent-sheet")).not.toBeNull();
      expect(states.at(-1)).toBe(true);
    } finally {
      window.removeEventListener(SHELL_EVENTS.agentState, onState);
    }
  });

  test("buffers rapid events during async chunk load and applies the latest intent", async () => {
    const received: Array<AgentDrawerProps["initialIntent"]> = [];
    let resolveChunk!: (mod: { default: typeof Probe }) => void;

    function Probe({ initialIntent, onReady }: AgentDrawerProps) {
      received.push(initialIntent);
      if (onReady) queueMicrotask(onReady);
      return <div data-testid="probe">{initialIntent?.intent.kind}</div>;
    }

    const loader = () =>
      new Promise<{ default: typeof Probe }>((resolve) => {
        resolveChunk = resolve;
      });

    const { host } = await render(<AgentWorkbenchLazy loader={loader} />);
    await act(async () => {
      openAgentTask("run-first");
      openAgentTask("run-second");
    });
    await flush(10);

    await act(async () => {
      resolveChunk({ default: Probe });
    });
    await flush(40);

    const last = received.at(-1);
    expect(last?.intent).toEqual({ kind: "task", runId: "run-second" });
    expect(host.querySelector('[data-testid="probe"]')?.textContent).toBe(
      "task",
    );
  });

  test("double toggle during async chunk load cancels opening cleanly", async () => {
    const received: Array<AgentDrawerProps["initialIntent"]> = [];
    let resolveChunk!: (mod: { default: typeof Probe }) => void;

    function Probe({ initialIntent, onReady }: AgentDrawerProps) {
      received.push(initialIntent);
      if (onReady) queueMicrotask(onReady);
      return <div data-testid="probe-close" />;
    }

    const loader = () =>
      new Promise<{ default: typeof Probe }>((resolve) => {
        resolveChunk = resolve;
      });

    await render(<AgentWorkbenchLazy loader={loader} />);
    await act(async () => {
      toggleAgentWorkbench();
      toggleAgentWorkbench();
    });
    await flush(10);

    await act(async () => {
      resolveChunk({ default: Probe });
    });
    await flush(40);

    expect(received.at(-1)?.intent).toEqual({ kind: "close" });
  });

  test("recovers via ErrorBoundary on chunk load failure and retries on next click", async () => {
    const states: boolean[] = [];
    const onState = (event: Event) => {
      const detail = (event as CustomEvent<{ open?: boolean }>).detail;
      if (typeof detail?.open === "boolean") states.push(detail.open);
    };
    window.addEventListener(SHELL_EVENTS.agentState, onState);
    const origError = console.error;
    console.error = () => {};
    let attempts = 0;

    function Recovered({ initialIntent, onReady }: AgentDrawerProps) {
      if (onReady) queueMicrotask(onReady);
      return <div data-testid="recovered">{initialIntent?.intent.kind}</div>;
    }

    const loader = () => {
      attempts += 1;
      if (attempts === 1) {
        return Promise.reject(new Error("offline chunk 404"));
      }
      return Promise.resolve({ default: Recovered });
    };

    try {
      const { host } = await render(<AgentWorkbenchLazy loader={loader} />);
      await act(async () => {
        openAgentConnections();
      });
      await flush(40);

      expect(attempts).toBe(1);
      expect(states.at(-1)).toBe(false);
      expect(host.querySelector('[data-testid="recovered"]')).toBeNull();

      await act(async () => {
        openAgentConnections();
      });
      await flush(40);

      expect(attempts).toBe(2);
      expect(host.querySelector('[data-testid="recovered"]')?.textContent).toBe(
        "connections",
      );
    } finally {
      console.error = origError;
      window.removeEventListener(SHELL_EVENTS.agentState, onState);
    }
  });
});
