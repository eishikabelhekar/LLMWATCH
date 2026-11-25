import { ArrowDownRight, ArrowUpRight, Minus } from "lucide-react";
import { cn } from "@/lib/utils";
import { Card, Skeleton } from "./ui/primitives";

/** `goodWhen` decides whether an increase is good (green) or bad (red). Icons + sign carry direction, not color alone. */
export function Kpi({ label, value, change, goodWhen = "down", hint, loading }: {
  label: string; value: React.ReactNode; change?: number | null; goodWhen?: "up" | "down" | "neutral"; hint?: string; loading?: boolean;
}) {
  const has = change !== undefined && change !== null && Number.isFinite(change);
  const up = has && change! > 0.0005, down = has && change! < -0.0005;
  const good = goodWhen === "neutral" ? null : (goodWhen === "up" ? up : down);
  const tone = !has || (!up && !down) || good === null ? "text-muted-foreground" : good ? "text-success" : "text-danger";
  const Icon = up ? ArrowUpRight : down ? ArrowDownRight : Minus;
  return (
    <Card className="p-4">
      <div className="text-xs font-medium text-muted-foreground" title={hint}>{label}</div>
      {loading ? <Skeleton className="mt-2 h-7 w-24" /> : <div className="num mt-1.5 text-xl font-semibold tracking-tight">{value}</div>}
      {has && !loading && (
        <div className={cn("mt-1 flex items-center gap-0.5 text-[11px] font-medium", tone)}>
          <Icon className="h-3 w-3" />{up ? "+" : ""}{(change! * 100).toFixed(1)}% <span className="ml-1 font-normal text-muted-foreground">vs prev. period</span>
        </div>
      )}
    </Card>
  );
}
