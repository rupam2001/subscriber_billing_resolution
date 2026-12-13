import os

from airflow import DAG

from common import DEFAULTS, START, task

# Manual by default (spends LLM quota). BRIEFING_WEEKLY=true runs it every Monday for the week just ended.
WEEKLY = os.environ.get("BRIEFING_WEEKLY", "false").lower() == "true"

with DAG(
    "dag_06_weekly_briefing",
    schedule="0 6 * * 1" if WEEKLY else None, start_date=START, catchup=False, default_args=DEFAULTS, tags=["briefing"],
    doc_md="""
### Weekly billing-quality briefing (DOCX + PPTX)
KPIs are computed in code from gold; one fast-model subagent per anomaly category writes its section from its own
slice only; the main-model orchestrator merges them. A number check proves every number in the text came from the
inputs. Files land in `output/briefings/<week>/`; the run is recorded in `audit.briefings` as a **draft** until a
person approves it (`python -m briefing.generate_briefing approve <id> <name>`).
""",
) as dag:
    build = task("build_inputs", "briefing.generate_briefing inputs")
    write = task("generate_weekly_briefing", "briefing.generate_briefing write", retries=0)
    check = task("number_check", "briefing.generate_briefing check")
    render = task("render_documents", "briefing.generate_briefing render")
    save = task("save_draft", "briefing.generate_briefing save")
    build >> write >> check >> render >> save
