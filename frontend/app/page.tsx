import { Suspense } from "react";
import { MatchesView } from "@/components/MatchesView";

export default function HomePage() {
  return (
    <Suspense fallback={null}>
      <MatchesView />
    </Suspense>
  );
}
