export function fmtNumberInput(value: number | string | null | undefined): string {
  if (value === null || value === undefined) return "";
  return String(value);
}

export function toNumber(value: string): number {
  return Number(String(value).replace(/,/g, "").trim());
}

export const MODE_INFO: Record<string, { name: string; short: string; detail: string }> = {
  analysis: {
    name: "Analysis Only",
    short: "Mode A",
    detail: "The AI scans and explains ideas. No proposals and no orders are created.",
  },
  approval: {
    name: "Approval Required",
    short: "Mode B",
    detail: "The AI proposes trades. You approve or reject each one. Risk checks run again on approval.",
  },
  automation: {
    name: "Bounded Automation",
    short: "Mode C",
    detail: "Paper orders can run only inside an explicit, time-limited, revocable session that you authorize.",
  },
};
