"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { apiFetch, messageOf } from "@/lib/api";
import { showTime } from "@/lib/documents";

type Trace = { id: string; created_at: string; question: string; found: boolean; user_name: string | null };
type AuditEvent = { id: number; action: string; created_at: string; user_name: string | null; detail: { page?: number } };

const DID: Record<string, string> = {
  login: "signed in",
  login_failed: "failed to sign in",
  logout: "signed out",
  folder_created: "created a folder",
  folder_access_changed: "changed who can see a folder",
  document_uploaded: "added a document",
  document_opened: "opened a document",
  document_deleted: "deleted a document",
  question_asked: "asked a question",
};
const EVENTS_PER_LOAD = 50;

export function Activity() {
  const [view, setView] = useState<"answers" | "events">("answers");
  const [traces, setTraces] = useState<Trace[] | null>(null);
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [more, setMore] = useState(true);
  const [problem, setProblem] = useState("");

  useEffect(() => {
    apiFetch<Trace[]>("/traces?limit=100").then(setTraces, (e) => setProblem(messageOf(e)));
  }, []);

  async function loadEvents() {
    const before = events.at(-1)?.id;
    try {
      const next = await apiFetch<AuditEvent[]>(
        `/audit?limit=${EVENTS_PER_LOAD}${before ? `&before=${before}` : ""}`,
      );
      setEvents([...events, ...next]);
      setMore(next.length === EVENTS_PER_LOAD);
    } catch (error) {
      setProblem(messageOf(error));
    }
  }

  function show(next: "answers" | "events") {
    setView(next);
    if (next === "events" && events.length === 0) loadEvents();
  }

  const list = "mt-5 divide-y divide-steel-line rounded-md bg-white px-4";
  const tab = "button-quiet aria-pressed:border-ink aria-pressed:bg-ink aria-pressed:text-white";
  return (
    <>
      <h1 className="text-3xl md:text-4xl">Activity</h1>
      <div className="mt-5 flex gap-2" role="group" aria-label="Show">
        <button className={tab} aria-pressed={view === "answers"} onClick={() => show("answers")}>Answers</button>
        <button className={tab} aria-pressed={view === "events"} onClick={() => show("events")}>Everything else</button>
      </div>
      {problem && <p role="alert" className="mt-4 text-red">{problem}</p>}
      {view === "answers" && traces?.length === 0 && <p className="mt-5">No questions have been asked yet.</p>}
      {view === "answers" && !!traces?.length && (
        <ul className={list}>
          {traces.map((trace) => (
            <li key={trace.id} className="py-3">
              <Link className="button-text break-words" href={`/activity/${trace.id}`}>{trace.question}</Link>
              <p className="text-steel-text">
                {trace.user_name ?? "A former user"}, {showTime(trace.created_at)}
                {!trace.found && ". No answer found"}
              </p>
            </li>
          ))}
        </ul>
      )}
      {view === "events" && events.length > 0 && (
        <>
          <ul className={list}>
            {events.map((event) => (
              <li key={event.id} className="flex flex-wrap justify-between gap-x-6 py-2">
                <span>
                  {event.user_name ?? "A former user"} {DID[event.action] ?? event.action}
                  {event.detail.page ? `, page ${event.detail.page}` : ""}
                </span>
                <span className="text-steel-text">{showTime(event.created_at)}</span>
              </li>
            ))}
          </ul>
          {more && <button className="button-quiet mt-4" onClick={loadEvents}>Show older</button>}
        </>
      )}
    </>
  );
}
