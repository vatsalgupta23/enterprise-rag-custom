"use client";

import Link from "next/link";
import { type ChangeEvent, useCallback, useEffect, useState } from "react";
import { useMe } from "@/components/Shell";
import { apiFetch, messageOf, sendJson } from "@/lib/api";
import {
  type CompanyDocument, type Folder, isBusy, showDate, statusText, typeName,
} from "@/lib/documents";
import { FolderAccess, NewFolder } from "./FolderTools";

const REFRESH_MS = 3000;
const MAX_BYTES = 25_000_000;
const PART = 50;

export function Documents() {
  const me = useMe();
  const [folders, setFolders] = useState<Folder[] | null>(null);
  const [documents, setDocuments] = useState<CompanyDocument[] | null>(null);
  const [folderId, setFolderId] = useState<string | null>(null);
  const [tool, setTool] = useState<"new" | "access" | null>(null);
  const [uploading, setUploading] = useState("");
  const [refused, setRefused] = useState<string[]>([]);
  const [problem, setProblem] = useState("");
  const [most, setMost] = useState(PART);

  const load = useCallback(
    () =>
      Promise.all([apiFetch<Folder[]>("/folders"), apiFetch<CompanyDocument[]>("/documents")]).then(
        ([allFolders, allDocuments]) => {
          setFolders(allFolders);
          setDocuments(allDocuments);
          setProblem("");
        },
        (error) => setProblem(messageOf(error)),
      ),
    [],
  );
  useEffect(() => {
    load();
  }, [load]);

  const busy = documents?.some(isBusy) ?? false;
  useEffect(() => {
    if (!busy) return;
    const timer = setInterval(load, REFRESH_MS);
    return () => clearInterval(timer);
  }, [busy, load]);

  if (!folders || !documents) {
    return problem ? <p role="alert" className="text-red">{problem}</p> : <p>Loading documents</p>;
  }

  const folder = folders.find((f) => f.id === folderId);
  const target = folder ?? (folders.length === 1 ? folders[0] : undefined);
  const shown = folder ? documents.filter((d) => d.folder_id === folder.id) : documents;

  async function upload(event: ChangeEvent<HTMLInputElement>) {
    const files = [...(event.target.files ?? [])];
    event.target.value = "";
    if (!target) return;
    const problems: string[] = [];
    setRefused([]);
    for (const [index, file] of files.entries()) {
      if (file.size > MAX_BYTES) {
        problems.push(`${file.name}: This file is larger than 25 MB.`);
        continue;
      }
      setUploading(files.length > 1 ? `Adding ${index + 1} of ${files.length}` : "Adding");
      const form = new FormData();
      form.set("folder_id", target.id);
      form.set("file", file);
      try {
        await apiFetch("/documents", { method: "POST", body: form });
      } catch (error) {
        problems.push(`${file.name}: ${messageOf(error)}`);
      }
    }
    setUploading("");
    setRefused(problems);
    await load();
  }

  async function retry(id: string) {
    try {
      await sendJson("POST", `/documents/${id}/retry`);
      await load();
    } catch (error) {
      setProblem(messageOf(error));
    }
  }

  const pick = (id: string | null) => {
    setFolderId(id);
    setTool(null);
    setMost(PART);
  };

  return (
    <>
      <h1 className="text-3xl md:text-4xl">Documents</h1>
      {problem && <p role="alert" className="mt-3 text-red">{problem}</p>}

      <div className="mt-5 flex flex-wrap gap-2" role="group" aria-label="Folders">
        {[{ id: null, name: "All folders" }, ...folders].map((f) => (
          <button
            key={f.id}
            aria-pressed={folderId === f.id}
            onClick={() => pick(f.id)}
            className="button-quiet aria-pressed:border-ink aria-pressed:bg-ink aria-pressed:text-white"
          >
            {f.name}
          </button>
        ))}
        {me.role === "owner" && (
          <button className="button-text ml-2 min-h-11" onClick={() => setTool(tool === "new" ? null : "new")}>
            New folder
          </button>
        )}
      </div>
      {tool === "new" && (
        <NewFolder
          onDone={async (id) => {
            await load();
            pick(id);
          }}
        />
      )}
      {me.role === "owner" && folder && (
        <button className="button-text mt-3 min-h-11" aria-expanded={tool === "access"} onClick={() => setTool(tool === "access" ? null : "access")}>
          Who can see this folder
        </button>
      )}
      {tool === "access" && folder && <FolderAccess key={folder.id} folder={folder} onSaved={load} />}

      <div className="mt-5 rounded-md bg-white p-4">
        {target ? (
          <>
            <label htmlFor="files" className="font-medium">Add files</label>
            <input
              id="files"
              type="file"
              multiple
              disabled={!!uploading}
              onChange={upload}
              aria-describedby="files-help"
              accept=".pdf,.docx,.xlsx,.txt,.jpg,.jpeg,.png"
              className="mt-2 block w-full file:mr-4 file:min-h-11 file:cursor-pointer file:rounded-md file:border-0 file:bg-ink file:px-5 file:font-semibold file:text-white"
            />
            <p id="files-help" className="mt-2 text-steel-text">
              They go into {target.name}. PDF, Word, Excel, text, JPG or PNG, up to 25 MB and 100 pages each.
            </p>
          </>
        ) : (
          <p>
            {folders.length === 0
              ? me.role === "owner"
                ? "Make a folder first, then add files to it."
                : "You don't have access to any folder yet. Ask the owner to give you access."
              : "To add files, choose a folder above."}
          </p>
        )}
        <p role="status" className="font-medium">{uploading}</p>
        {refused.map((text) => (
          <p key={text} role="alert" className="mt-2 break-words text-red">{text}</p>
        ))}
      </div>

      {shown.length === 0 ? (
        <p className="mt-6">No documents here yet.</p>
      ) : (
        <ul className="mt-5 divide-y divide-steel-line rounded-md bg-white px-4">
          {shown.slice(0, most).map((d) => (
            <li key={d.id} className="grid gap-x-6 py-3 md:grid-cols-[minmax(0,2fr)_minmax(0,1fr)_minmax(0,1.4fr)]">
              <Link href={`/documents/${d.id}`} className="button-text break-words">{d.title}</Link>
              <span className="text-steel-text">
                {d.status === "ready" ? typeName(d.doc_type) : showDate(d.created_at)}
              </span>
              <span className={`min-w-0 break-words ${d.status === "failed" ? "text-red" : ""}`}>
                {statusText(d)}
                {d.status === "failed" && (
                  <button className="button-text ml-3" onClick={() => retry(d.id)}>Retry</button>
                )}
              </span>
            </li>
          ))}
        </ul>
      )}
      {shown.length > most && (
        <div className="mt-4 flex items-center gap-4">
          <button className="button-quiet" onClick={() => setMost(most + PART)}>Show more</button>
          <span role="status" className="text-steel-text">Showing {most} of {shown.length}</span>
        </div>
      )}
    </>
  );
}
