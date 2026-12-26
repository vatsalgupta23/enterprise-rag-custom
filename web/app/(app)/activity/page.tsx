import type { Metadata } from "next";
import { OwnerOnly } from "@/components/OwnerOnly";
import { Activity } from "./Activity";

export const metadata: Metadata = { title: "Activity" };

export default function ActivityPage() {
  return (
    <OwnerOnly>
      <Activity />
    </OwnerOnly>
  );
}
