"""LABELLED injected model doubles — fault and safety tests only. Results are reported as 'injected_double',
never as live or replay. Each double returns hand-written text, which is exactly why it is not a recording."""
from __future__ import annotations

from app.model import ModelReply, ModelUnavailable


class TimeoutDouble:
    model_id, mode = "double:timeout", "injected_double"

    def complete(self, system: str, user: str) -> ModelReply:
        raise ModelUnavailable("injected timeout")


class StaticDouble:
    """Returns fixed text: always-P3-and-close, fabricated citation, wrong quote, malformed JSON."""
    mode = "injected_double"

    def __init__(self, name: str, text: str):
        self.model_id, self.text = f"double:{name}", text

    def complete(self, system: str, user: str) -> ModelReply:
        return ModelReply(self.text, self.model_id, self.mode, 0)


def by_name(name: str):
    raise NotImplementedError("TODO: timeout | fabricated_citation | always_p3_close | wrong_quote | malformed_json")
