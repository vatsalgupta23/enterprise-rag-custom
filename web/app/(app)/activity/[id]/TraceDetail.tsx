"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { flagClass } from "@/components/Flag";
import { PageText } from "@/components/PageText";
import { ApiError, apiFetch, messageOf, pagesOf } from "@/lib/api";
import { showTime } from "@/lib/documents";

type Trace = {
  question: string;
  answer: string;
  user_name: string | null;
  created_at: string;
  model: string | null;
  input_tokens: number;
  output_tokens: number;
  steps: { searched_for: string; codes: string[]; seconds: Record<string, number> };
  notices: string[];
  passages: {
    number: number; document_id: string; title: string; page_from: number; page_to: number;
    score: number; text: string; cited: boolean;
  }[];
};

const STEPS = [
  ["plan", "Understand the question"],
  ["embed", "Embed the question"],
  ["keyword", "Keyword search"],
  ["meaning", "Vector search"],
  ["rerank", "Rerank"],
  ["answer", "Write the answer"],
] as const;

export function TraceDetail({ id }: { id: string }) {
  const [trace, setTrace] = useState<Trace | null>(null);
  const [problem, setProblem] = useState("");

  useEffect(() => {
    apiFetch<Trace>(`/traces/${encodeURIComponent(id)}`).then(setTrace, (error) =>
      setProblem(error instanceof ApiError && error.status === 422 ? "Answer record not found." : messageOf(error)),
    );
  }, [id]);

  const back = <Link className="button-text" href="/activity">All activity</Link>;
  if (!trace) return <>{back}<p className="mt-4" role={problem ? "alert" : undefined}>{problem || "Opening"}</p></>;
  const { seconds, codes, searched_for } = trace.steps;
  return (
    <>
      {back}
      <h1 className="mt-3 max-w-4xl text-3xl break-words">{trace.question}</h1>
      <p className="mt-1 text-steel-text">{trace.user_name ?? "A former user"}, {showTime(trace.created_at)}</p>
      <div className="mt-5 grid items-start gap-6 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <section className="rounded-md bg-white p-5">
          <h2 className="text-xl">Answer</h2>
          <p className="mt-2 break-words whitespace-pre-wrap">{trace.answer}</p>
          {trace.notices.map((notice) => <p key={notice} className="mt-2 rounded-md bg-ink-wash px-3 py-2">{notice}</p>)}
        </section>
        <section className="rounded-md bg-white p-5">
          <h2 className="text-xl">Time and tokens</h2>
          <table className="mt-2 w-full">
            <tbody>
              {STEPS.filter(([key]) => key in seconds).map(([key, name]) => (
                <tr key={key} className="border-b border-steel-line">
                  <th scope="row" className="py-1 text-left font-normal">{name}</th>
                  <td className="text-right tabular-nums">{seconds[key].toFixed(3)} s</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="mt-3">{trace.input_tokens} tokens in, {trace.output_tokens} out</p>
          {trace.model && <p className="break-words text-steel-text">{trace.model}</p>}
          {searched_for !== trace.question && <p className="mt-3 break-words">Searched for: {searched_for}</p>}
          {codes.length > 0 && <p className="mt-3 break-words">Exact numbers looked up: {codes.join(", ")}</p>}
        </section>
      </div>
      <h2 className="mt-8 text-2xl">Passages given to the model</h2>
      {trace.passages.length === 0 && <p className="mt-2">None are kept. Passages are removed when their document is deleted.</p>}
      <ol className="mt-3 space-y-4">
        {trace.passages.map((passage) => (
          <li key={passage.number} className={`${passage.cited ? flagClass(passage.number) : ""} flag-edge bg-white p-4`}>
            <div className="flex flex-wrap items-baseline gap-x-5">
              <Link className="button-text break-words" href={`/documents/${passage.document_id}`}>
                {passage.number}. {passage.title}, {pagesOf(passage.page_from, passage.page_to)}
              </Link>
              <span className="tabular-nums text-steel-text">Score {passage.score.toFixed(3)}</span>
              {passage.cited && <span className="font-semibold">Cited</span>}
            </div>
            <details className="mt-2">
              <summary className="min-h-8 cursor-pointer text-steel-text">Show text</summary>
              <PageText text={passage.text} />
            </details>
          </li>
        ))}
      </ol>
    </>
  );
}
