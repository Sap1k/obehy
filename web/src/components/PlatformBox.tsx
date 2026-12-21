import { shownPlatform, type CallPlatform } from "../lib/platform";
import classes from "./PlatformBox.module.css";

/** The platform, track or post code in its outlined box, as the station board shows it now if it
 * does; filled when that is not the timetable's. Nothing when unknown. */
export function PlatformBox({ call, small = false }: { call: CallPlatform; small?: boolean }) {
  const { code, planned } = shownPlatform(call);
  if (!code) return null;
  const title = `Nástupiště ${code}${planned ? `, změna z ${planned}` : ""}`;
  return (
    <span
      className={`${classes.root} ${small ? classes.sm : ""} ${planned ? classes.changed : ""}`}
      title={title}
      role="img"
      aria-label={title}
    >
      {code}
    </span>
  );
}
