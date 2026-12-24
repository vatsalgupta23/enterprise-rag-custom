import type { Metadata } from "next";
import { Anek_Devanagari, Anek_Latin } from "next/font/google";
import { connection } from "next/server";
import "./globals.css";

const latin = Anek_Latin({ variable: "--font-anek", subsets: ["latin"], axes: ["wdth"] });
const devanagari = Anek_Devanagari({
  variable: "--font-anek-devanagari",
  subsets: ["devanagari"],
  axes: ["wdth"],
});

export const metadata: Metadata = {
  title: "Document assistant",
  description: "Find a company document, or ask a question and see the page the answer came from.",
};

export default async function RootLayout({ children }: LayoutProps<"/">) {
  // Pages are made for each request, because the content policy changes each time.
  await connection();
  return (
    <html lang="en" className={`${latin.variable} ${devanagari.variable} antialiased`}>
      <body>{children}</body>
    </html>
  );
}
