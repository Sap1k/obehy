/** A call's platform as the API gives it: the timetable's and what the station board shows now. */
export interface CallPlatform {
  platform: string | null;
  live_platform?: string | null;
  live_sector?: string | null;
}

/** The platform to go to: the station board's with its sector (`2/3J`, `2 B-D`), else the
 * timetable's. `planned` is the timetable's when the board shows another one. */
export function shownPlatform(call: CallPlatform): { code: string | null; planned: string | null } {
  const { platform, live_platform: live, live_sector: sector } = call;
  if (!live) return { code: platform, planned: null };
  const code = sector ? `${live}${sector.length > 1 ? " " : ""}${sector}` : live;
  return { code, planned: platform && !same(platform, live) ? platform : null };
}

/** One may name the platform and track (`2/3`) and the other only either (`3`): no change. */
function same(a: string, b: string): boolean {
  if (a === b) return true;
  const [x, y] = [a.split("/"), b.split("/")];
  return x.length !== y.length && (x.length === 1 ? y.includes(a) : x.includes(b));
}
