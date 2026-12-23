import type { Metadata } from "next";
import { TrackRecordView } from "@/components/wallet/TrackRecordView";

export const metadata: Metadata = { title: "Track record" };

export default function Page() {
  return <TrackRecordView />;
}
