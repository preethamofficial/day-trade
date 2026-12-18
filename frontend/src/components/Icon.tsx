export type IconName =
  | "dashboard"
  | "broker"
  | "spark"
  | "portfolio"
  | "orders"
  | "report"
  | "settings"
  | "logout"
  | "shield"
  | "bolt"
  | "pause"
  | "play"
  | "stop"
  | "refresh"
  | "plus"
  | "sun"
  | "moon"
  | "warning"
  | "target";

const PATHS: Record<IconName, string> = {
  dashboard: "M3 3h7v7H3zM14 3h7v4h-7zM14 11h7v10h-7zM3 14h7v7H3z",
  broker: "M9 3v6M15 3v6M6 9h12v4a6 6 0 0 1-12 0zM12 19v2",
  spark: "M12 2l2.2 5.8L20 10l-5.8 2.2L12 18l-2.2-5.8L4 10l5.8-2.2z",
  portfolio: "M4 20V10M10 20V4M16 20v-7M22 20H2",
  orders: "M4 6h16M4 12h16M4 18h10",
  report: "M6 3h9l4 4v14H6zM14 3v5h5M9 13h6M9 17h6",
  settings: "M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M19.1 4.9L17 7M7 17l-2.1 2.1",
  logout: "M10 4H5v16h5M14 8l4 4-4 4M18 12H9",
  shield: "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z",
  bolt: "M13 2L4 14h7l-1 8 9-12h-7z",
  pause: "M7 4v16M17 4v16",
  play: "M6 4l14 8-14 8z",
  stop: "M5 5h14v14H5z",
  refresh: "M20 11a8 8 0 1 0-2.3 6.3M20 4v7h-7",
  plus: "M12 5v14M5 12h14",
  sun: "M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5L19 19M19 5l-1.5 1.5M6.5 17.5L5 19",
  moon: "M20 14.5A8.5 8.5 0 0 1 9.5 4 8.5 8.5 0 1 0 20 14.5z",
  warning: "M12 3l10 18H2zM12 9v5M12 17.5v.5",
  target: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 1v3M12 20v3M1 12h3M20 12h3",
};

export function Icon({ name, size = 16 }: { name: IconName; size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={PATHS[name]} />
    </svg>
  );
}
