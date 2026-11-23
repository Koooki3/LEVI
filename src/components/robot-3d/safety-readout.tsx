"use client";
// The safety limits in words, beside a 3D view: the floor, the square and the
// rx / ry / rz ranges, each with the current value and whether it is inside.
// The angle ranges are read modulo 2π, as the recording client reads them
// (safety.ts); each has a small bar: the full turn from the range's start,
// the allowed part filled, a mark at the current angle. The text carries
// every fact; the bars are decoration. Reusable (the robot studio can mount it
// with the site configuration's limits, `safetyFromSiteView`).
import type { CSSProperties } from "react";
import { useLocale } from "@/components/levi-locale";
import { fill } from "@/components/viewer/analysis-ui";
import type { SafetyLimits } from "@/lib/replay/declarations";
import {
  checkPose,
  offsetFromRangeStart,
  type LimitCheck,
} from "@/lib/replay/safety";
import "./safety-readout.css";

const TAU = 2 * Math.PI;
const number = (value: number, digits: number) =>
  Number.isFinite(value) ? value.toFixed(digits) : "–";

export interface SafetyReadoutProps {
  limits: SafetyLimits;
  /** The point the limits apply to (x, y, z, metres), or null when unknown. */
  position: ArrayLike<number> | null;
  /** Its roll, pitch, yaw (radians, any wrap), or null. */
  rpy: ArrayLike<number> | null;
}

export function SafetyReadout({ limits, position, rpy }: SafetyReadoutProps) {
  const { t } = useLocale();
  const checks = position
    ? checkPose(position, rpy, limits)
    : checkPose([NaN, NaN, NaN], null, limits);
  const state = (check: LimitCheck | undefined) =>
    t(
      check?.inside === true
        ? "viewer.replay3d.safety.inside"
        : check?.inside === false
          ? "viewer.replay3d.safety.outside"
          : "viewer.replay3d.safety.unknown",
    );
  const find = (name: LimitCheck["name"]) =>
    checks.find((check) => check.name === name);
  const at = (i: number) => (position ? position[i] : NaN);
  const ranges = [
    ["rx", limits.rxRange],
    ["ry", limits.ryRange],
    ["rz", limits.rzRange],
  ] as const;
  return (
    <div className="vw-r3d-safety">
      <p>{t("viewer.replay3d.safety.title")}</p>
      <ul>
        {limits.minZ !== null && (
          <li data-inside={String(find("minZ")?.inside)}>
            {fill(t("viewer.replay3d.safety.minZ"), {
              limit: number(limits.minZ, 3),
              value: number(at(2), 3),
              state: state(find("minZ")),
            })}
          </li>
        )}
        {limits.maxXy !== null && (
          <li data-inside={String(find("maxXy")?.inside)}>
            {fill(t("viewer.replay3d.safety.maxXy"), {
              limit: number(limits.maxXy, 3),
              x: number(at(0), 3),
              y: number(at(1), 3),
              state: state(find("maxXy")),
            })}
          </li>
        )}
        {ranges.map(([axis, range], k) => {
          if (!range) return null;
          const check = find(axis);
          const value = rpy ? rpy[k] : NaN;
          const style = {
            "--vw-r3d-span": (range[1] - range[0]) / TAU,
            "--vw-r3d-at": Number.isFinite(value)
              ? offsetFromRangeStart(value, range[0]) / TAU
              : 0,
          } as CSSProperties;
          return (
            <li key={axis} data-inside={String(check?.inside)}>
              <span
                className="vw-r3d-range"
                aria-hidden="true"
                data-known={Number.isFinite(value)}
                style={style}
              />
              {fill(t("viewer.replay3d.safety.range"), {
                axis,
                lo: number(range[0], 2),
                hi: number(range[1], 2),
                value: number(value, 2),
                state: state(check),
              })}
            </li>
          );
        })}
      </ul>
      {limits.note && (
        <p>{fill(t("viewer.replay3d.safety.note"), { note: limits.note })}</p>
      )}
    </div>
  );
}
