"""auren memory import (memory/imports.py): history.jsonl in batches that can be resumed, notes picked from
an Obsidian vault, the preview, the question, and the secret guard. Everything is in temporary folders
(conftest's _own_memory and tmp_path). The extractor is memory.extract.facts, with a fake model call
(`rules`) that answers as simple rules would: "remember that ..." in what was said, a note's list items."""

import json
import re

import pytest

from auren import memory, settings
from auren.brain import UsageLimit
from auren.memory import cli as memory_cli
from auren.memory import imports
from auren.memory.extract import Op, facts
from auren.memory.store import LOCKFILE, beside

AT = 1763632800

_REMEMBER = re.compile(r"^(?:(?:hey|ok|okay)\s+)?(?:auren[,\s]+)?(?:please\s+)?remember\s+(?:that\s+)?(?P<fact>.+)$", re.I)
_BULLET = re.compile(r"^\s*[-*+]\s+(?:\[(?P<box>[ xX])\]\s+)?(?P<text>.+?)\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")


def _tidy(text: str) -> str:
    text = " ".join(text.split()).rstrip(".!,;")
    return text[:1].upper() + text[1:]


def rules(system: str, message: str) -> str:
    """The model call, faked: an add for each "remember (that) ..." said, and each list item of a note (an
    open task a loop, a done one left out)."""
    ops = []
    for ex in json.loads(message)["exchanges"]:
        said = ex["text"].removeprefix("You said: ").split("\nAuren: ", 1)[0]
        lines, fenced, bullets = said.splitlines(), False, []
        for line in lines:
            if _FENCE.match(line):
                fenced = not fenced
                continue
            m = None if fenced else _BULLET.match(line)
            if m and m["box"] not in ("x", "X"):
                bullets.append(("loops" if m["box"] == " " else "prefs", _tidy(m["text"])))
        if any(_BULLET.match(line) for line in lines):
            ops += [{"op": "add", "where": w, "text": t, "from": [ex["n"]]} for w, t in bullets]
            continue
        m = _REMEMBER.match(lines[0].strip()) if lines else None
        if m and not lines[0].strip().endswith("?"):
            ops.append({"op": "add", "where": "prefs", "text": _tidy(m["fact"]), "from": [ex["n"]]})
    return json.dumps({"ops": ops})


@pytest.fixture(autouse=True)
def _one_day(monkeypatch):
    from auren.memory import store
    monkeypatch.setattr(store, "today", lambda: "2026-11-29")


@pytest.fixture(autouse=True)
def _fake_model(monkeypatch):
    monkeypatch.setattr(imports, "extract", lambda exs, store=None, ask=None: facts(exs, store=store, ask=ask or rules))


def record(said: str, reply: str = "Okay.", n: int = 0, **more) -> dict:
    return {"at": AT + n * 3600, "source": "voice", "transcript": said, "reply": reply, "tools": [],
            "brain": "claude", **more}


def write_history(records: list[dict], mode: str = "w") -> None:
    with memory.HISTORY_FILE.open(mode) as f:
        for r in records:
            f.write(json.dumps(r) + "\n")


# Eight exchanges: five asked to be remembered, one about a password (never read), two of chatter.
HISTORY = [
    record("remember that I use Zen for work", n=0),
    record("what's the weather", "Sunny.", n=1),
    record("please remember Mira is my sister", n=2),
    record("remember the wifi password is hunter22", n=3),
    record("remember that the gym is on Mondays", n=4),
    record("do you remember what we decided?", n=5),
    record("Auren, remember I like short answers", n=6),
    record("remember that the dentist is Dr Rao", n=7),
]
FACTS = ["I use Zen for work", "Mira is my sister", "The gym is on Mondays", "I like short answers",
         "The dentist is Dr Rao"]


class Asker:
    def __init__(self, *answers: str):
        self.answers = list(answers)
        self.asked: list[str] = []

    def __call__(self, prompt: str) -> str:
        self.asked.append(prompt)
        if not self.answers:
            raise EOFError
        return self.answers.pop(0)


def saved() -> list[str]:
    return [f.text for f in memory.open_store().facts()]


def made() -> list[str]:
    """Every file Auren made for memory: the folder's, and those next to it."""
    out = []
    if memory.ROOT.exists():
        out += [str(p.relative_to(memory.ROOT.parent)) for p in memory.ROOT.rglob("*")] + ["memory/"]
    for suffix in (LOCKFILE, memory.GEN, imports.IMPORTED, ".tombstones"):
        if beside(memory.ROOT, suffix).exists():
            out.append(memory.ROOT.name + suffix)
    return sorted(out)


def history(*answers: str, size: int = 2, **kw):
    ask, shown = Asker(*answers), []
    code = imports.import_history(size=size, ask=ask, out=shown.append, **kw)
    return code, ask, "\n".join(shown)


# --- history: batches and resuming ----------------------------------------------------------------------

def test_history_goes_in_batches_each_asked_before_it_is_saved():
    write_history(HISTORY)
    code, ask, shown = history("yes", "yes", "yes", "yes")
    assert code == 0
    assert saved() == FACTS
    assert len(ask.asked) == 4                  # 4 batches of 2; each has something new
    assert "History, batch 1 (2 exchanges" in shown and "add to prefs: I use Zen for work" in shown
    assert "hunter22" not in shown and "hunter22" not in (memory.ROOT / "prefs.md").read_text()
    assert imports.read_progress()["history"]["at"] == memory.HISTORY_FILE.stat().st_size


def test_a_stopped_import_resumes_where_it_stopped_and_takes_only_new_lines_after():
    write_history(HISTORY)
    code, ask, _ = history("yes", "no")
    assert code == 0 and saved() == FACTS[:1]   # batch 2 was declined: nothing of it saved
    first = imports.read_progress()["history"]["at"]
    assert first == len(b"".join(json.dumps(r).encode() + b"\n" for r in HISTORY[:2]))

    code, ask, shown = history("yes", "yes", "yes")
    assert "Zen" not in shown                   # batch 1 isn't shown again
    assert saved() == FACTS and len(ask.asked) == 3

    write_history([record("remember that the bins go out on Tuesday", n=9)], "a")
    code, ask, shown = history("yes")
    assert len(ask.asked) == 1 and "add to prefs: The bins go out on Tuesday" in shown
    assert saved()[-1] == "The bins go out on Tuesday"


def test_a_run_whose_last_batches_have_nothing_new_still_moves_on_past_them():
    write_history(HISTORY[:1] + [record("what time is it", n=i) for i in range(1, 6)])
    history("yes")
    assert imports.read_progress()["history"]["at"] == memory.HISTORY_FILE.stat().st_size


def test_a_replaced_or_shorter_history_starts_again_and_doubles_nothing():
    write_history(HISTORY)
    history("yes", "yes", "yes", "yes")
    write_history([record("remember that I use Zen for work"), record("remember I drink oat milk", n=1)])
    code, ask, shown = history("yes")
    assert "Zen" not in shown and "add to prefs: I drink oat milk" in shown       # already saved: not again
    assert saved() == FACTS + ["I drink oat milk"]
    code, ask, shown = history(restart=True)
    assert ask.asked == [] and "Nothing new to import." in shown


def test_a_line_still_being_written_waits_for_the_next_import():
    write_history(HISTORY[:2])
    with memory.HISTORY_FILE.open("a") as f:
        f.write(json.dumps(record("remember that I cycle to work", n=3))[:30])
    history("yes")
    assert saved() == FACTS[:1]
    assert imports.read_progress()["history"]["at"] < memory.HISTORY_FILE.stat().st_size


# --- the preview, declining, and memory changing meanwhile ------------------------------------------------

def test_the_preview_shows_everything_and_writes_nothing():
    write_history(HISTORY)
    ask, shown = Asker(), []
    assert imports.import_history(preview=True, size=2, ask=ask, out=shown.append) == 0
    text = "\n".join(shown)
    assert all(f in text for f in FACTS) and "Nothing was saved." in text
    assert ask.asked == [] and made() == []     # no folder, no lock, no progress


def test_the_preview_changes_nothing_in_a_memory_that_is_there():
    memory.open_store().save("Name is Sam")
    write_history(HISTORY)
    before = {p: p.read_bytes() for p in memory.ROOT.parent.rglob("*") if p.is_file()}
    assert imports.main(["history", "--preview"]) == 0
    assert {p: p.read_bytes() for p in memory.ROOT.parent.rglob("*") if p.is_file()} == before


@pytest.mark.parametrize("answer", ["no", "", "yes, but only the first", None])
def test_declining_writes_nothing(answer):
    write_history(HISTORY)
    code, ask, shown = history(*([] if answer is None else [answer]))     # None: stdin closed
    assert code == 0 and len(ask.asked) == 1 and "nothing from this batch was saved" in shown
    assert made() == []


def test_memory_turned_off_while_asking_saves_nothing():
    write_history(HISTORY)

    def ask(prompt):
        memory.switch(False)
        return "yes"
    assert imports.import_history(size=2, ask=ask, out=lambda s: None) == 1
    assert saved() == [] and imports.read_progress() == {}


def test_a_model_failing_part_way_keeps_the_progress_of_what_was_saved(monkeypatch):
    calls = []

    def flaky(exs, store=None, ask=None):
        calls.append(1)
        if len(calls) == 3:
            raise UsageLimit("limited")
        return facts(exs, store=store, ask=rules)
    monkeypatch.setattr(imports, "extract", flaky)
    write_history(HISTORY)
    code, ask, shown = history("yes", "yes")
    assert code == 1 and saved() == FACTS[:2] and "No model answered" in shown
    at = imports.read_progress()["history"]["at"]
    assert at == len(b"".join(json.dumps(r).encode() + b"\n" for r in HISTORY[:4]))

    monkeypatch.setattr(imports, "extract", lambda exs, store=None, ask=None: facts(exs, store=store, ask=rules))
    code, ask, shown = history("yes", "yes")
    assert code == 0 and saved() == FACTS and "Zen" not in shown


def test_a_wipe_while_asking_saves_nothing():
    """The generation is taken before the preview: a wipe during the question is seen when saving."""
    memory.open_store().save("Name is Sam")
    write_history(HISTORY)

    def ask(prompt):
        memory.wipe()
        return "yes"
    assert imports.import_history(size=2, ask=ask, out=lambda s: None) == 1
    assert saved() == [] and imports.read_progress() == {}


def test_memory_turned_off_between_batches_stops_even_a_preview(monkeypatch):
    write_history(HISTORY)
    calls = []

    def extract(exs, store=None, ask=None):
        calls.append(1)
        memory.switch(False)
        return facts(exs, store=store, ask=rules)
    monkeypatch.setattr(imports, "extract", extract)
    shown = []
    assert imports.import_history(preview=True, size=2, ask=Asker(), out=shown.append) == 1
    assert len(calls) == 1 and "turned off" in "\n".join(shown)


def test_the_same_fact_in_two_batches_is_saved_once_and_not_again_on_a_rerun():
    write_history([record("remember that I use Zen for work", n=0), record("chatter", n=1),
                   record("Remember that I use zen for work.", n=2), record("remember I like jazz", n=3)])
    code, ask, shown = history("yes", "yes")
    assert sorted(saved()) == ["I like jazz", "I use Zen for work"]
    assert shown.count("I use Zen for work") == 1
    code, ask, shown = history(restart=True)
    assert ask.asked == [] and "Nothing new to import." in shown
    assert sorted(saved()) == ["I like jazz", "I use Zen for work"]


def test_progress_never_goes_back():
    """Another import that got further meanwhile keeps its place."""
    write_history(HISTORY)
    history("yes", "yes", "yes", "yes")
    end = imports.read_progress()["history"]
    imports._save_progress({"history": {**end, "at": 10}}, memory.generation())
    assert imports.read_progress()["history"] == end


def test_a_replaced_history_with_the_same_first_line_starts_again():
    write_history(HISTORY[:4])
    history("yes", "yes")
    write_history(HISTORY[:1] + [record("remember that I write in Go", n=1), record("chatter", n=2),
                                 record("remember I like jazz", n=3)] + HISTORY[4:])
    code, ask, shown = history("yes", "yes", "yes", "yes")
    assert "I write in Go" in saved() and "I like jazz" in saved()


def test_a_wipe_forgets_how_far_the_import_got():
    write_history(HISTORY)
    history("yes")
    assert beside(memory.ROOT, imports.IMPORTED).exists()
    memory.wipe()
    assert not beside(memory.ROOT, imports.IMPORTED).exists()


# --- memory off ------------------------------------------------------------------------------------------

def test_off_refuses_both_and_creates_nothing(tmp_path, capsys):
    write_history(HISTORY)
    vault = make_vault(tmp_path)
    settings.CONFIG_FILE.write_text("[memory]\nenabled = false\n")
    assert memory_cli.main(["import", "history"]) == 1
    assert memory_cli.main(["import", "obsidian", str(vault), "--folder", "Work"]) == 1
    assert memory_cli.main(["import", "history", "--preview"]) == 1
    assert "Memory is off" in capsys.readouterr().err
    assert made() == []


def test_a_wrong_command_says_how(capsys):
    assert memory_cli.main(["import"]) == 2
    assert memory_cli.main(["import", "notion"]) == 2
    assert memory_cli.main(["import", "history", "--batch", "0"]) == 2
    assert memory_cli.main(["import", "history", "--tag", "x"]) == 2
    assert "usage: auren memory import" in capsys.readouterr().err
    assert made() == []


# --- the extractor seam and the secret guard ---------------------------------------------------------------

def test_the_extractor_is_one_callable_that_can_be_swapped(monkeypatch):
    seen = []

    def fake(exchanges, store=None, ask=None):
        seen.append([(ex.said, ex.reply) for ex in exchanges])
        return [Op("add", "Works on the billing migration", "projects", "Billing")]
    monkeypatch.setattr(imports, "extract", fake)
    write_history(HISTORY[:2])
    history("yes")
    assert seen == [[("remember that I use Zen for work", "Okay."), ("what's the weather", "Sunny.")]]
    assert [(f.file, f.text) for f in memory.open_store().facts()] == [
        ("projects/billing.md", "Works on the billing migration")]


def answering(*ops: dict):
    return lambda exs, store=None, ask=None: facts(exs, store=store, ask=lambda s, m: json.dumps({"ops": list(ops)}))


def add(text: str, where: str = "prefs", name: str = "") -> dict:
    return {"op": "add", "where": where, "name": name, "text": text, "from": [1]}


def test_a_secret_looking_fact_is_left_out_by_the_guard(monkeypatch):
    st = memory.open_store()
    st.save("purple-otter-42", "secrets", "garage")
    st.save("old-door-code-9", "secrets", "door")
    st.remove(st.secret("door"))                # forgotten: its value is a tombstone now
    monkeypatch.setattr(imports, "extract", answering(
        add("The garage sticker says purple-otter-42"),     # a saved secret's value
        add("Old note: old-door-code-9 on the fridge"),     # a forgotten one's
        add("Uses export GITHUB_TOKEN=abc123 in the shell"),
        add("Sets GITHUB_TOKEN = example in the shell"),
        add("Bank PIN is 4512"),
        add("Sk-ant-abcdefghijklmnopqrstuvwx is the key"),  # capitalised by the model
        add("hunter22", "secrets", "wifi"),                 # never saved to secrets.md
        add("Knows the plan", "people", "Purple-Otter-42"),
        add("Uses a<!---->purple-otter-42 trick"),          # as the store would write it
        add("Takes the bus on Fridays"),
    ))
    write_history(HISTORY[:1])
    code, ask, shown = history("yes")
    assert saved() == ["Takes the bus on Fridays"]
    for value in ("purple-otter-42", "old-door-code-9", "abc123", "example", "4512", "sk-ant", "hunter22"):
        assert value not in shown.lower()
    assert st.secret_names() == ["garage"]      # secrets.md as it was


def test_the_guard_is_asked_again_when_saving(monkeypatch):
    """A secret saved while the user was reading the preview still keeps its value out."""
    monkeypatch.setattr(imports, "extract", answering(add("Locker is blue-fox-7"), add("Likes tea")))
    write_history(HISTORY[:1])

    def ask(prompt):
        memory.open_store().save("blue-fox-7", "secrets", "locker")
        return "yes"
    imports.import_history(ask=ask, out=lambda s: None)
    assert saved() == ["Likes tea"]


def test_an_import_only_adds(monkeypatch):
    """The past never changes, closes or marks as used a fact saved since."""
    st = memory.open_store()
    st.save("Lives in Porto")
    fact = st.facts()[0]
    monkeypatch.setattr(imports, "extract", answering(
        {"op": "replace", "id": fact.id, "text": "Lives in Lisbon", "from": [1]},
        {"op": "mentioned", "id": fact.id, "from": [1]}, add("Likes tea")))
    write_history(HISTORY[:1])
    code, ask, shown = history("y")             # "y" is a yes, as [y/N] says
    assert code == 0 and sorted(saved()) == ["Likes tea", "Lives in Porto"]
    assert "Lisbon" not in shown and [f.fields for f in memory.open_store().facts() if f.id == fact.id] == [fact.fields]


def test_no_model_answering_stops_with_nothing_saved(monkeypatch):
    def limited(exs, store=None, ask=None):
        raise UsageLimit("both limited")
    monkeypatch.setattr(imports, "extract", limited)
    write_history(HISTORY)
    code, ask, shown = history("yes")
    assert code == 1 and "No model answered" in shown and ask.asked == []
    assert made() == []


# --- Obsidian --------------------------------------------------------------------------------------------

NOTES = {
    "Work/stack.md": "---\ntags: [work, tools]\n---\n# Stack\n\n- Uses Zen for work\n- [ ] Ask Priya about the deploy\n"
                     "- [x] Fix the router\n",
    "Work/Meetings/standup.md": "Standup notes #meeting\n\n- Standup is at 9:30\n",
    "Home/garden.md": "---\ntags:\n  - home/garden\n---\n- Waters the tomatoes on Sunday\n",
    "Home/kitchen.md": "Kitchen #home\n\n- Drinks oat milk\n\n```\n- not a fact #home-code\n```\n",
    "Home/passwords.md": "#home\n\n- Plain text that would be read\n",
    "inbox.md": "- Read later #reading\n",
    ".obsidian/workspace.md": "- Not a note #home\n",
    ".trash/old.md": "- Deleted note #home\n",
}


def make_vault(tmp_path):
    vault = tmp_path / "vault"
    for name, text in NOTES.items():
        (vault / name).parent.mkdir(parents=True, exist_ok=True)
        (vault / name).write_text(text)
    return vault


def obsidian(vault, *answers, folders=(), tags=(), **kw):
    ask, shown = Asker(*answers), []
    code = imports.import_obsidian(vault and str(vault), list(folders), list(tags), ask=ask, out=shown.append, **kw)
    return code, ask, "\n".join(shown)


def test_obsidian_by_folder_takes_that_folder_and_the_ones_in_it(tmp_path):
    code, ask, shown = obsidian(make_vault(tmp_path), "yes", folders=["Work"])
    assert code == 0 and len(ask.asked) == 1
    assert sorted(saved()) == ["Ask Priya about the deploy", "Standup is at 9:30", "Uses Zen for work"]
    loops = memory.open_store().facts(["loops.md"])
    assert [f.text for f in loops] == ["Ask Priya about the deploy"]           # an open task is a loop
    assert "Fix the router" not in shown                                       # a done one is left out


def test_obsidian_by_tag_takes_front_matter_inline_and_nested_tags(tmp_path):
    code, ask, shown = obsidian(make_vault(tmp_path), "yes", tags=["#home"])
    assert saved() == ["Waters the tomatoes on Sunday", "Drinks oat milk"]
    assert "Plain text" not in shown            # passwords.md is never read
    assert "Not a note" not in shown and "Deleted note" not in shown           # .obsidian, .trash
    assert "not a fact" not in shown            # in a code block
    vault = make_vault(tmp_path / "again")
    assert [n.file for n in imports.select(imports.notes(vault), [], ["home-code"])] == []
    assert [n.file for n in imports.select(imports.notes(vault), [], ["tools"])] == ["Work/stack.md"]


def test_obsidian_asks_which_notes_when_none_are_named(tmp_path):
    vault = make_vault(tmp_path)
    code, ask, shown = obsidian(vault, "#reading Home/garden.md", "yes")
    assert "Folders: (top level) (1), Home (2), Work (2)" in shown      # passwords.md not even counted
    assert "#home/garden (1)" in shown
    assert saved() == ["Waters the tomatoes on Sunday", "Read later #reading"]

    code, ask, shown = obsidian(vault, "")                  # nothing picked: nothing imported
    assert "Nothing was imported." in shown and saved() == ["Waters the tomatoes on Sunday", "Read later #reading"]


def test_obsidian_preview_and_declining_write_nothing(tmp_path):
    vault = make_vault(tmp_path)
    code, ask, shown = obsidian(vault, folders=["Work"], preview=True)
    assert "Uses Zen for work" in shown and ask.asked == [] and made() == []
    code, ask, shown = obsidian(vault, "no", folders=["Work"])
    assert made() == []


def test_obsidian_notes_go_through_the_guard(tmp_path):
    memory.open_store().save("purple-otter-42", "secrets", "garage")
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "garage.md").write_text("- Garage sticker is purple-otter-42\n- API_KEY=abc123def\n- Bike is red\n")
    (vault / "purple-otter-42.md").write_text("- Named after a secret\n")
    (vault / "tags.md").write_text("#purple-otter-42 #bikes\n- Rides on Saturdays\n")
    code, ask, shown = obsidian(vault, "", folders=[])
    assert "purple-otter-42" not in shown and "#bikes (1)" in shown        # the picker hides it too
    code, ask, shown = obsidian(vault, "yes", folders=[""])
    assert sorted(saved()) == ["Bike is red", "Rides on Saturdays"]
    assert "purple-otter-42" not in shown and "abc123" not in shown


def test_obsidian_finds_the_open_vault_from_its_config(tmp_path, monkeypatch):
    from auren import config
    vault = make_vault(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    conf = tmp_path / "xdg/obsidian/obsidian.json"
    conf.parent.mkdir(parents=True)
    conf.write_text(json.dumps({"vaults": {"a": {"path": str(other)}, "b": {"path": str(vault), "open": True},
                                           "c": {"path": str(tmp_path / "gone")}}}))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(config, "HOME", tmp_path)
    assert imports.vaults() == [vault, other]
    code, ask, shown = obsidian(None, "yes", folders=["Work"])
    assert "Uses Zen for work" in saved()
