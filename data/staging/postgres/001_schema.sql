CREATE SCHEMA IF NOT EXISTS annual_report;

CREATE TABLE IF NOT EXISTS annual_report.entities (
    entity_id text PRIMARY KEY,
    stock_code text NOT NULL,
    stock_exchange text NOT NULL,
    name text NOT NULL,
    short_name text
);

CREATE TABLE IF NOT EXISTS annual_report.filings (
    filing_id text PRIMARY KEY,
    entity_id text NOT NULL REFERENCES annual_report.entities(entity_id),
    report_year integer NOT NULL,
    announcement_date date NOT NULL,
    announcement_id text NOT NULL UNIQUE,
    filing_type text NOT NULL DEFAULT 'annual_report',
    source_url text NOT NULL,
    UNIQUE (entity_id, report_year, filing_type)
);

CREATE TABLE IF NOT EXISTS annual_report.source_documents (
    document_id text PRIMARY KEY,
    filing_id text NOT NULL REFERENCES annual_report.filings(filing_id),
    filename text NOT NULL,
    sha256 char(64) NOT NULL,
    byte_size bigint NOT NULL,
    page_count integer NOT NULL,
    media_type text NOT NULL DEFAULT 'application/pdf',
    local_path text NOT NULL,
    UNIQUE (filing_id, sha256)
);

CREATE TABLE IF NOT EXISTS annual_report.extraction_runs (
    run_id text PRIMARY KEY,
    filing_id text NOT NULL REFERENCES annual_report.filings(filing_id),
    extractor_name text NOT NULL,
    extractor_version text NOT NULL,
    started_at timestamptz NOT NULL,
    completed_at timestamptz,
    configuration jsonb NOT NULL DEFAULT '{}'::jsonb,
    status text NOT NULL
);

CREATE TABLE IF NOT EXISTS annual_report.pages (
    page_id text PRIMARY KEY,
    document_id text NOT NULL REFERENCES annual_report.source_documents(document_id),
    page_number integer NOT NULL,
    width double precision NOT NULL,
    height double precision NOT NULL,
    text_content text NOT NULL,
    char_count integer NOT NULL,
    source_anchor text NOT NULL UNIQUE,
    UNIQUE (document_id, page_number)
);

CREATE TABLE IF NOT EXISTS annual_report.content_blocks (
    block_id text PRIMARY KEY,
    page_id text NOT NULL REFERENCES annual_report.pages(page_id),
    block_index integer NOT NULL,
    block_type text NOT NULL,
    content text NOT NULL,
    heading_level smallint,
    bbox_x0 double precision NOT NULL,
    bbox_y0 double precision NOT NULL,
    bbox_x1 double precision NOT NULL,
    bbox_y1 double precision NOT NULL,
    source_anchor text NOT NULL UNIQUE,
    search_vector tsvector GENERATED ALWAYS AS
        (to_tsvector('simple', coalesce(content, ''))) STORED,
    UNIQUE (page_id, block_index)
);

CREATE INDEX IF NOT EXISTS content_blocks_search_idx
    ON annual_report.content_blocks USING gin(search_vector);

CREATE TABLE IF NOT EXISTS annual_report.report_tables (
    table_id text PRIMARY KEY,
    page_id text NOT NULL REFERENCES annual_report.pages(page_id),
    table_index integer NOT NULL,
    title_context text,
    statement_type text,
    statement_scope text,
    raw_unit text,
    unit_multiplier numeric(38, 10),
    row_count integer NOT NULL,
    column_count integer NOT NULL,
    bbox_x0 double precision NOT NULL,
    bbox_y0 double precision NOT NULL,
    bbox_x1 double precision NOT NULL,
    bbox_y1 double precision NOT NULL,
    raw_json_path text NOT NULL,
    raw_csv_path text NOT NULL,
    source_anchor text NOT NULL UNIQUE,
    extraction_confidence numeric(5, 4),
    UNIQUE (page_id, table_index)
);

CREATE TABLE IF NOT EXISTS annual_report.table_cells (
    cell_id text PRIMARY KEY,
    table_id text NOT NULL REFERENCES annual_report.report_tables(table_id),
    row_index integer NOT NULL,
    column_index integer NOT NULL,
    raw_text text,
    normalized_text text,
    is_header boolean NOT NULL DEFAULT false,
    bbox_x0 double precision,
    bbox_y0 double precision,
    bbox_x1 double precision,
    bbox_y1 double precision,
    source_anchor text NOT NULL UNIQUE,
    UNIQUE (table_id, row_index, column_index)
);

CREATE INDEX IF NOT EXISTS table_cells_text_idx
    ON annual_report.table_cells USING gin
    (to_tsvector('simple', coalesce(normalized_text, '')));

CREATE TABLE IF NOT EXISTS annual_report.financial_facts (
    fact_id text PRIMARY KEY,
    filing_id text NOT NULL REFERENCES annual_report.filings(filing_id),
    table_id text NOT NULL REFERENCES annual_report.report_tables(table_id),
    cell_id text NOT NULL REFERENCES annual_report.table_cells(cell_id),
    concept_id text,
    raw_label text NOT NULL,
    raw_value text NOT NULL,
    numeric_value numeric(38, 10),
    normalized_value numeric(38, 10),
    raw_unit text,
    normalized_unit text,
    currency char(3),
    period_start date,
    period_end date,
    period_type text,
    statement_type text NOT NULL,
    statement_scope text NOT NULL,
    period_label text,
    is_comparative boolean NOT NULL DEFAULT false,
    is_restated boolean NOT NULL DEFAULT false,
    supersedes_fact_id text REFERENCES annual_report.financial_facts(fact_id),
    version_status text NOT NULL DEFAULT 'as_reported',
    difference_from_superseded numeric(38, 10),
    source_anchor text NOT NULL UNIQUE,
    extraction_confidence numeric(5, 4),
    verification_status text NOT NULL DEFAULT 'machine_extracted'
);

CREATE INDEX IF NOT EXISTS financial_facts_lookup_idx
    ON annual_report.financial_facts
    (filing_id, concept_id, period_end, statement_scope);

CREATE INDEX IF NOT EXISTS financial_facts_label_idx
    ON annual_report.financial_facts USING gin
    (to_tsvector('simple', raw_label));

CREATE TABLE IF NOT EXISTS annual_report.quality_checks (
    check_id text PRIMARY KEY,
    filing_id text REFERENCES annual_report.filings(filing_id),
    check_type text NOT NULL,
    status text NOT NULL,
    message text NOT NULL,
    inputs jsonb NOT NULL DEFAULT '{}'::jsonb,
    result jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL
);

COMMENT ON SCHEMA annual_report IS
'Evidence-linked A-share annual-report facts. Original PDFs remain authoritative.';
