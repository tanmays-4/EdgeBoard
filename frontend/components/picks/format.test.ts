import { describe, expect, it } from "vitest";
import { pct, scoreTone, signedPct } from "./format";

describe("format", () => {
  it("formats probabilities and signed returns", () => {
    expect(pct(0.5234)).toBe("52.3%");
    expect(pct(0.5, 0)).toBe("50%");
    expect(signedPct(0.042)).toBe("+4.2%");
    expect(signedPct(-0.013)).toBe("-1.3%");
    expect(signedPct(0)).toBe("+0.0%");
  });

  it("tones bet scores by band", () => {
    expect(scoreTone(80)).toContain("bg-ink");
    expect(scoreTone(60)).toContain("bg-ink/15");
    expect(scoreTone(40)).toContain("bg-raised");
  });
});
