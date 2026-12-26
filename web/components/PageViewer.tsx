"use client";

import { type KeyboardEvent as Pressed, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { apiFetch, messageOf } from "@/lib/api";
import { flagClass } from "./Flag";
import { PageText } from "./PageText";

type Page = { number: number; text: string; read_by_ai: boolean; has_image: boolean };
type Info = { title: string; page_count: number };

const BESIDE = "(min-width: 64rem)";
const watchWidth = (changed: () => void) => {
  const width = window.matchMedia(BESIDE);
  width.addEventListener("change", changed);
  return () => width.removeEventListener("change", changed);
};

/**
 * Shows one page of a document, beside the screen on a computer and over it on a phone.
 * Give it a new `key` to open somewhere else.
 */
export function PageViewer({
  documentId,
  page: firstPage,
  flag,
  takeFocus = true,
  onClose,
}: {
  documentId: string;
  page: number;
  flag?: number;
  takeFocus?: boolean;
  onClose: () => void;
}) {
  const [number, setNumber] = useState(firstPage);
  const [info, setInfo] = useState<Info | null>(null);
  const [page, setPage] = useState<Page | null>(null);
  const [wantsText, setWantsText] = useState(false);
  const [problem, setProblem] = useState("");
  const close = useRef<HTMLButtonElement>(null);
  // On a phone it covers the screen, so it has to act as a dialog.
  const covers = !useSyncExternalStore(watchWidth, () => window.matchMedia(BESIDE).matches, () => true);

  useEffect(() => {
    const opener = document.activeElement;
    if (takeFocus || covers) close.current?.focus();
    return () => {
      // Only if nothing else has been chosen since.
      if (document.activeElement === document.body && opener instanceof HTMLElement) opener.focus();
    };
  }, [takeFocus, covers]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  useEffect(() => {
    apiFetch<Info>(`/documents/${documentId}`).then(setInfo, (e) => setProblem(messageOf(e)));
  }, [documentId]);

  useEffect(() => {
    let current = true;
    apiFetch<Page>(`/documents/${documentId}/pages/${number}`).then(
      (loaded) => current && setPage(loaded),
      (error) => current && setProblem(messageOf(error)),
    );
    return () => {
      current = false;
    };
  }, [documentId, number]);

  function turnTo(next: number) {
    setProblem("");
    setNumber(next);
  }

  function keepInside(event: Pressed<HTMLElement>) {
    if (!covers || event.key !== "Tab") return;
    const all = event.currentTarget.querySelectorAll<HTMLElement>("a[href], button:not(:disabled)");
    const [first, last] = [all[0], all[all.length - 1]];
    const edge = event.shiftKey ? first : last;
    if (document.activeElement !== edge) return;
    event.preventDefault();
    (event.shiftKey ? last : first).focus();
  }

  const ready = page?.number === number ? page : null;
  const showText = wantsText || !ready?.has_image;
  const last = info?.page_count ?? number;

  return (
    <section
      role={covers ? "dialog" : undefined}
      aria-modal={covers || undefined}
      onKeyDown={keepInside}
      aria-label="Source page"
      className={`${flag ? flagClass(flag) : ""} flag-edge slide-in fixed inset-0 z-10 flex flex-col bg-white lg:sticky lg:inset-auto lg:top-6 lg:h-[calc(100dvh-3rem)] lg:min-w-0`}
    >
      <div className="flex items-start gap-3 border-b border-steel-line px-4 py-3">
        <div className="min-w-0 flex-1">
          <h2 className="text-lg break-words">{info?.title ?? "Opening"}</h2>
          <p className="text-steel-text">
            Page {number} of {last}
          </p>
        </div>
        <button ref={close} className="button-quiet" onClick={onClose}>
          Close
        </button>
      </div>
      <div className="flex flex-wrap items-center gap-x-4 px-4 py-2">
        <button className="button-text min-h-11 disabled:opacity-40" disabled={number <= 1} onClick={() => turnTo(number - 1)}>
          Previous
        </button>
        <button className="button-text min-h-11 disabled:opacity-40" disabled={number >= last} onClick={() => turnTo(number + 1)}>
          Next
        </button>
        {ready?.has_image && (
          <button className="button-text min-h-11" onClick={() => setWantsText(!wantsText)}>
            {showText ? "Picture" : "Text"}
          </button>
        )}
        <a className="button-text ml-auto flex min-h-11 items-center" href={`/api/documents/${documentId}/file`} download>
          Download file
        </a>
      </div>
      <div className="min-h-0 flex-1 overflow-auto bg-steel p-3">
        {problem && (
          <p role="alert" className="bg-white p-4 text-red">
            {problem}
          </p>
        )}
        {ready && showText && (
          <div className="bg-white p-4">
            {ready.read_by_ai && (
              <p className="mb-3 text-steel-text">
                AI read this text from a picture. Check the picture before relying on a number.
              </p>
            )}
            <PageText text={ready.text} />
          </div>
        )}
        {ready && !showText && (
          // Private and made for each request, so there is nothing for next/image to improve.
          // eslint-disable-next-line @next/next/no-img-element
          <img
            src={`/api/documents/${documentId}/pages/${number}/image`}
            alt={`Page ${number} of ${info?.title ?? "document"}`}
            className="mx-auto h-auto w-full max-w-3xl"
          />
        )}
      </div>
    </section>
  );
}
