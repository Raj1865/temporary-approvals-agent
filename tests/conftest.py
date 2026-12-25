"""Shared fixtures."""
import pytest
from langchain_core.language_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from agent import ai, search, settings


@pytest.fixture(autouse=True)
def own_folders(tmp_path, monkeypatch):
    """Use empty folders for each test."""
    monkeypatch.setattr(settings, "DEMO", settings.Place("demo", settings.PROJECT / "data", tmp_path / "demo"))
    monkeypatch.setattr(settings, "MINE", settings.Place("mine", tmp_path / "mine", tmp_path / "mine" / "workspace"))
    settings.DEMO.workspace.mkdir()


class PreparedAI(ai.AI):
    """Fake model with prepared answers. Records all prompts."""
    name = "test"

    def __init__(self, answer, tool_calls=(), writes=()):
        self.answer, self.tool_calls, self.writes, self.saw = answer, tool_calls, list(writes), []

    @property
    def model(self):
        """Return the next prepared answer or tool call."""
        calls = [{"name": name, "args": args, "id": str(number)} for number, (name, args) in enumerate(self.tool_calls)]
        turns = [AIMessage("", tool_calls=calls)] if calls else []
        saw = self.saw

        class Model(GenericFakeChatModel):
            def bind_tools(self, tools, **_):
                return self

            def _generate(self, messages, *more, **options):
                saw.extend(str(message.content) for message in messages)
                return super()._generate(messages, *more, **options)
        return Model(messages=iter([AIMessage(self.writes.pop(0))] if self.writes else [*turns, AIMessage("done")]))

    def fill_in(self, form, instructions, question):
        self.saw.append(question)
        return form.model_validate(self.answer(form, instructions, question))


@pytest.fixture
def quick_search(monkeypatch):
    """Replace the embedding model. Returns the embedded texts."""
    seen = []

    def vectors(self, texts):
        seen.extend(texts)
        return [[1.0] * search.VECTOR_SIZE for _ in texts]
    monkeypatch.setattr(search.OllamaEmbeddings, "embed_documents", vectors)
    return seen
