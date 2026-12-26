"use client";

import { type FormEvent, useState } from "react";
import { messageOf, openFresh, sendJson } from "@/lib/api";

export function LoginForm() {
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setProblem("");
    try {
      await sendJson("POST", "/auth/login", {
        email: form.get("email"),
        password: form.get("password"),
      });
      openFresh("/ask");
    } catch (error) {
      setProblem(messageOf(error));
      setBusy(false);
    }
  }

  return (
    <form method="post" onSubmit={signIn} className="rounded-md bg-white p-6 md:p-8">
      <label htmlFor="email" className="font-medium">
        Email
      </label>
      <input id="email" name="email" type="email" autoComplete="username" required className="input mt-1" />
      <label htmlFor="password" className="mt-4 block font-medium">
        Password
      </label>
      <input
        id="password"
        name="password"
        type="password"
        autoComplete="current-password"
        required
        className="input mt-1"
      />
      <p role="alert" className="min-h-7 pt-1 text-red">
        {problem}
      </p>
      <button className="button mt-2 w-full" disabled={busy}>
        {busy ? "Signing in" : "Sign in"}
      </button>
    </form>
  );
}
