"use client";

import type { ReactNode } from "react";
import { useMe } from "./Shell";

/** Saves staff from an empty screen. The service makes the real decision on every request. */
export function OwnerOnly({ children }: { children: ReactNode }) {
  return useMe().role === "owner" ? children : <p>Only the owner can open this screen.</p>;
}
