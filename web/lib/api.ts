/** Everything the screens ask of the service. */

export type Me = {
  id: string;
  name: string;
  email: string;
  role: "owner" | "staff";
  company: { name: string; data_class: string };
};

export type Citation = {
  number: number;
  document_id: string | null;
  title: string;
  page_from: number;
  page_to: number;
  deleted?: boolean;
  can_open?: boolean;
};

export type FoundFile = {
  document_id: string;
  title: string;
  doc_type: string | null;
  page: number;
  excerpt: string;
};

export type FinalAnswer = {
  conversation_id: string;
  text: string;
  found: boolean;
  citations: Citation[];
  files: FoundFile[];
  notices: string[];
};

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

export const NO_CONNECTION = "The connection was lost. Check your internet and try again.";

/** Opens a screen with a full load, so nothing from an earlier person stays in memory. */
export function openFresh(path: "/ask" | "/login") {
   
  window.location.assign(path);
}

async function send(path: string, init: RequestInit = {}): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      ...init,
      // The service refuses writes without this, which other websites cannot add.
      headers: { "X-Requested-With": "rag", ...init.headers },
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError(NO_CONNECTION, 0);
  }
  if (response.status === 401 && path !== "/auth/login") {
    openFresh("/login");
    throw new ApiError("Please sign in.", 401);
  }
  if (!response.ok) {
    const body: unknown = await response.json().catch(() => null);
    const detail = body && typeof body === "object" && "detail" in body ? body.detail : null;
    throw new ApiError(
      typeof detail === "string" ? detail : "Something went wrong. Please try again.",
      response.status,
    );
  }
  return response;
}

export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await send(path, init);
  return (response.status === 204 ? undefined : await response.json()) as T;
}

export function sendJson<T>(method: string, path: string, body?: unknown): Promise<T> {
  return apiFetch<T>(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

/** Asks a question, reporting progress as it is written. Resolves with the checked answer. */
export async function askQuestion(
  question: string,
  conversationId: string | null,
  onProgress: (step: "searching" | "writing", text: string) => void,
  signal: AbortSignal,
): Promise<FinalAnswer> {
  const response = await send("/ask", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question, conversation_id: conversationId }),
    signal,
  });
  const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader();
  let waiting = "";
  let text = "";
  for (;;) {
    const { done, value } = await reader.read().catch(() => {
      throw new ApiError(NO_CONNECTION, 0);
    });
    if (done) throw new ApiError(NO_CONNECTION, 0);
    waiting += value;
    const blocks = waiting.split("\n\n");
    waiting = blocks.pop()!;
    for (const block of blocks) {
      const [first, second] = block.split("\n");
      const name = first.slice("event: ".length);
      const data = JSON.parse(second.slice("data: ".length));
      if (name === "final") return data as FinalAnswer;
      if (name === "error") throw new ApiError(data.message, 500);
      if (name === "delta") text += data.text;
      onProgress(name === "status" ? data.step : "writing", text);
    }
  }
}

export const messageOf = (error: unknown) =>
  error instanceof ApiError ? error.message : "Something went wrong. Please try again.";

export const pagesOf = (from: number, to: number) =>
  from === to ? `page ${from}` : `pages ${from} to ${to}`;
