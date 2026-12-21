import { shownPlatform } from "./platform";

const shown = (platform: string | null, live?: string | null, sector?: string | null) =>
  shownPlatform({ platform, live_platform: live, live_sector: sector });

describe("shownPlatform", () => {
  it("shows the timetable's until a board shows one", () => {
    expect(shown("2/3")).toEqual({ code: "2/3", planned: null });
    expect(shown("2/3", null, null)).toEqual({ code: "2/3", planned: null });
    expect(shown(null)).toEqual({ code: null, planned: null });
  });

  it("shows the board's with its sector", () => {
    expect(shown("2/3", "2/3", "J")).toEqual({ code: "2/3J", planned: null });
    expect(shown(null, "4", "S")).toEqual({ code: "4S", planned: null });
    expect(shown(null, "2", "B-D")).toEqual({ code: "2 B-D", planned: null });
  });

  it("names the timetable's when the board shows another", () => {
    expect(shown("2/3", "1/1")).toEqual({ code: "1/1", planned: "2/3" });
    expect(shown("3", "4", "S")).toEqual({ code: "4S", planned: "3" });
  });

  it("takes a platform or track named alone for the same one", () => {
    expect(shown("3", "2/3").planned).toBeNull();
    expect(shown("2/3", "2").planned).toBeNull();
    expect(shown("4", "2/3").planned).toBe("4");
  });
});
