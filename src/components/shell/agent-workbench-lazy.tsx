"use client";
/**
 * Defers loading the full Agent Workbench bundle until the user first opens
 * it (header toggle, Command Palette, Home task row, or `?agent_run=` link).
 * Once loaded, the drawer stays mounted so unsaved draft edits survive close.
 */
import {
  Component,
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useState,
  type ComponentType,
  type ReactNode,
} from "react";
import { SHELL_EVENTS } from "./shell-events";

export type AgentOpenIntent =
  | { kind: "toggle" }
  | { kind: "close" }
  | { kind: "connections" }
  | { kind: "task"; runId?: string };

export type VersionedAgentIntent = {
  intent: AgentOpenIntent;
  version: number;
};

export type AgentDrawerProps = {
  initialIntent?: VersionedAgentIntent | null;
  onReady?: () => void;
};

class AgentLazyErrorBoundary extends Component<
  { children: ReactNode; onFailure: () => void },
  { failed: boolean }
> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch() {
    this.props.onFailure();
  }

  render() {
    return this.state.failed ? null : this.props.children;
  }
}

const defaultLoader = () => import("@/components/agent-workbench");

export function AgentWorkbenchLazy({
  loader = defaultLoader,
}: {
  loader?: () => Promise<{ default: ComponentType<AgentDrawerProps> }>;
} = {}) {
  const [loaded, setLoaded] = useState(false);
  const [ready, setReady] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [queued, setQueued] = useState<VersionedAgentIntent | null>(null);
  const LazyDrawer = useMemo(
    () => lazy(loader),
    // `attempt` forces a fresh lazy wrapper after a failed chunk import so the
    // user's next click retries instead of hitting a permanently rejected cache.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [loader, attempt],
  );

  const handleReady = useCallback(() => {
    setReady(true);
  }, []);

  const handleFailure = useCallback(() => {
    setLoaded(false);
    setReady(false);
    setQueued(null);
    setAttempt((n) => n + 1);
    window.dispatchEvent(
      new CustomEvent(SHELL_EVENTS.agentState, { detail: { open: false } }),
    );
  }, []);

  useEffect(() => {
    if (ready) return;
    if (!loaded) {
      try {
        const runParam = new URLSearchParams(window.location.search).get(
          "agent_run",
        );
        if (runParam) {
          setQueued((prev) => ({
            intent: { kind: "task", runId: runParam },
            version: (prev?.version ?? 0) + 1,
          }));
          setLoaded(true);
          return;
        }
      } catch {
        // Ignore non-browser environments.
      }
    }

    const enqueue = (next: AgentOpenIntent) => {
      setQueued((prev) => {
        // Toggle during the async chunk-load window flips open/close cleanly
        // instead of dropping the user's cancel intent.
        const resolved: AgentOpenIntent =
          next.kind === "toggle" && prev && prev.intent.kind !== "close"
            ? { kind: "close" }
            : next;
        return { intent: resolved, version: (prev?.version ?? 0) + 1 };
      });
      setLoaded(true);
    };

    const onToggle = () => enqueue({ kind: "toggle" });
    const onConnections = () => enqueue({ kind: "connections" });
    const onTask = (event: Event) => {
      const detail = (event as CustomEvent<{ runId?: string } | undefined>)
        .detail;
      enqueue({ kind: "task", runId: detail?.runId });
    };

    window.addEventListener(SHELL_EVENTS.agentToggle, onToggle);
    window.addEventListener(SHELL_EVENTS.agentConnections, onConnections);
    window.addEventListener(SHELL_EVENTS.agentOpenTask, onTask);
    return () => {
      window.removeEventListener(SHELL_EVENTS.agentToggle, onToggle);
      window.removeEventListener(SHELL_EVENTS.agentConnections, onConnections);
      window.removeEventListener(SHELL_EVENTS.agentOpenTask, onTask);
    };
  }, [loaded, ready]);

  if (!loaded) return null;
  return (
    <AgentLazyErrorBoundary key={attempt} onFailure={handleFailure}>
      <Suspense fallback={null}>
        <LazyDrawer initialIntent={queued} onReady={handleReady} />
      </Suspense>
    </AgentLazyErrorBoundary>
  );
}
