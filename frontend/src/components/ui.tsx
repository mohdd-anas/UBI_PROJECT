import type { DocumentSummary, Field } from "../types";

export function StatusBadge({ doc }: { doc: DocumentSummary }) {
  if (doc.status === "READY") return <span className="badge b-ok" data-status="READY">READY</span>;
  if (doc.status === "FAILED")
    return <span className="badge b-bad" data-status="FAILED">FAILED{doc.failed_stage ? ` · ${doc.failed_stage}` : ""}</span>;
  if (doc.status === "PROCESSING")
    return <span className="badge b-info" data-status={doc.phase ?? "PROCESSING"}>{doc.phase ?? "PROCESSING"}…</span>;
  const retrying = doc.attempts > 0;
  return (
    <span className="badge b-muted" data-status="QUEUED">
      QUEUED{retrying ? ` · retry ${doc.attempts + 1}/${doc.max_attempts}` : ""}
    </span>
  );
}

const REVIEW: Record<string, [string, string]> = {
  clear: ["b-ok", "clear"],
  uncertain: ["b-warn", "uncertain"],
  needs_review: ["b-warn", "needs review"],
  illegible: ["b-bad", "illegible"],
  missing: ["b-muted", "missing"],
};

export function ReviewBadge({ status }: { status: string | null | undefined }) {
  if (!status || status === "clear") return null;
  const [cls, label] = REVIEW[status] ?? ["b-muted", status];
  return <span className={`badge ${cls}`}>{label}</span>;
}

/** NULL is shown as "not found" — never as 0. */
export function Value({ v, mono }: { v: string | null | undefined; mono?: boolean }) {
  if (v === null || v === undefined || v === "") return <span className="null">not found</span>;
  return <span className={mono ? "mono" : undefined}>{v}</span>;
}

export function FieldValue({ f }: { f: Field | null | undefined }) {
  return (
    <>
      <Value v={f?.value} /> <ReviewBadge status={f?.status} />
    </>
  );
}

export function ErrorBox({ error }: { error: unknown }) {
  if (!error) return null;
  return <div className="alert bad" role="alert">{error instanceof Error ? error.message : String(error)}</div>;
}

export function Spinner({ label = "Loading…" }: { label?: string }) {
  return <div className="muted small">{label}</div>;
}

export const fmtBytes = (n: number) => (n > 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.ceil(n / 1024)} KB`);
