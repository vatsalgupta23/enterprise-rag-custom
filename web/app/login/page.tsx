import type { Metadata } from "next";
import { LoginForm } from "./LoginForm";

export const metadata: Metadata = { title: "Sign in" };

export default function LoginPage() {
  return (
    <main className="mx-auto flex min-h-dvh max-w-5xl flex-col justify-center gap-10 px-4 py-10 md:grid md:grid-cols-2 md:items-center md:gap-16">
      <div>
        <h1 className="text-4xl md:text-5xl">Every answer shows its page</h1>
        <p className="mt-4 max-w-md text-lg">
          Ask about your company&apos;s certificates, orders and contracts, in English or Hindi.
          Each answer is flagged to the page it came from.
        </p>
      </div>
      <LoginForm />
    </main>
  );
}
