"use client";

import { type FormEvent, useEffect, useState } from "react";
import { apiFetch, messageOf, sendJson } from "@/lib/api";
import type { Folder } from "@/lib/documents";

type Person = { id: string; name: string; email: string; role: "owner" | "staff" };

export function NewFolder({ onDone }: { onDone: (id: string) => void }) {
  const [problem, setProblem] = useState("");

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const name = new FormData(event.currentTarget).get("name");
    try {
      onDone((await sendJson<{ id: string }>("POST", "/folders", { name })).id);
    } catch (error) {
      setProblem(messageOf(error));
    }
  }

  return (
    <form onSubmit={create} className="mt-3 max-w-md rounded-md bg-white p-4">
      <label htmlFor="folder-name" className="font-medium">Folder name</label>
      <input id="folder-name" name="name" required maxLength={80} autoFocus className="input mt-1" />
      {problem && <p role="alert" className="mt-1 text-red">{problem}</p>}
      <button className="button mt-3">Create folder</button>
    </form>
  );
}

export function FolderAccess({ folder, onSaved }: { folder: Folder; onSaved: () => void }) {
  const [people, setPeople] = useState<Person[]>([]);
  const [chosen, setChosen] = useState(new Set(folder.user_ids));
  const [message, setMessage] = useState("");
  const [problem, setProblem] = useState("");

  useEffect(() => {
    apiFetch<Person[]>("/users").then(setPeople, (error) => setProblem(messageOf(error)));
  }, []);

  function choose(id: string, on: boolean) {
    const next = new Set(chosen);
    if (on) next.add(id);
    else next.delete(id);
    setChosen(next);
    setMessage("");
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setProblem("");
    try {
      await sendJson("PUT", `/folders/${folder.id}/access`, { user_ids: [...chosen] });
      setMessage("Access saved.");
      onSaved();
    } catch (error) {
      setProblem(messageOf(error));
    }
  }

  return (
    <form onSubmit={save} className="mt-2 max-w-xl rounded-md bg-white p-4">
      <fieldset>
        <legend className="font-medium">People who can see {folder.name}</legend>
        <p className="text-steel-text">The owner always can.</p>
        {people.filter((person) => person.role === "staff").map((person) => (
          <label key={person.id} className="flex min-h-11 items-center gap-3">
            <input
              type="checkbox"
              className="size-5 accent-ink"
              checked={chosen.has(person.id)}
              onChange={(event) => choose(person.id, event.target.checked)}
            />
            <span className="min-w-0 break-words">{person.name} ({person.email})</span>
          </label>
        ))}
      </fieldset>
      {problem && <p role="alert" className="text-red">{problem}</p>}
      <div className="mt-3 flex items-center gap-4">
        <button className="button">Save access</button>
        <span role="status">{message}</span>
      </div>
    </form>
  );
}
