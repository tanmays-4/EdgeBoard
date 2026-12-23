import type { Metadata } from "next";
import { Suspense } from "react";
import { PicksView } from "@/components/picks/PicksView";

export const metadata: Metadata = { title: "Picks" };

export default function PicksPage() {
  return (
    <Suspense fallback={null}>
      <PicksView />
    </Suspense>
  );
}
