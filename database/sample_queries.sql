-- Six canonical current-period facts for every report year.
SELECT
    f.report_year,
    ff.concept_id,
    ff.normalized_value,
    ff.normalized_unit,
    ff.period_end,
    ff.source_anchor
FROM annual_report.financial_facts AS ff
JOIN annual_report.filings AS f USING (filing_id)
WHERE f.entity_id = 'CN-A-300750'
  AND ff.statement_scope = 'consolidated'
  AND NOT ff.is_comparative
  AND ff.period_end = make_date(f.report_year, 12, 31)
  AND ff.concept_id IN (
      'total_assets',
      'total_liabilities',
      'total_equity',
      'operating_revenue',
      'net_profit_parent',
      'net_cash_operating'
  )
ORDER BY f.report_year, ff.concept_id;

-- Retrieve the exact table and cell evidence for one fact.
SELECT
    ff.fact_id,
    ff.raw_label,
    ff.raw_value,
    ff.raw_unit,
    ff.normalized_value,
    tc.row_index,
    tc.column_index,
    rt.raw_json_path,
    rt.raw_csv_path,
    ff.source_anchor
FROM annual_report.financial_facts AS ff
JOIN annual_report.table_cells AS tc
  ON tc.cell_id = ff.cell_id
JOIN annual_report.report_tables AS rt
  ON rt.table_id = ff.table_id
WHERE ff.fact_id = :'fact_id';

-- Show later filings that changed a previously reported comparative value.
SELECT
    current_fact.fact_id,
    current_filing.report_year AS observed_in_report_year,
    current_fact.concept_id,
    previous_fact.normalized_value AS previous_value,
    current_fact.normalized_value AS current_value,
    current_fact.difference_from_superseded,
    current_fact.source_anchor
FROM annual_report.financial_facts AS current_fact
JOIN annual_report.financial_facts AS previous_fact
  ON previous_fact.fact_id = current_fact.supersedes_fact_id
JOIN annual_report.filings AS current_filing
  ON current_filing.filing_id = current_fact.filing_id
WHERE current_fact.version_status = 'comparative_changed'
ORDER BY current_filing.report_year, current_fact.concept_id;
