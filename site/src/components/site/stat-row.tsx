import { Stats } from "@/components/site/kit";

export function StatRow({ stats }: { stats: readonly { value: string; label: string; sub?: string }[] }) {
  return <Stats items={stats} />;
}
