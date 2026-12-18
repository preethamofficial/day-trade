export type PageKey = "dashboard" | "brokers" | "trading" | "planner" | "portfolio" | "orders" | "reports" | "settings";

export type NotifyTone = "good" | "warn" | "bad" | "info";

export interface PageProps {
  onNotify: (tone: NotifyTone, text: string) => void;
  onNavigate: (page: PageKey) => void;
  refreshKey: number;
}
