"""llm_call(): text -> text, amb el raonament separat si el model el retorna."""
from __future__ import annotations

from ..config import (LLM_MAX_TOKENS, LLM_MODEL, LLM_TEMPERATURE, LLM_THINKING,
                      LLM_TOP_P, llm_client)

SYSTEM_DEFAULT = (
    "Ets un guia cultural català que parla amb infants. Respon sempre en català, "
    "amb frases curtes, clares i amables. No inventis dades històriques."
)


def llm_call(
    text: str | None = None,
    *,
    system: str | None = None,
    messages: list[dict] | None = None,
    model: str | None = None,
    temperature: float | None = None,
    top_p: float | None = None,
    max_tokens: int | None = None,
    thinking: bool | None = None,
) -> dict:
    """Crida de chat. Dona `text` o bé `messages` a l'estil OpenAI."""
    if not messages:
        if not (text or "").strip():
            raise ValueError("Cal `text` o `messages`.")
        messages = [{"role": "user", "content": text}]
    if system or (messages and messages[0].get("role") != "system"):
        messages = [{"role": "system", "content": system or SYSTEM_DEFAULT}, *messages]

    pensa = LLM_THINKING if thinking is None else thinking
    r = llm_client().chat.completions.create(
        model=model or LLM_MODEL,
        extra_body={"chat_template_kwargs": {"enable_thinking": pensa}},
        messages=messages,
        temperature=LLM_TEMPERATURE if temperature is None else temperature,
        top_p=LLM_TOP_P if top_p is None else top_p,
        max_tokens=max_tokens or LLM_MAX_TOKENS,
    )
    choice = r.choices[0]
    msg = choice.message
    return {
        "text": (msg.content or "").strip(),
        "reasoning": (getattr(msg, "reasoning_content", None) or "").strip() or None,
        "model": r.model or (model or LLM_MODEL),
        "finish_reason": choice.finish_reason,
        "usage": r.usage.model_dump() if getattr(r, "usage", None) else None,
    }
