import { useCallback, useEffect, useState } from "react";
import { api, clientBase, docBase } from "../api";
import type { DocumentDetail, DocumentSummary, EvidenceTarget } from "../types";
import { Ask } from "./Ask";
import { Documents } from "./Documents";
import { EvidenceViewer } from "./EvidenceViewer";
import { Inspector } from "./Inspector";
import { ErrorBox } from "./ui";

const POLL_MS = 1000; // only while something is queued or processing

/**
 * One client workspace. App mounts it with key={clientId}, so switching clients discards
 * every piece of state (documents, selection, answers, evidence) from the previous client.
 */
export function Workspace({ clientId }: { clientId: string }) {
  const [tab, setTab] = useState<"documents" | "ask">("documents");
  const [documents, setDocuments] = useState<DocumentSummary[] | null>(null);
  const [listError, setListError] = useState<unknown>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<DocumentDetail | null>(null);
  const [detailError, setDetailError] = useState<unknown>(null);
  const [evidence, setEvidence] = useState<EvidenceTarget | null>(null);
  const [tick, setTick] = useState(0);

  const refresh = useCallback(() => setTick((t) => t + 1), []);

  useEffect(() => {
    api<{ documents: DocumentSummary[] }>(`${clientBase(clientId)}/documents`)
      .then((r) => { setDocuments(r.documents); setListError(null); })
      .catch(setListError);
  }, [clientId, tick]);

  // Live status: poll while anything is queued or processing.
  const active = documents?.some((d) => d.status === "QUEUED" || d.status === "PROCESSING") ?? false;
  useEffect(() => {
    if (!active) return;
    const t = setTimeout(refresh, POLL_MS);
    return () => clearTimeout(t);
  }, [active, tick, refresh]);

  const selectedSummary = documents?.find((d) => d.document_id === selected);
  const statusKey = selectedSummary ? `${selectedSummary.status}:${selectedSummary.phase}:${selectedSummary.attempts}` : "";
  useEffect(() => {
    if (!selected) { setDetail(null); return; }
    api<DocumentDetail>(docBase(clientId, selected))
      .then((d) => { setDetail(d); setDetailError(null); })
      .catch(setDetailError);
  }, [clientId, selected, statusKey]);

  return (
    <div className="page">
      <div className="tabs">
        <button className={tab === "documents" ? "active" : ""} onClick={() => setTab("documents")}>Documents</button>
        <button className={tab === "ask" ? "active" : ""} onClick={() => setTab("ask")}>Ask</button>
      </div>
      <div className="workspace">
        <Documents clientId={clientId} documents={documents} error={listError} selectedId={selected}
          onSelect={(id) => { setSelected(id); setTab("documents"); }} onChanged={refresh} />
        <div>
          {tab === "documents" && (
            <>
              <ErrorBox error={detailError} />
              <Inspector clientId={clientId} doc={detail} onOpenEvidence={setEvidence} version={statusKey} />
            </>
          )}
          {tab === "ask" && <Ask clientId={clientId} documents={documents ?? []} onOpenEvidence={setEvidence} />}
        </div>
      </div>
      {evidence && <EvidenceViewer clientId={clientId} target={evidence} onClose={() => setEvidence(null)} />}
    </div>
  );
}
