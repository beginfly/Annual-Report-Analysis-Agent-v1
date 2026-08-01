export interface Fact {
  fact_id: string;
  report_year: number;
  concept_id: string;
  concept_label: string;
  raw_label: string;
  raw_value: string;
  normalized_value: string;
  raw_unit: string;
  normalized_unit: string;
  period_end: string;
  statement_scope: string;
  is_comparative: boolean;
  is_restated: boolean;
  version_status: string;
  verification_status: string;
  source_anchor: string;
  page_number: number;
  document_id: string;
  table_id: string;
  cell_id: string;
  pdf_url: string;
}

export interface FactsResponse {
  facts: Fact[];
  count: number;
}

export interface Overview {
  entity: {
    entity_id: string;
    stock_code: string;
    stock_exchange: string;
    name: string;
    short_name: string;
  };
  years: number[];
  counts: {
    reports: number;
    pages: number;
    tables: number;
    cells: number;
    facts: number;
  };
  quality: Record<string, number>;
  concepts: Array<{ id: string; label: string; statement: string }>;
  key_metrics: Record<string, Fact[]>;
}

export interface Citation {
  fact_id: string | null;
  label: string;
  value: string | null;
  unit: string | null;
  report_year: number;
  page_number: number;
  source_anchor: string;
  pdf_url: string;
}

export interface AgentAnswer {
  answer: string;
  citations: Citation[];
  tool_trace: Array<{ tool: string; summary: string }>;
  model: string;
}

export interface Evidence extends Fact {
  source_url: string;
  row_index: number;
  column_index: number;
  cell_x0: string;
  cell_y0: string;
  cell_x1: string;
  cell_y1: string;
  title_context: string;
  raw_json_path: string;
  filename: string;
  sha256: string;
}

export interface Health {
  status: "ok" | "degraded";
  database_status: string;
  model: string;
  model_configured: boolean;
}
