export type Firm = { id: string; name: string; role: string };
export type Me = { user: { id: string; email: string; display_name: string }; firms: Firm[] };
export type Client = { id: string; name: string };

export type DocStatus = "QUEUED" | "PROCESSING" | "READY" | "FAILED";
export type DocumentSummary = {
  document_id: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  page_count: number | null;
  status: DocStatus;
  phase: "EXTRACTING" | "STRUCTURING" | "INDEXING" | null;
  searchable: boolean;
  completed_stages: string[];
  failed_stage: string | null;
  error_code: string | null;
  error_message: string | null;
  retryable: boolean;
  attempts: number;
  max_attempts: number;
  next_attempt_at: string | null;
  created_at: string;
};

export type UploadResult = {
  filename: string;
  outcome: "created" | "duplicate" | "rejected";
  document_id: string | null;
  reason: string | null;
  detail: string | null;
  duplicate_of_filename: string | null;
};

export type Evidence = {
  page_no: number;
  bbox: number[] | null;
  text: string;
  status: string;
  line_ids: string[];
};

export type Field = {
  raw: string | null;
  label: string | null;
  value: string | null;
  status: string; // clear | uncertain | illegible | needs_review | missing
  method: string | null;
  checks: { problems?: string[]; shape_ok?: boolean; checksum_ok?: boolean | null } | null;
  evidence: Evidence | null;
  alternatives: unknown[];
};

export type LineItem = {
  index: number;
  description: string | null;
  quantity: string | null;
  uom: string | null;
  unit_price: string | null;
  amount: string | null;
  sku: string | null;
  hsn: string | null;
  tax_rate: string | null;
  status: string;
  notes: string[];
  page_no: number;
  evidence: Evidence | null;
};

export type Check = {
  type: string;
  detail: string;
  status: string; // ok | mismatch | skipped
  displayed: string | null;
  calculated: string | null;
  difference: string | null;
};

export type StructWarning = {
  code: string;
  message: string;
  severity: string;
  page_no: number | null;
  evidence: Evidence[] | null;
};

export type Structured = {
  document_id: string;
  document_type: { type: string; confidence: string; signals: string[] };
  fields: Record<string, Field>;
  parties: Record<string, { name: Field | null; gstin: Field | null } | null>;
  line_items: LineItem[];
  totals: Record<string, Field | Field[] | null>;
  reconciliation: Check[];
  warnings: StructWarning[];
  register: Record<string, unknown> | null;
  needs_review: boolean;
};

export type PageSummary = {
  page_no: number;
  method: string | null;
  rotation_applied: number;
  ocr_confidence: number | null;
  flagged_regions: number;
  warnings: { code: string; message: string }[] | null;
  extracted: boolean;
};

export type LayoutLine = { id: string; bbox: number[]; text: string };
export type LayoutFlag = { id: string; bbox: number[]; status: string; reason: string; line_id: string | null; raw_text: string; confidence: number | null };
export type PageFull = PageSummary & {
  transcription: string;
  layout: { lines?: LayoutLine[]; flags?: LayoutFlag[]; tables?: unknown[] };
};

export type DocumentDetail = DocumentSummary & {
  pages: PageSummary[];
  events: { event: string; attempt: number; stage: string | null; detail: unknown; at: string }[];
};

export type Citation = {
  n: number;
  chunk_id: number;
  document_id: string;
  filename: string;
  page_no: number;
  section: string | null;
  context: string;
  kind: string;
  quote: string;
  line_ids: string[];
  bbox: number[] | null;
  links: { page: string; page_image: string; file: string };
};

export type TraceHit = {
  chunk_id: number;
  document_id: string;
  filename: string;
  kind: string;
  page_no: number;
  section: string | null;
  score: number;
  ranks: Record<string, { rank: number; score: number }>;
  preview: string;
};

export type QueryResult = {
  query_id: string;
  status: "answered" | "not_found" | "conflict";
  answer: string;
  explanation: string | null;
  claims: { text: string; role: string; citations: number[] }[];
  citations: Citation[];
  question: string;
  document_id: string | null;
  index_version: number;
  provider: { provider: string; model: string | null; external_model_available: boolean; fallback_used?: string };
  timings_ms: { retrieval: number; answer: number; total: number; original?: { total: number } };
  retrieval: {
    method: string;
    query_terms: string[];
    identifiers: string[];
    candidates: Record<string, number>;
    timings_ms: Record<string, number>;
    ranked: TraceHit[];
    selection?: string;
    rejected_claims: { claim: string; reason: string }[];
  };
  cache: {
    status: "HIT" | "MISS" | "BYPASS";
    index_version: number;
    key_prefix: string;
    cached_at: string | null;
    expires_at: string | null;
    stored?: boolean;
    reason?: string;
  };
};

/** What the evidence viewer needs: a page of a document and the region to highlight. */
export type EvidenceTarget = {
  documentId: string;
  filename: string;
  pageNo: number;
  bbox: number[] | null;
  lineIds: string[];
  title: string;
  quote?: string;
  section?: string | null;
};
