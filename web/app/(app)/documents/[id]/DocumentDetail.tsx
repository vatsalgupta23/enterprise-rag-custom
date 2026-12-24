"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { PageViewer } from "@/components/PageViewer";
import { ApiError, apiFetch, messageOf, sendJson } from "@/lib/api";
import {
  type CompanyDocument, FIELD_NAMES, type Field, isBusy, showDate, statusText, typeName,
} from "@/lib/documents";

export function DocumentDetail({ id }: { id: string }) {
  const router = useRouter();
  const [document, setDocument] = useState<CompanyDocument | null>(null);
  const [problem, setProblem] = useState("");
  const [asking, setAsking] = useState(false);
  // Beside the details on a computer. On a phone it would cover them, so it waits to be opened.
  const [viewing, setViewing] = useState(() => window.matchMedia("(min-width: 1024px)").matches);
  const closeViewer = useCallback(() => setViewing(false), []);

  const load = useCallback(
    () =>
      apiFetch<CompanyDocument>(`/documents/${encodeURIComponent(id)}`).then(setDocument, (error) =>
        // An address that is not a real id gets the same answer as one that is out of reach.
        setProblem(error instanceof ApiError && error.status === 422 ? "Document not found." : messageOf(error)),
      ),
    [id],
  );
  useEffect(() => {
    load();
  }, [load]);
  const busy = !!document && isBusy(document);
  useEffect(() => {
    if (!busy) return;
    const timer = setInterval(load, 3000);
    return () => clearInterval(timer);
  }, [busy, load]);

  async function remove() {
    try {
      await sendJson("DELETE", `/documents/${id}`);
      router.push("/documents");
    } catch (error) {
      setProblem(messageOf(error));
      setAsking(false);
    }
  }

  async function retry() {
    try {
      await sendJson("POST", `/documents/${id}/retry`);
      await load();
    } catch (error) {
      setProblem(messageOf(error));
    }
  }

  const back = <Link href="/documents" className="button-text">All documents</Link>;
  if (!document) {
    return (
      <>
        {back}
        <p className="mt-4 text-lg" role={problem ? "alert" : undefined}>{problem || "Opening"}</p>
      </>
    );
  }
  const hasPages = document.page_count > 0;
  const open = viewing && hasPages;
  return (
    <div className={open ? "lg:grid lg:grid-cols-[minmax(0,1fr)_minmax(0,1.3fr)] lg:gap-8" : "max-w-3xl"}>
      <div className="min-w-0">
        {back}
        <h1 className="mt-3 text-3xl break-words">{document.title}</h1>
        {problem && <p role="alert" className="mt-3 text-red">{problem}</p>}
        {document.status !== "ready" && (
          <div className="mt-4 rounded-md bg-white p-4">
            <p className={document.status === "failed" ? "text-red" : ""}>{statusText(document)}</p>
            {document.status === "failed" && <button className="button-quiet mt-3" onClick={retry}>Retry</button>}
          </div>
        )}
        <dl className="mt-5 divide-y divide-steel-line rounded-md bg-white px-4">
          {document.status === "ready" && (
            <>
              <Detail name="Type" field={{ value: typeName(document.doc_type), confidence: document.fields.doc_type?.confidence ?? "high" }} />
              {Object.entries(FIELD_NAMES).map(([key, name]) => (
                <Detail key={key} name={name} field={document.fields[key]} isDate={key.endsWith("_date")} />
              ))}
            </>
          )}
          <Detail name="Added" field={{ value: `${showDate(document.created_at)}${document.uploaded_by ? ` by ${document.uploaded_by}` : ""}`, confidence: "high" }} />
        </dl>
        <div className="mt-5 flex flex-wrap items-center gap-3">
          {hasPages && !open && <button className="button" onClick={() => setViewing(true)}>View pages</button>}
          <a className="button-quiet" href={`/api/documents/${id}/file`} download>Download file</a>
          {document.can_delete && !asking && (
            <button className="button-text min-h-11 text-red" onClick={() => setAsking(true)}>Delete</button>
          )}
        </div>
        {asking && (
          <div role="group" aria-label="Confirm delete" className="mt-4 rounded-md bg-red-wash p-4">
            <p>
              Delete {document.title}? Its pages also leave search and answer records. This can&apos;t be undone.
            </p>
            <div className="mt-3 flex gap-3">
              <button className="button bg-red hover:bg-red" onClick={remove}>Delete for good</button>
              <button autoFocus className="button-quiet" onClick={() => setAsking(false)}>Keep</button>
            </div>
          </div>
        )}
      </div>
      {open && <PageViewer documentId={id} page={1} takeFocus={false} onClose={closeViewer} />}
    </div>
  );
}

function Detail({ name, field, isDate }: { name: string; field?: Field; isDate?: boolean }) {
  if (!field?.value) return null;
  return (
    <div className="grid grid-cols-[9rem_minmax(0,1fr)] gap-3 py-2">
      <dt className="text-steel-text">{name}</dt>
      <dd className="break-words">
        {isDate ? showDate(field.value) : field.value}
        {field.confidence === "low" && (
          <span className="ml-2 rounded-sm bg-red-wash px-2 text-base text-red">Unconfirmed</span>
        )}
      </dd>
    </div>
  );
}
