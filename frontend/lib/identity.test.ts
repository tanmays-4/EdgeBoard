import { describe, expect, it } from "vitest";
import { identityHeaders, newId } from "./identity";

describe("identity", () => {
  it("makes UUID v4 ids the backend accepts", () => {
    const ids = new Set(Array.from({ length: 50 }, newId));
    expect(ids.size).toBe(50);
    for (const id of ids) expect(id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
  });

  it("sends no identity headers outside a browser", () => {
    expect(identityHeaders()).toEqual({});
  });
});
