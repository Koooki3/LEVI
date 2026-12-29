"use client";
import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import type { LucideIcon } from "lucide-react";
import { Icon } from "./Icon";
import { cx, rovingIndex } from "./internal";

/**
 * The index of the tab with `value`; if there is none (or it is disabled),
 * the first enabled tab, so the list always has one tab stop.
 */
export function selectedIndex(
  items: Array<{ id: string; disabled?: boolean }>,
  value: string,
): number {
  const found = items.findIndex((item) => item.id === value);
  if (found >= 0 && !items[found].disabled) return found;
  const enabled = items.findIndex((item) => !item.disabled);
  return enabled >= 0 ? enabled : 0;
}

/**
 * Measures the active element's offset/width relative to its track so CSS can
 * glide a single compositor-only indicator (`transform: translate3d + scaleX`)
 * without layout thrashing. Returns null in non-layout environments (SSR / tests)
 * where buttons gracefully fall back to border/background active styling.
 */
function useSlidingTrack(
  listRef: React.RefObject<HTMLDivElement | null>,
  itemRefs: React.RefObject<Array<HTMLButtonElement | null>>,
  current: number,
  count: number,
) {
  const [geom, setGeom] = useState<{ left: number; width: number } | null>(
    null,
  );
  const measure = useCallback(() => {
    const list = listRef.current;
    const active = itemRefs.current?.[current];
    if (!list || !active) {
      setGeom(null);
      return;
    }
    const width = active.offsetWidth;
    if (width <= 0) {
      setGeom(null);
      return;
    }
    setGeom({ left: active.offsetLeft, width });
  }, [listRef, itemRefs, current]);

  const useIsoEffect =
    typeof window !== "undefined" ? useLayoutEffect : useEffect;
  useIsoEffect(() => {
    measure();
  }, [measure, count]);

  useEffect(() => {
    const list = listRef.current;
    if (!list || typeof ResizeObserver !== "function") return;
    const ro = new ResizeObserver(measure);
    ro.observe(list);
    return () => ro.disconnect();
  }, [listRef, measure]);

  return geom;
}

export type TabItem = {
  id: string;
  label: ReactNode;
  icon?: LucideIcon;
  disabled?: boolean;
  content?: ReactNode;
};

/**
 * Tabs with the ARIA tabs pattern: one tab stop, ←/→ move and select,
 * Home/End jump. Switching updates state immediately while the underline
 * glides via a compositor-only transform (snaps under reduced motion).
 */
export function Tabs({
  items,
  value,
  onChange,
  label,
  className,
}: {
  items: TabItem[];
  value: string;
  onChange: (id: string) => void;
  /** Accessible name of the tab list. */
  label: string;
  className?: string;
}) {
  const base = useId();
  const listRef = useRef<HTMLDivElement | null>(null);
  const refs = useRef<Array<HTMLButtonElement | null>>([]);
  const current = selectedIndex(items, value);
  const indicator = useSlidingTrack(listRef, refs, current, items.length);

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const index = rovingIndex(
      event.key,
      current,
      items.length,
      "horizontal",
      (i) => Boolean(items[i]?.disabled),
    );
    if (index === null) return;
    event.preventDefault();
    onChange(items[index].id);
    refs.current[index]?.focus();
  };
  const selected = items[current];
  return (
    <div className={cx("ds-tabs", className)}>
      <div
        ref={listRef}
        role="tablist"
        aria-label={label}
        className="ds-tabs__list"
        data-sliding={indicator ? "true" : undefined}
        onKeyDown={onKeyDown}
      >
        {indicator && (
          <span
            aria-hidden="true"
            className="ds-tabs__indicator"
            style={{
              width: `${indicator.width}px`,
              transform: `translate3d(${indicator.left}px, 0, 0)`,
            }}
          />
        )}
        {items.map((item, index) => {
          const isSelected = index === current;
          return (
            <button
              key={item.id}
              ref={(element) => {
                refs.current[index] = element;
              }}
              type="button"
              role="tab"
              id={`${base}-tab-${item.id}`}
              aria-selected={isSelected}
              aria-controls={
                isSelected && item.content !== undefined
                  ? `${base}-panel-${item.id}`
                  : undefined
              }
              tabIndex={isSelected ? 0 : -1}
              disabled={item.disabled}
              className="ds-tab ds-focus"
              onClick={() => onChange(item.id)}
            >
              {item.icon && <Icon icon={item.icon} />}
              <span>{item.label}</span>
            </button>
          );
        })}
      </div>
      {selected?.content !== undefined && (
        <div
          role="tabpanel"
          id={`${base}-panel-${selected.id}`}
          aria-labelledby={`${base}-tab-${selected.id}`}
          tabIndex={0}
          className="ds-tabs__panel ds-focus"
        >
          {selected.content}
        </div>
      )}
    </div>
  );
}

export type SegmentOption = {
  value: string;
  label: ReactNode;
  icon?: LucideIcon;
  /** Accessible name when the label is an icon only. */
  ariaLabel?: string;
  disabled?: boolean;
};

/**
 * A segmented control (a radio group drawn as joined buttons): one tab stop,
 * arrow keys move and select. For 2–5 short, exclusive choices.
 */
export function SegmentedControl({
  options,
  value,
  onChange,
  label,
  size = "md",
  className,
  describedBy,
}: {
  options: SegmentOption[];
  value: string;
  onChange: (value: string) => void;
  label: string;
  size?: "sm" | "md";
  className?: string;
  /** Id of text that explains the group, e.g. why an option is disabled. */
  describedBy?: string;
}) {
  const listRef = useRef<HTMLDivElement | null>(null);
  const refs = useRef<Array<HTMLButtonElement | null>>([]);
  const current = selectedIndex(
    options.map((option) => ({ id: option.value, disabled: option.disabled })),
    value,
  );
  const thumb = useSlidingTrack(listRef, refs, current, options.length);

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const key =
      event.key === "ArrowDown"
        ? "ArrowRight"
        : event.key === "ArrowUp"
          ? "ArrowLeft"
          : event.key;
    const index = rovingIndex(key, current, options.length, "horizontal", (i) =>
      Boolean(options[i]?.disabled),
    );
    if (index === null) return;
    event.preventDefault();
    onChange(options[index].value);
    refs.current[index]?.focus();
  };
  return (
    <div
      ref={listRef}
      role="radiogroup"
      aria-label={label}
      aria-describedby={describedBy}
      className={cx("ds-segmented", `ds-segmented--${size}`, className)}
      data-sliding={thumb ? "true" : undefined}
      onKeyDown={onKeyDown}
    >
      {thumb && (
        <span
          aria-hidden="true"
          className="ds-segmented__thumb"
          style={{
            width: `${thumb.width}px`,
            transform: `translate3d(${thumb.left}px, 0, 0)`,
          }}
        />
      )}
      {options.map((option, index) => {
        const checked = index === current;
        return (
          <button
            key={option.value}
            ref={(element) => {
              refs.current[index] = element;
            }}
            type="button"
            role="radio"
            aria-checked={checked}
            aria-label={option.ariaLabel}
            tabIndex={checked ? 0 : -1}
            disabled={option.disabled}
            className="ds-segment ds-focus"
            onClick={() => onChange(option.value)}
          >
            {option.icon && <Icon icon={option.icon} />}
            {option.label && <span>{option.label}</span>}
          </button>
        );
      })}
    </div>
  );
}
