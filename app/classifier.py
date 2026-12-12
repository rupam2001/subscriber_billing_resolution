"""Ticket classification: the fast model with structured output; TF-IDF champion from MLflow if that fails."""
import logging
from functools import lru_cache

import config
from app import llm
from app.guardrails import wrap
from app.schemas import Classification, output_schema

log = logging.getLogger("classifier")
PROMPT = (config.REPO / "app/prompts" / config.PROMPT_VERSION / "classify.md").read_text()


@lru_cache
def tfidf_model():
    import mlflow
    mlflow.set_tracking_uri(config.MLFLOW_URL)
    return mlflow.sklearn.load_model(f"models:/{config.CLASSIFIER_NAME}@champion")


def classify_tfidf(text: str) -> dict:
    m = tfidf_model()
    proba = m.predict_proba([text])[0]
    i = int(proba.argmax())
    return {"category": str(m.classes_[i]), "confidence": round(float(proba[i]), 3), "source": "tfidf"}


def classify(text: str) -> tuple[dict, llm.Usage]:
    try:
        r = llm.chat("fast", PROMPT, [{"role": "user", "content": wrap(text)}],
                     schema=output_schema(Classification), max_tokens=1000, effort="low")
        c = Classification.model_validate(llm.parse_json(r.text))
        return {"category": c.category, "confidence": round(c.confidence, 3), "source": "llm"}, r.usage
    except (llm.LLMError, ValueError) as e:
        log.warning("LLM classification failed (%s); using TF-IDF fallback", e)
        return classify_tfidf(text), llm.Usage()
