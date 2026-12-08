"""Does memory_search find the right memory? Questions a user might ask, over the made-up memory folder in
tests/fixtures/memory, with no model calls: the fact (or past exchange) that answers each one must come back
among the first few. The brain rewords its own queries, so these are the words it would search with."""

import shutil
from pathlib import Path

import pytest

from auren import memory

FIXTURE = Path(__file__).parent / "fixtures/memory"

# (search words, the id of the fact that answers it): it must be among the first three facts.
FACTS = [
    ("what's my sister's name", "m00001"),
    ("which browser for banking", "p00001"),
    ("when is Mira's birthday", "m00002"),
    ("how do I reach my sister", "m00003"),
    ("who is my manager", "t00001"),
    ("does Tomas like chat or email", "t00002"),
    ("where is the dentist", "o00001"),
    ("what browser do I use for work", "p00001"),
    ("music while coding", "p00002"),
    ("which theme do I like", "p00003"),
    ("how do I take my coffee", "p00004"),
    ("what volume in the evening", "p00005"),
    ("which app for meetings", "p00006"),
    ("where do I keep my notes", "p00007"),
    ("which coding agent for big refactors", "p00008"),
    ("which code editor do I use", "p00010"),
    ("the landlord", "l00001"),
    ("when do I renew the car insurance", "l00002"),
    ("what did I promise to send Mira", "l00003"),
    ("which codex job am I waiting on", "l00004"),
    ("what is the billing migration", "b00001"),
    ("when is the cutover", "b00002"),
    ("what waters the plants", "g00001"),
    ("where is the garden bot code", "g00002"),
    ("what's my name", "c00001"),
    ("where do I work", "c00002"),
    ("errands", ""),               # written by hand, without an id comment: found by its text
]

# (search words, words in the past exchange that answers it)
EXCHANGES = [
    ("what did we decide about the mascot", "spins its ring"),
    ("which pizza place did we order from", "Forno Rosso"),
    ("gym schedule", "Monday, Wednesday and Friday"),
    ("what book was I reading", "Left Hand of Darkness"),
    ("dentist appointment", "filling went fine"),
]


@pytest.fixture
def index(tmp_path, monkeypatch):
    root = tmp_path / "memory"
    shutil.copytree(FIXTURE, root)
    history = root / "history.jsonl"
    monkeypatch.setattr(memory, "ROOT", root)
    monkeypatch.setattr(memory, "HISTORY_FILE", history)
    # Made here, not in the fixture folder: the repository ignores files called secrets*.
    st = memory.open_store()
    st.save("correct-horse-battery", "secrets", "router")
    st.save("purple-otter-42", "secrets", "wifi")
    return memory.open_index()


@pytest.mark.parametrize("words,want", FACTS)
def test_the_fact_that_answers_comes_back_first(index, words, want):
    facts = [h for h in index.search(words) if h.kind == "fact"][:3]
    if want:
        assert want in [h.id for h in facts], (words, [h.text for h in facts])
    else:
        assert any("errands" in h.text for h in facts), words


@pytest.mark.parametrize("words,want", EXCHANGES)
def test_past_conversations_are_found(index, words, want):
    exchanges = [h.text for h in index.search(words) if h.kind == "exchange"]
    assert any(want in t for t in exchanges), (words, exchanges)


def test_replaced_and_closed_facts_are_not_found(index):
    assert "p00009" not in [h.id for h in index.search("VS Code editor")]
    assert "l00005" not in [h.id for h in index.search("printer driver")]


@pytest.mark.parametrize("words", ["router password", "wifi", "purple otter", "correct horse battery",
                                   "secrets", "router page key", "weather api key"])
def test_secrets_never_come_back(index, words):
    for h in index.search(words, facts=50, exchanges=50):
        assert "purple-otter-42" not in h.text and "correct-horse-battery" not in h.text, h
        assert "wx-123" not in h.text and not h.file.startswith("secrets"), h


def test_the_search_tool_answers_with_ids_and_files(index, monkeypatch):
    from auren import tools
    from auren.tools import Runtime
    out = Runtime(Path("/nonexistent/tools.sock")).call("daemon", "memory_search", {"words": "sister name"})[0]
    assert "[m00001] (people/mira) Mira is Sam's sister" in out
    assert tools.TOOLS["memory_search"].repeatable
