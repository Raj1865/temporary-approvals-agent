"""LLM backends: a local model through Ollama, or Claude through the Anthropic API."""
import re
from contextlib import contextmanager

import httpx
import ollama
from langchain.agents.middleware import ModelRetryMiddleware, PIIMiddleware, RedactionRule
from langchain_core.exceptions import (
    ModelAuthenticationError, ModelConnectionError, ModelError, ModelPermissionDeniedError, ModelRateLimitError,
    ModelRefusalError, OutputParserException)
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_ollama import ChatOllama

from . import settings

SIGN_IN_FIRST = "Claude needs an Anthropic account. Run “ant auth login” or set ANTHROPIC_API_KEY, then try again."
CLAUDE_SAYS = {
    ModelAuthenticationError: SIGN_IN_FIRST,
    ModelPermissionDeniedError: "This Anthropic account may not use the chosen Claude model.",
    ModelRateLimitError: "Claude is busy or your usage limit is reached. Wait a minute, then try again.",
    ModelConnectionError: "Claude could not be reached. Check the internet connection.",
    ModelRefusalError: "Claude did not want to answer this.",
}

# Patterns to mask before text is sent to an external API. None uses the built-in detector.
PRIVATE = {"email": None, "credit_card": None, "bank_account": r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,3})?\b"}


class AIProblem(Exception):
    """Raised when the model is unavailable or returns an unusable answer."""


@contextmanager
def plain_errors():
    """Convert provider errors into readable messages."""
    try:
        yield
    except (httpx.TransportError, ConnectionError):
        raise AIProblem("The AI on this computer is not answering. Open the Ollama app, then try again.") from None
    except ollama.ResponseError as problem:
        missing = re.search(r"""model ['"](.+?)['"] not found""", str(problem))
        raise AIProblem(f"An AI model is missing. Run this once: ollama pull {missing[1]}" if missing else
                        f"The AI on this computer reported a problem: {str(problem)[:200]}") from None
    except ModelError as problem:
        raise AIProblem(next((text for kind, text in CLAUDE_SAYS.items() if isinstance(problem, kind)),
                             f"Claude reported a problem: {str(problem)[:200]}")) from None
    except OutputParserException:
        raise AIProblem("The AI gave an answer that could not be read. Please try again.") from None
    except Exception as problem:
        # Not signed in, or the session has expired.
        if "authentication failed" not in str(problem) and type(problem).__name__ != "CredentialsError":
            raise
        raise AIProblem(SIGN_IN_FIRST) from None


LONGEST = 1500          # max tokens per answer


class AI:
    """Base class for the LLM backends."""
    name = ""
    model = None
    at_once = 1         # parallel requests
    guards = ()         # agent middleware

    def hide(self, text):
        """Mask private data."""
        return text

    def fill_in(self, form, instructions, question):
        """Return a structured answer. Retries once on failure."""
        ask = self.model.with_structured_output(form, method="json_schema").with_retry(
            retry_if_exception_type=(OutputParserException, ollama.ResponseError), stop_after_attempt=2, wait_exponential_jitter=False)
        with plain_errors():
            return ask.invoke([SystemMessage(instructions), HumanMessage(self.hide(question))])


class LocalAI(AI):
    # Retry once if the GPU runs out of memory.
    guards = (ModelRetryMiddleware(max_retries=1, retry_on=(ollama.ResponseError,), on_failure="error"),)

    def __init__(self):
        self.name = f"{settings.LOCAL_MODEL} on this computer"
        self.model = ChatOllama(model=settings.LOCAL_MODEL, base_url=settings.OLLAMA_URL, temperature=0, num_ctx=8192,
                                num_predict=LONGEST, reasoning=False, client_kwargs={"timeout": 300})


class ClaudeAI(AI):
    name = "Claude Opus 5.6"
    at_once = 8

    def __init__(self):
        from langchain_anthropic import ChatAnthropic       # lazy import
        self.model = ChatAnthropic(
            model=settings.CLAUDE_MODEL, max_tokens=16000, reasoning_effort="medium",
            # Retry refused requests on another model.
            betas=["server-side-fallback-2026-07-01"], model_kwargs={"extra_body": {"fallbacks": "default"}})
        self.guards = tuple(PIIMiddleware(kind, detector=pattern, apply_to_input=True, apply_to_tool_results=True)
                            for kind, pattern in PRIVATE.items())
        self._rules = [RedactionRule(kind, detector=pattern).resolve() for kind, pattern in PRIVATE.items()]

    def hide(self, text):
        for rule in self._rules:
            text, _ = rule.apply(text)
        return text


CHOICES = {"local": LocalAI, "claude": ClaudeAI}


def local_models():
    """Return the names of the installed Ollama models, or None if Ollama is not running."""
    try:
        found = ollama.Client(host=settings.OLLAMA_URL, timeout=3).list().models
    except (httpx.TransportError, ConnectionError, ollama.ResponseError):
        return None
    return {model.model.removesuffix(":latest") for model in found}
