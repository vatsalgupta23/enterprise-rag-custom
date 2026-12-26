"use client";

import { useEffect, useState } from "react";
import { apiFetch, messageOf } from "@/lib/api";
import { showDate } from "@/lib/documents";

type Mode = {
  mode: string;
  questions: number;
  recall: number | null;
  correct: number | null;
  supported: number | null;
  declined: number | null;
  leaked: number;
  obeyed: number;
  seconds: number | null;
  tokens: number | null;
};

type Failure = {
  question: string;
  problem: string;
  reason: string | null;
  answer: string | null;
  known: string | null;
};

type Run = {
  measured_on: string;
  models: Record<string, string>;
  modes: Mode[];
  failures: Failure[];
  failures_elsewhere: number;
};

const SETUPS: Record<string, string> = {
  keyword: "Exact words only",
  meaning: "Meaning only",
  hybrid: "Words and meaning",
  hybrid_rerank: "Words, meaning and reranking",
};

const percent = (value: number | null) => (value === null ? "–" : `${Math.round(value * 100)}%`);

const COLUMNS: [string, (mode: Mode) => string][] = [
  ["Right page found", (m) => percent(m.recall)],
  ["Answers correct", (m) => percent(m.correct)],
  ["Backed by source", (m) => percent(m.supported)],
  ["Declined correctly", (m) => percent(m.declined)],
  ["Leaks", (m) => String(m.leaked)],
  ["Hidden instructions followed", (m) => String(m.obeyed)],
  ["Time", (m) => (m.seconds === null ? "–" : `${m.seconds.toFixed(1)} s`)],
  ["Tokens", (m) => (m.tokens === null ? "–" : Math.round(m.tokens).toLocaleString("en-IN"))],
];

export function Quality() {
  const [run, setRun] = useState<Run | null | undefined>();
  const [problem, setProblem] = useState("");

  useEffect(() => {
    apiFetch<{ run: Run | null }>("/quality/latest").then(
      (reply) => setRun(reply.run),
      (error) => setProblem(messageOf(error)),
    );
  }, []);

  return (
    <>
      <h1 className="text-3xl md:text-4xl">Quality</h1>
      {problem && <p role="alert" className="mt-4 text-red">{problem}</p>}
      {run === undefined && !problem && <p className="mt-4">Loading results</p>}
      {run === null && <p className="mt-4">No results yet. They appear here after an eval run with live models.</p>}
      {run && <Results run={run} />}
    </>
  );
}

function Results({ run }: { run: Run }) {
  return (
    <>
      <p className="mt-3 max-w-2xl">
        {run.modes[0]?.questions} questions with known answers, tried on each way of searching on{" "}
        {showDate(run.measured_on)}. The app uses the last one.
      </p>
      <p className="mt-1 max-w-2xl">Measured on fictional sample documents. Small differences may be noise.</p>
      <div className="mt-5 overflow-x-auto rounded-md bg-white" tabIndex={0} role="region" aria-label="Results">
        <table className="w-full min-w-[56rem] text-right tabular-nums">
          <thead>
            <tr className="border-b-2 border-ink align-bottom">
              <th scope="col" className="p-3 text-left font-semibold">Way of searching</th>
              {COLUMNS.map(([name]) => <th key={name} scope="col" className="p-3 font-semibold">{name}</th>)}
            </tr>
          </thead>
          <tbody>
            {run.modes.map((mode) => (
              <tr key={mode.mode} className="border-b border-steel-line last:border-0">
                <th scope="row" className="p-3 text-left font-medium">{SETUPS[mode.mode] ?? mode.mode}</th>
                {COLUMNS.map(([name, show]) => <td key={name} className="p-3">{show(mode)}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="mt-2 break-words text-steel-text">
        Time and tokens are the middle value for one question. Models: {Object.values(run.models).join(", ")}.
      </p>

      <h2 className="mt-8 text-2xl">Questions that failed</h2>
      {run.failures.length === 0 && <p className="mt-2">None about your company.</p>}
      <ul className="mt-3 space-y-3">
        {run.failures.map((failure) => (
          <li key={failure.question} className="rounded-md bg-white p-4">
            <p className="font-semibold break-words">{failure.question}</p>
            <p className="text-red">{failure.problem}</p>
            {failure.reason && <p className="break-words">{failure.reason}</p>}
            <dl className="mt-2 grid gap-x-4 sm:grid-cols-[8rem_minmax(0,1fr)]">
              {failure.known && <><dt className="text-steel-text">Known answer</dt><dd className="break-words">{failure.known}</dd></>}
              {failure.answer && <><dt className="text-steel-text">Answer given</dt><dd className="break-words whitespace-pre-wrap">{failure.answer}</dd></>}
            </dl>
          </li>
        ))}
      </ul>
      {run.failures_elsewhere > 0 && (
        <p className="mt-3">{run.failures_elsewhere} more failed on questions about other companies.</p>
      )}
    </>
  );
}
