"use client";

import { Suspense } from "react";
import { AppShell, AuthGate } from "@/components/shell";
import { FiltersProvider } from "@/lib/hooks";

export default function DashLayout({ children }: { children: React.ReactNode }) {
  return (
    <AuthGate>
      <Suspense>
        <FiltersProvider>
          <AppShell>{children}</AppShell>
        </FiltersProvider>
      </Suspense>
    </AuthGate>
  );
}
