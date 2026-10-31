-- The model's answer before worker/ai/analysis_grounding.py cleaned it.
--
-- The grounded columns (project_type, technologies, required_qualifications, ...) are
-- what the match engine and the web read. Without the original next to them,
-- worker/jobs/analysis_reground.py could only re-ground already-grounded values: a rule
-- that over-reached (it happened on 2026-10-31: "사이버연수원 클라우드 서비스 전환" became
-- OTHER) couldn't be undone by fixing the rule. NULL for rows analyzed before this column
-- existed and not backfilled; reground then falls back to the stored columns.
alter table project_analyses add column if not exists model_output jsonb;

comment on column project_analyses.model_output is
  'Raw ProjectExtraction from the LLM, before grounding (worker/ai/analysis_grounding.py).';
