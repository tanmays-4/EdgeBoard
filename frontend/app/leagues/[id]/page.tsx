import { CompetitionView } from "@/components/leagues/CompetitionView";

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <CompetitionView id={id} />;
}
