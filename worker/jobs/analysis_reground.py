"""Apply worker/ai/analysis_grounding.py to project_analyses rows already stored.

Grounding runs at analysis time, so rows analyzed before it existed keep their invented
qualifications/technologies/experience and keyword-blind project_type - and
analyze_job only re-picks the newest LIKELY_IT notices, so old rows would never catch
up. This re-derives those columns from what is stored, with no Ollama call (summary is
left as it is). Run after every change to analysis_grounding.py:

    python -m worker.jobs.analysis_reground --dry-run
    python -m worker.jobs.analysis_reground

(from the repo root), with the worker stopped: rows are read first and written later, so
an analyze run in between would have its fresh result overwritten with columns derived
from the old one. The next match run picks the changed rows up through their updated_at
(worker/repositories/match_cache.py).

It grounds the model's original answer (project_analyses.model_output), so after a rule
fix a re-run also restores what an over-reaching rule had dropped or overridden. Rows
without model_output (analyzed before the column existed and not backfilled) fall back
to their stored columns, which is lossy - back up project_analyses before running it
(pg_dump -t public.project_analyses).
"""

from __future__ import annotations

import argparse
import logging
from collections import Counter
from typing import Any

from worker.ai.analysis_grounding import ground_extraction
from worker.ai.schemas import ProjectExtraction
from worker.jobs.analyze_job import _build_prompt_text
from worker.repositories import project_analyses

logger = logging.getLogger(__name__)


def row_changes(row: dict[str, Any]) -> dict[str, Any]:
    opportunity = row.get("opportunity") or {}
    if not opportunity.get("title"):
        raise ValueError("analysis has no opportunity title")
    stored = ProjectExtraction(
        project_type=row["project_type"],
        technologies=row.get("technologies") or [],
        required_roles=row.get("required_roles") or [],
        requirements=row.get("requirements") or [],
        risks=row.get("risks") or [],
        min_experience_years=row.get("min_experience_years"),
        required_qualifications=row.get("required_qualifications") or [],
    )
    # The model's own answer when it was kept (model_output); otherwise the best there is.
    source = (
        ProjectExtraction.model_validate(row["model_output"]) if row.get("model_output") else stored
    )
    grounded = ground_extraction(
        source, title=opportunity["title"], source_text=_build_prompt_text(opportunity)
    )
    changes: dict[str, Any] = {}
    for column in project_analyses.GROUNDED_COLUMNS:
        before, after = getattr(stored, column), getattr(grounded, column)
        if before != after:
            changes[column] = [t.model_dump() for t in after] if column == "technologies" else after
    return changes


def run(dry_run: bool = False) -> Counter[str]:
    counts: Counter[str] = Counter(scanned=0, rows=0, unchanged=0, failed=0, written=0)
    for row in project_analyses.fetch_success_analyses_for_reground():
        counts["scanned"] += 1
        try:
            changes = row_changes(row)
        except Exception:
            logger.exception(
                "analysis_reground: could not ground a row, skipped", extra={"id": row.get("id")}
            )
            counts["failed"] += 1
            continue
        if not changes:
            counts["unchanged"] += 1
            continue
        counts["rows"] += 1
        counts.update(changes.keys())
        if dry_run:
            continue
        try:
            project_analyses.update_analysis_fields(row["id"], changes)
            counts["written"] += 1
        except Exception:
            logger.exception("analysis_reground: update failed, stopping", extra={"id": row["id"]})
            counts["failed"] += 1
            break
    logger.info("analysis_reground finished", extra={"dry_run": dry_run, **dict(counts)})
    return counts


def main() -> None:
    from worker.logging_config import configure_logging
    from worker.secrets_loader import load_github_secrets

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    load_github_secrets()
    configure_logging()
    print(dict(run(dry_run=args.dry_run)))


if __name__ == "__main__":
    main()
