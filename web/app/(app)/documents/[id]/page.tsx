import type { Metadata } from "next";
import { DocumentDetail } from "./DocumentDetail";

export const metadata: Metadata = { title: "Document" };

export default async function DocumentPage({ params }: PageProps<"/documents/[id]">) {
  return <DocumentDetail id={(await params).id} />;
}
