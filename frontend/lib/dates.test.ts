import { describe, expect, it } from "vitest";
import { addDays, dateStrip, kickoffTime, localDay } from "./dates";

describe("dates", () => {
  it("adds days across month, year and DST boundaries", () => {
    expect(addDays("2026-01-31", 1)).toBe("2026-02-01");
    expect(addDays("2026-12-31", 1)).toBe("2027-01-01");
    expect(addDays("2026-03-29", -1)).toBe("2026-03-28"); // EU clocks change on 29 Mar 2026
    expect(addDays("2028-02-28", 1)).toBe("2028-02-29"); // leap year
  });

  it("gives the calendar day in the viewer's zone", () => {
    const late = new Date("2026-12-27T20:30:00Z");
    expect(localDay(late, "UTC")).toBe("2026-12-27");
    expect(localDay(late, "Asia/Kolkata")).toBe("2026-12-28"); // 02:00 next day in IST
    expect(localDay(late, "America/New_York")).toBe("2026-12-27");
  });

  it("builds a strip from yesterday to +7 days", () => {
    const strip = dateStrip("2026-12-27");
    expect(strip).toHaveLength(9);
    expect(strip.slice(0, 3).map((d) => d.label)).toEqual(["Yesterday", "Today", "Tomorrow"]);
    expect(strip[0].day).toBe("2026-12-26");
    expect(strip[8].day).toBe("2027-01-03");
  });

  it("formats kick-off in the viewer's zone", () => {
    expect(kickoffTime("2026-12-27T14:00:00Z", "Asia/Kolkata")).toBe("19:30");
  });
});
