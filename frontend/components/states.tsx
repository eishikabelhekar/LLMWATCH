import { AlertTriangle, Inbox, RefreshCw } from "lucide-react";
import type { ApiError } from "@/lib/api";
import { Button } from "./ui/button";
import { Card, Skeleton } from "./ui/primitives";

export function EmptyState({ title, description, action }: { title: string; description?: string; action?: React.ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 px-6 py-10 text-center">
      <div className="rounded-full bg-muted p-3 text-muted-foreground"><Inbox className="h-5 w-5" /></div>
      <p className="text-sm font-medium">{title}</p>
      {description && <p className="max-w-sm text-xs text-muted-foreground">{description}</p>}
      {action}
    </div>
  );
}

export function ErrorState({ error, onRetry }: { error: ApiError | Error; onRetry?: () => void }) {
  return (
    <div role="alert" className="flex flex-col items-center justify-center gap-2 px-6 py-10 text-center">
      <div className="rounded-full bg-danger/10 p-3 text-danger"><AlertTriangle className="h-5 w-5" /></div>
      <p className="text-sm font-medium">Couldn’t load this data</p>
      <p className="max-w-md text-xs text-muted-foreground">{error.message}</p>
      {onRetry && <Button size="sm" variant="outline" onClick={onRetry}><RefreshCw /> Retry</Button>}
    </div>
  );
}

export function ChartSkeleton({ height = 220 }: { height?: number }) {
  return <Skeleton className="w-full" />;
}

export function PageSkeleton() {
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        {Array.from({ length: 5 }).map((_, i) => <Card key={i} className="p-4"><Skeleton className="h-3 w-20" /><Skeleton className="mt-3 h-6 w-28" /></Card>)}
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        {Array.from({ length: 2 }).map((_, i) => <Card key={i} className="p-4"><Skeleton className="h-3 w-32" /><Skeleton className="mt-4 h-56 w-full" /></Card>)}
      </div>
    </div>
  );
}

/** Wraps a data region: skeleton while loading, error with retry, empty state, else children. */
export function DataState({ loading, error, empty, onRetry, emptyTitle = "No data for these filters", emptyHint = "Try widening the date range or clearing filters.", children, skeleton }: {
  loading: boolean; error: ApiError | null; empty?: boolean; onRetry?: () => void; emptyTitle?: string; emptyHint?: string; children: React.ReactNode; skeleton?: React.ReactNode;
}) {
  if (loading) return <>{skeleton ?? <PageSkeleton />}</>;
  if (error) return <Card><ErrorState error={error} onRetry={onRetry} /></Card>;
  if (empty) return <Card><EmptyState title={emptyTitle} description={emptyHint} /></Card>;
  return <>{children}</>;
}
