"""Provider-specific structured-output compatibility helpers."""

from typing import Any

from langchain_core.language_models import BaseChatModel


def with_structured_output(llm: BaseChatModel, schema: Any):
    """Return a structured-output runnable using the best provider mode.

    Groq's GPT-OSS models support strict JSON Schema, but their default
    function-calling path can return an empty/non-tool response. Other
    providers keep their normal LangChain structured-output behavior.
    """
    model_name = str(getattr(llm, "model_name", "") or getattr(llm, "model", ""))
    if type(llm).__name__ == "ChatGroq" and model_name.startswith("openai/gpt-oss-"):
        return llm.with_structured_output(schema, method="json_schema", strict=True)
    return llm.with_structured_output(schema)
