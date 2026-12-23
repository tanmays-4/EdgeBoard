import type { Metadata } from "next";
import { LeaguesView } from "@/components/leagues/LeaguesView";

export const metadata: Metadata = { title: "Leagues" };

export default function Page() {
  return <LeaguesView />;
}
