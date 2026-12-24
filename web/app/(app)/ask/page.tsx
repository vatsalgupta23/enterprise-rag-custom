import type { Metadata } from "next";
import { Ask } from "./Ask";

export const metadata: Metadata = { title: "Ask" };

export default function AskPage() {
  return <Ask />;
}
