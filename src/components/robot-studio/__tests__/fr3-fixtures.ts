import { FR3_INITIAL_JOINTS } from "@/lib/robot-studio/fr3-kinematics";
import type { ManualAnchor } from "../manual-api";

/** The initial FR3 joints as the seven-joint tuple the wire types ask for
 * (the library keeps them as a plain readonly list). */
export function initialJoints(): ManualAnchor["joints_rad"] {
  if (FR3_INITIAL_JOINTS.length !== 7)
    throw new Error("the FR3 has seven joints");
  return [...FR3_INITIAL_JOINTS] as ManualAnchor["joints_rad"];
}
