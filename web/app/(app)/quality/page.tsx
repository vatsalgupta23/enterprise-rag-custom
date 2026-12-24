import type { Metadata } from "next";
import { OwnerOnly } from "@/components/OwnerOnly";
import { Quality } from "./Quality";

export const metadata: Metadata = { title: "Quality" };

export default function QualityPage() {
  return (
    <OwnerOnly>
      <Quality />
    </OwnerOnly>
  );
}
