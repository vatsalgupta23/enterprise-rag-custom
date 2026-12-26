"use client";

import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { AnswerText, flagClass } from "@/components/Flag";
import { PageViewer } from "@/components/PageViewer";
import { useMe } from "@/components/Shell";
import {
  apiFetch, askQuestion, type Citation, type FinalAnswer, type FoundFile, messageOf, pagesOf,
} from "@/lib/api";

type Turn = {
  id: number;
  question: string;
  filesOnly: boolean;
  /** What is happening, until there is an answer, some files or a problem. */
  step?: "searching" | "writing";
  partial?: string;
  answer?: Omit<FinalAnswer, "conversation_id">;
  problem?: string;
};

type Source = { documentId: string; page: number; flag?: number };
type Talk = { id: string; title: string };
type SavedTalk = {
  messages: { question: string; answer: string; found: boolean; citations: Citation[]; notices: string[] }[];
};
type Files = { files: FoundFile[]; notices: string[]; nothing_to_search: boolean };

const EXAMPLES = [
  "What was the purity of batch 114?",
  "Solvent A-20 का flash point क्या है?",
  "When does the water consent expire?",
];

export function Ask() {
  const me = useMe();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [question, setQuestion] = useState("");
  const [talkId, setTalkId] = useState<string | null>(null);
  const [talks, setTalks] = useState<Talk[]>([]);
  const [source, setSource] = useState<Source | null>(null);
  const [problem, setProblem] = useState("");
  const nextId = useRef(1);
  const running = useRef<AbortController | null>(null);
  const opening = useRef(0);
  const latest = useRef<HTMLElement>(null);

  const busy = turns.some((turn) => turn.step);
  const closeSource = useCallback(() => setSource(null), []);

  useEffect(() => {
    if (turns.length === 0) {
      apiFetch<Talk[]>("/conversations?limit=8").then(setTalks, (e) => setProblem(messageOf(e)));
    }
  }, [turns.length]);
  useEffect(() => () => running.current?.abort(), []);
  useEffect(() => {
    if (turns.length > 1) latest.current?.scrollIntoView({ block: "start" });
  }, [turns.length]);

  const change = (id: number, changes: Partial<Turn>) =>
    setTurns((all) => all.map((turn) => (turn.id === id ? { ...turn, ...changes } : turn)));

  async function run(text: string, filesOnly: boolean, replacing?: number) {
    opening.current++; // a past conversation still on its way must not replace this
    const id = replacing ?? nextId.current++;
    const fresh: Turn = { id, question: text, filesOnly, step: "searching" };
    setTurns((all) => (replacing ? all.map((t) => (t.id === id ? fresh : t)) : [...all, fresh]));
    setQuestion("");
    setSource(null);
    const control = new AbortController();
    running.current = control;
    try {
      if (filesOnly) {
        const reply = await apiFetch<Files>("/search", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ q: text }),
          signal: control.signal,
        });
        const none = reply.nothing_to_search
          ? "There are no documents for you to search yet."
          : "No files match this.";
        change(id, {
          step: undefined,
          answer: {
            text: reply.files.length ? "" : none, found: false, citations: [],
            files: reply.files, notices: reply.notices,
          },
        });
      } else {
        const answer = await askQuestion(
          text, talkId, (step, partial) => change(id, { step, partial }), control.signal,
        );
        setTalkId(answer.conversation_id);
        change(id, { step: undefined, partial: undefined, answer });
      }
    } catch (error) {
      if (!control.signal.aborted) {
        change(id, { step: undefined, partial: undefined, problem: messageOf(error) });
      }
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const pressed = (event.nativeEvent as SubmitEvent).submitter as HTMLButtonElement | null;
    if (question.trim() && !busy) run(question.trim(), pressed?.value === "files");
  }

  async function openTalk(id: string) {
    const mine = ++opening.current;
    try {
      const { messages } = await apiFetch<SavedTalk>(`/conversations/${id}`);
      if (mine !== opening.current) return;
      setTalkId(id);
      setTurns(
        messages.map((m) => ({
          id: nextId.current++,
          question: m.question,
          filesOnly: false,
          answer: {
            text: m.answer, found: m.found, citations: m.citations, files: [], notices: m.notices,
          },
        })),
      );
    } catch (error) {
      if (mine === opening.current) setProblem(messageOf(error));
    }
  }

  function startAgain() {
    opening.current++;
    running.current?.abort();
    setTurns([]);
    setTalkId(null);
    setSource(null);
  }

  const cite = (c: Citation) =>
    c.document_id && setSource({ documentId: c.document_id, page: c.page_from, flag: c.number });

  return (
    <div className={source ? "lg:grid lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] lg:gap-8" : ""}>
      <div className={source ? "min-w-0" : "mx-auto max-w-4xl"}>
        {turns.length === 0 && <h1 className="mb-5 text-3xl md:text-4xl">What do you need to know?</h1>}
        {problem && <p role="alert" className="mb-4 text-red">{problem}</p>}

        <div className="space-y-6">
          {turns.map((turn, index) => (
            <article
              key={turn.id}
              ref={index === turns.length - 1 ? latest : undefined}
              aria-busy={!!turn.step}
              className="scroll-mt-4 rounded-md bg-white p-5 md:p-6"
            >
              <h2 className="text-xl break-words">{turn.question}</h2>
              <div className="mt-3" aria-live="polite">
                {turn.step && !turn.partial && (
                  <p className="text-steel-text">
                    {turn.step === "searching" ? "Searching your documents" : "Writing the answer"}
                  </p>
                )}
                {turn.partial && <AnswerText text={turn.partial} citations={[]} onOpen={cite} />}
                {turn.problem && (
                  <div role="alert">
                    <p className="text-red">{turn.problem}</p>
                    <button
                      className="button-quiet mt-3"
                      disabled={busy}
                      onClick={() => run(turn.question, turn.filesOnly, turn.id)}
                    >
                      Try again
                    </button>
                  </div>
                )}
                {turn.answer && (
                  <Answer
                    answer={turn.answer}
                    filesOnly={turn.filesOnly}
                    onCite={cite}
                    onFile={(file) => setSource({ documentId: file.document_id, page: file.page })}
                  />
                )}
              </div>
            </article>
          ))}
        </div>

        <form onSubmit={submit} className={turns.length ? "mt-6" : ""}>
          <label htmlFor="question" className={turns.length ? "font-medium" : "sr-only"}>
            {turns.length ? "Ask a follow-up" : "Your question"}
          </label>
          <textarea
            id="question"
            aria-label="Your question"
            rows={2}
            maxLength={1000}
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault();
                event.currentTarget.form?.requestSubmit();
              }
            }}
            placeholder="Ask a question, or type a batch or invoice number"
            className="input mt-1 block py-2 text-lg placeholder:text-steel-text"
          />
          <div className="mt-3 flex flex-wrap items-center gap-3">
            <button className="button" disabled={busy || !question.trim()}>Ask</button>
            <button className="button-quiet" value="files" disabled={busy || !question.trim()}>
              Find files
            </button>
            {turns.length > 0 && (
              <button type="button" className="button-text min-h-11" onClick={startAgain}>
                Start a new question
              </button>
            )}
          </div>
          <p className="mt-3 text-steel-text">Your company&apos;s owner can see questions asked here.</p>
        </form>

        {turns.length === 0 && (
          <div className="mt-10 grid gap-8 md:grid-cols-2">
            {me.company.data_class === "fictional" && (
              <QuestionList title="Try one of these" items={EXAMPLES.map((e) => ({ id: e, title: e }))} onPick={(e) => run(e, false)} />
            )}
            {talks.length > 0 && <QuestionList title="Your past questions" items={talks} onPick={openTalk} />}
          </div>
        )}
      </div>
      {source && (
        <PageViewer key={`${source.documentId} ${source.page} ${source.flag}`} {...source} onClose={closeSource} />
      )}
    </div>
  );
}

function QuestionList({ title, items, onPick }: { title: string; items: Talk[]; onPick: (id: string) => void }) {
  return (
    <section className="min-w-0">
      <h2 className="text-xl">{title}</h2>
      <ul className="mt-2 divide-y divide-steel-line border-y border-steel-line">
        {items.map((item) => (
          <li key={item.id}>
            <button className="min-h-11 w-full py-2 text-left break-words text-ink hover:underline" onClick={() => onPick(item.id)}>
              {item.title}
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Answer({
  answer, filesOnly, onCite, onFile,
}: {
  answer: Omit<FinalAnswer, "conversation_id">;
  filesOnly: boolean;
  onCite: (citation: Citation) => void;
  onFile: (file: FoundFile) => void;
}) {
  return (
    <>
      {answer.text && <AnswerText text={answer.text} citations={answer.citations} onOpen={onCite} />}
      {answer.notices.map((notice) => (
        <p key={notice} className="mt-3 rounded-md bg-ink-wash px-3 py-2">{notice}</p>
      ))}
      {answer.citations.length > 0 && (
        <>
          <h3 className="mt-5 font-semibold">Sources</h3>
          <ul className="mt-1">
            {answer.citations.map((c) => (
              <li key={c.number} className="flex items-center gap-2 py-1">
                <span aria-hidden className={`flag ${flagClass(c.number)} text-sm`}>{c.number}</span>
                {c.deleted || c.can_open === false ? (
                  <span className="min-w-0 break-words text-steel-text">
                    {c.title} ({c.deleted ? "deleted" : "you no longer have access"})
                  </span>
                ) : (
                  <button className="button-text min-h-8 min-w-0 text-left break-words" onClick={() => onCite(c)}>
                    {c.title}, {pagesOf(c.page_from, c.page_to)}
                  </button>
                )}
              </li>
            ))}
          </ul>
        </>
      )}
      {answer.files.length > 0 && (
        <>
          <h3 className={filesOnly ? "sr-only" : "mt-5 font-semibold"}>{filesOnly ? "Files" : "Closest files"}</h3>
          <ul className="mt-1 divide-y divide-steel-line">
            {answer.files.map((file) => (
              <li key={file.document_id} className="py-2">
                <button className="button-text min-h-8 text-left break-words" onClick={() => onFile(file)}>
                  {file.title}, page {file.page}
                </button>
                <p className="line-clamp-2 whitespace-pre-line break-words text-steel-text">{file.excerpt}</p>
              </li>
            ))}
          </ul>
        </>
      )}
    </>
  );
}
