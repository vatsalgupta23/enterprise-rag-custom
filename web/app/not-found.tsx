import Link from "next/link";

export default function NotFound() {
  return (
    <main className="mx-auto max-w-xl px-4 py-24">
      <h1 className="text-3xl">This page doesn&apos;t exist</h1>
      <p className="mt-3">
        The link may be old. <Link className="button-text" href="/ask">Go to Ask</Link>
      </p>
    </main>
  );
}
