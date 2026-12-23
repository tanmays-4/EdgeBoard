import { Suspense } from "react";
import { MatchPage } from "@/components/match/MatchPage";

/** Match centre: header + Overview, Lineups, Stats, Head-to-head, Table, News, Prediction tabs. */
export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return (
    <Suspense fallback={null}>
      <MatchPage id={id} />
    </Suspense>
  );
}
