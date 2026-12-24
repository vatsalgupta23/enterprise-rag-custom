import type { Metadata } from "next";
import { OwnerOnly } from "@/components/OwnerOnly";
import { TraceDetail } from "./TraceDetail";

export const metadata: Metadata = { title: "How an answer was made" };

export default async function TracePage({ params }: PageProps<"/activity/[id]">) {
  return (
    <OwnerOnly>
      <TraceDetail id={(await params).id} />
    </OwnerOnly>
  );
}
