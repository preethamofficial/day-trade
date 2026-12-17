import { describe, expect, it } from "vitest";
import { inr, pct, signedInr, statusTone, titleCase, todayIst } from "../services/format";

describe("format helpers", () => {
  it("formats INR with two decimals", () => {
    expect(inr(1234.5)).toMatch(/1,234\.50/);
  });
  it("signedInr adds plus for positive values", () => {
    expect(signedInr(100)).toContain("+");
  });
  it("pct adds plus for positive values", () => {
    expect(pct(5)).toBe("+5.00%");
  });
  it("titleCase converts snake case", () => {
    expect(titleCase("emergency_stop")).toBe("Emergency Stop");
  });
  it("statusTone marks emergency stop as bad", () => {
    expect(statusTone("emergency_stop")).toBe("bad");
  });
  it("todayIst returns ISO date", () => {
    expect(todayIst()).toMatch(/^\d{4}-\d{2}-\d{2}$/);
  });
});