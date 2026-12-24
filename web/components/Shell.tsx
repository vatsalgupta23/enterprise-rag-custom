"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { createContext, type ReactNode, useContext, useEffect, useState } from "react";
import { apiFetch, type Me, messageOf, openFresh, sendJson } from "@/lib/api";

const MeContext = createContext<Me | null>(null);

export function useMe(): Me {
  const me = useContext(MeContext);
  if (!me) throw new Error("useMe is only for screens inside Shell");
  return me;
}

const SCREENS = [
  { href: "/ask", name: "Ask", ownerOnly: false },
  { href: "/documents", name: "Documents", ownerOnly: false },
  { href: "/quality", name: "Quality", ownerOnly: true },
  { href: "/activity", name: "Activity", ownerOnly: true },
];

/** The bar at the top of every signed-in screen. Loads who is signed in before showing any. */
export function Shell({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [problem, setProblem] = useState("");
  const path = usePathname();

  useEffect(() => {
    apiFetch<Me>("/auth/me").then(setMe, (error) => setProblem(messageOf(error)));
  }, []);

  async function signOut() {
    try {
      await sendJson("POST", "/auth/logout");
      openFresh("/login");
    } catch (error) {
      setProblem(messageOf(error));
    }
  }

  return (
    <>
      <header className="border-b border-steel-line bg-white">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-x-6 px-4 md:px-6">
          <p className="min-h-6 py-2 font-semibold md:mr-4">{me?.company.name}</p>
          <button className="button-text ml-auto min-h-11 md:order-last" onClick={signOut}>
            Sign out
          </button>
          <nav aria-label="Screens" className="-mx-1 flex w-full gap-1 md:w-auto">
            {SCREENS.filter((screen) => !screen.ownerOnly || me?.role === "owner").map((screen) => (
              <Link
                key={screen.href}
                href={screen.href}
                aria-current={path.startsWith(screen.href) ? "page" : undefined}
                className="flex min-h-11 items-center border-b-4 border-transparent px-2 font-medium text-steel-text hover:text-text aria-[current]:border-ink aria-[current]:text-text sm:px-3"
              >
                {screen.name}
              </Link>
            ))}
          </nav>
        </div>
      </header>
      {me?.company.data_class === "fictional" && (
        <p className="bg-ink px-4 py-1 text-center text-base text-white">
          Demo data. Don&apos;t upload real documents.
        </p>
      )}
      <main className="mx-auto max-w-7xl px-4 py-6 md:px-6 md:py-8">
        {problem && (
          <p role="alert" className="mb-4 rounded-md bg-red-wash px-4 py-3 text-red">
            {problem}
          </p>
        )}
        {me && <MeContext value={me}>{children}</MeContext>}
      </main>
    </>
  );
}
