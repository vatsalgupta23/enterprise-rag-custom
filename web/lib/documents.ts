export type Field = { value: string | null; confidence: "high" | "low" };

export type CompanyDocument = {
  id: string;
  folder_id: string;
  title: string;
  status: "queued" | "processing" | "ready" | "failed";
  status_reason: string | null;
  waiting_until: string | null;
  doc_type: string | null;
  fields: Record<string, Field>;
  created_at: string;
  uploaded_by: string | null;
  page_count: number;
  can_delete: boolean;
};

export type Folder = { id: string; name: string; user_ids?: string[] };

const TYPE_NAMES: Record<string, string> = {
  test_certificate: "Test certificate",
  safety_data_sheet: "Safety data sheet",
  technical_data_sheet: "Technical data sheet",
  purchase_order: "Purchase order",
  invoice: "Invoice",
  licence: "Licence",
  contract: "Contract",
  procedure: "Procedure",
};

export const typeName = (type: string | null) => TYPE_NAMES[type ?? ""] ?? "Other document";

export const FIELD_NAMES = {
  party: "Other company",
  product: "Product",
  batch_number: "Batch number",
  document_number: "Document number",
  issue_date: "Date",
  expiry_date: "Valid until",
} as const;

export const isBusy = (document: CompanyDocument) =>
  document.status === "queued" || document.status === "processing";

export const showDate = (iso: string) =>
  new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });

export const showTime = (iso: string) =>
  new Date(iso).toLocaleString("en-IN", {
    day: "numeric", month: "short", hour: "numeric", minute: "2-digit",
  });

export function statusText(document: CompanyDocument): string {
  switch (document.status) {
    case "ready":
      return "Ready";
    case "processing":
      return document.page_count ? `Reading, ${document.page_count} pages done` : "Reading";
    case "failed":
      return document.status_reason ?? "This file couldn't be processed.";
    case "queued":
      return document.waiting_until
        ? `${document.status_reason ?? "Waiting."} Resumes around ${showTime(document.waiting_until)}.`
        : "Waiting to be read";
  }
}
