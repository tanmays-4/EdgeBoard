import type { Metadata } from "next";
import { ParlaysView } from "@/components/wallet/ParlaysView";

export const metadata: Metadata = { title: "Parlays" };

export default function Page() {
  return <ParlaysView />;
}
