"""Extraction, ageing and the Memory page (decision 0004, PR 2). Everything lives in conftest's temporary
memory folder; the model is a fake `ask`.

Secret fixtures are chosen so that only the check under test catches them: a saved value ("zebrawombat")
that no word list knows, a credential shape (a GitHub token, a Bearer credential) with no secret-sounding
word around it. Each test asserts that first."""

import asyncio
import datetime
import importlib.util
import json
import logging
import threading
import time
import types

import pytest
from test_memory import _Brain, _Harness, call, settle

from auren import daemon, memory, settings
from auren.brain import BrainError, UsageLimit, oneoff
from auren.memory import age, core, extract, page
from auren.memory.extract import Exchange, Op, Unreadable
from auren.memory.index import secretive
from auren.memory.store import Fact

DAY = datetime.date.today().isoformat()
VALUE = "zebrawombat"                           # a saved secret's value: only the guard knows it
GH = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2"        # a credential shape: only the redactor knows it
BEARER = "Authorization: Bearer eyJhbGciOi.payload.sig"


def ago(days: int) -> str:
    return (datetime.date.today() - datetime.timedelta(days=days)).isoformat()


@pytest.fixture
def st():
    return memory.open_store()


def answering(*ops, calls=None):
    """A fake model that answers these ops (and records what it was sent)."""
    def ask(system, message):
        if calls is not None:
            calls.append(json.loads(message))
        return json.dumps({"ops": list(ops)})
    return ask


def ex(said, reply="Okay."):
    return Exchange(said, reply)


def add(text, where="core", **extra):
    return {"op": "add", "where": where, "text": text, "from": [1], **extra}


def all_facts(st):
    return st.facts(inactive=True)


def age_fact(st, file, text, saved=None, used=None):
    pg = st.read(file)
    for f in pg.facts:
        if f.text == text:
            if saved:
                f.fields["saved"] = saved
            if used:
                f.fields["used"] = used
            elif "used" in f.fields:
                del f.fields["used"]
    st.write(pg)


def test_the_fixtures_are_caught_only_by_what_they_test(st):
    assert not secretive(f"the garage opener is {VALUE}")          # only the guard
    assert secretive(f"the garage opener is {VALUE}", guard=st.guard()) is False      # nothing saved yet
    st.save(VALUE, "secrets", "garage")
    assert secretive(f"the garage opener is {VALUE}", guard=st.guard())
    from auren.safety import mentions_secrets
    for text in (f"the deploy uses {GH}", f"curl -H '{BEARER}'"):
        assert not mentions_secrets(text) and secretive(text)       # only the credential shapes


def test_a_secret_named_assignment_with_spaces_is_secretive():
    for text in ("Sets GITHUB_TOKEN = example in the shell", "api_key =example", "DB_PASSWORD= hunter2",
                 "GITHUB_TOKEN=abc123"):
        assert secretive(text), text
    for text in ("Takes the bus on Fridays", "x = 1 in the tests", "Total = 12 apples"):
        assert not secretive(text), text


# --- check: what the model's operations may do --------------------------------------------------------

def test_an_add_is_checked_and_doubles_in_one_answer_are_dropped(st):
    ops = extract.facts([ex("I work at Acme as a designer")], store=st, ask=answering(
        add("Works at Acme as a designer"),
        add("works at acme as a designer."),
        add("Somewhere else", "nowhere"),
        add("Has no name", "people"),
        add("Sam is the user's brother", "people", name="Sam"),
        {"op": "fly", "text": "Not an op", "from": [1]},
        add("   ")))
    assert [(o.op, o.where, o.name, o.text, o.sources) for o in ops] == [
        ("add", "core", "", "Works at Acme as a designer", (0,)),
        ("add", "people", "Sam", "Sam is the user's brother", (0,))]
    assert not memory.ROOT.exists()              # facts() writes nothing


@pytest.mark.parametrize("cited", [None, [], [3], [0], ["1"], [True], [1.0], "1", [1, 3]])
def test_every_op_must_cite_exchanges_it_was_shown(st, cited):
    op = {"op": "add", "where": "core", "text": "Likes tea"}
    if cited is not None:
        op["from"] = cited
    assert extract.facts([ex("I like tea"), ex("hi")], store=st, ask=answering(op)) == []
    assert [o.text for o in extract.facts([ex("I like tea"), ex("hi")], store=st,
                                          ask=answering({**op, "from": [1, 2]}))] == ["Likes tea"]


def test_an_op_citing_an_exchange_that_was_not_sent_is_dropped(st):
    st.save(VALUE, "secrets", "garage")
    calls = []
    ops = extract.facts([ex(f"the garage opener is {VALUE}"), ex("I like tea")], store=st,
                        ask=answering({**add("Has a garage"), "from": [1]}, {**add("Likes tea"), "from": [2]},
                                      calls=calls))
    assert [e["n"] for e in calls[0]["exchanges"]] == [2]
    assert [o.text for o in ops] == ["Likes tea"]


@pytest.mark.parametrize("bad", [{"text": 5}, {"text": ["Likes tea"]}, {"text": None}, {"name": 3}])
def test_text_must_be_a_string(st, bad):
    assert extract.facts([ex("hi")], store=st, ask=answering({**add("Likes tea", "people", name="Sam"), **bad})) == []


def test_an_id_must_be_one_it_was_shown_and_a_pinned_fact_is_never_changed(st):
    tea = st.save("Likes tea", "prefs")
    name = st.save("Name is Sam", "core", pinned=True)
    cite = {"from": [1]}
    ops = extract.facts([ex("I still like tea, and call me Sam")], store=st, ask=answering(
        {"op": "update", "id": "ffffff", "text": "Unknown", **cite},
        {"op": "replace", "id": name.id, "text": "Name is Bob", **cite},
        {"op": "close", "id": name.id, **cite},
        {"op": "mentioned", "id": name.id, **cite},
        {"op": "update", "id": tea.id, "text": "likes tea", **cite},
        {"op": "update", "id": tea.id.upper(), "text": "Likes green tea", **cite},
        {"op": "close", "id": tea.id}))                 # cites nothing
    assert [(o.op, o.id, o.text) for o in ops] == [
        ("mentioned", name.id, ""), ("mentioned", tea.id, ""), ("update", tea.id, "Likes green tea")]


def test_an_id_two_facts_have_is_not_used(st):
    memory.ROOT.mkdir(mode=0o700)
    (memory.ROOT / "prefs.md").write_text("- Likes tea <!-- id=dddddd -->\n")
    (memory.ROOT / "loops.md").write_text("- Call the plumber <!-- id=dddddd -->\n")
    assert extract.facts([ex("I called the plumber")], store=st,
                         ask=answering({"op": "close", "id": "dddddd", "from": [1]})) == []


def test_the_model_is_shown_saved_facts_but_never_secrets(st):
    st.save("Likes tea", "prefs")
    st.save(VALUE, "secrets", "garage")
    calls = []
    extract.facts([ex("hello")], store=st, ask=answering(calls=calls))
    sent = json.dumps(calls)
    assert "Likes tea" in sent and VALUE not in sent and "garage" not in sent


@pytest.mark.parametrize("said,reply", [
    (f"the garage opener is {VALUE}", "Got it."),                 # the saved value, in what was said
    ("what opens the garage?", f"It's {VALUE}."),                 # ...or in the reply
    (f"the deploy uses {GH}", "Right."),
    ("set up the request", f"Sent it with {BEARER}"),
])
def test_an_exchange_holding_a_secret_is_not_sent_at_all(st, said, reply):
    st.save(VALUE, "secrets", "garage")
    calls = []
    extract.facts([ex(said, reply), ex("I like tea", "Noted.")], store=st, ask=answering(calls=calls))
    sent = json.dumps(calls)
    assert said not in sent and reply not in sent and "I like tea" in sent       # the whole exchange
    calls.clear()
    assert extract.facts([ex(said, reply)], store=st, ask=answering(calls=calls)) == []
    assert calls == []                           # nothing left to send: no call


def test_an_op_holding_a_secret_is_dropped(st):
    st.save(VALUE, "secrets", "garage")
    ops = extract.facts([ex("hi")], store=st, ask=answering(
        add(f"Garage opener is {VALUE}"), add(f"Deploys with {GH}"), add("Likes tea"),
        add("Sam's number", "people", name=VALUE)))
    assert [o.text for o in ops] == ["Likes tea"]


@pytest.mark.parametrize("text", ["Takes medication for asthma", "Earns 90k a year"])
@pytest.mark.parametrize("flag", [True, "yes", 1])
def test_a_sensitive_op_needs_the_user_to_have_said_remember(st, text, flag):
    op = add(text, sensitive=flag)
    assert extract.facts([ex("so anyway")], store=st, ask=answering(op)) == []
    assert extract.facts([ex("I don't remember the dose")], store=st, ask=answering(op)) == []
    kept = extract.facts([ex("please remember that")], store=st, ask=answering(op))
    assert [o.text for o in kept] == [text]
    # "remember" said in another exchange than the one it came from doesn't count
    other = {**op, "from": [2]}
    assert extract.facts([ex("remember to call"), ex("so anyway")], store=st, ask=answering(other)) == []


def test_without_the_label_the_words_decide_nothing(st):
    """No vocabulary: what the model didn't label sensitive is kept, whatever its words."""
    ops = extract.facts([ex("so anyway")], store=st, ask=answering(
        add("Takes medication for asthma", sensitive=False), add("Is learning Rust")))
    assert [o.text for o in ops] == ["Takes medication for asthma", "Is learning Rust"]


@pytest.mark.parametrize("answer", ["", "sure!", '{"ops": "none"}', "[1, 2]", '{"ok": true}'])
def test_an_unreadable_answer_raises(st, answer):
    with pytest.raises(Unreadable):
        extract.facts([ex("hi")], store=st, ask=lambda s, m: answer)


def test_ops_that_are_not_objects_are_skipped(st):
    assert extract.facts([ex("hi")], store=st, ask=lambda s, m: '{"ops": [1, "x"]}') == []


def test_no_call_after_a_wipe_or_with_extraction_turned_off(st):
    gen = memory.state()[1]
    calls = []
    memory.wipe()
    assert extract.facts([ex("I like tea")], store=st, ask=answering(calls=calls), gen=gen) == []
    gen = memory.state()[1]
    settings.save({"memory.extract": False})
    assert extract.facts([ex("I like tea")], store=st, ask=answering(calls=calls), gen=gen) == []
    assert calls == []


# --- apply: code makes the changes ---------------------------------------------------------------------

def test_an_add_is_saved_marked_auto_with_the_time(st):
    done = extract.apply([Op("add", "Likes tea", "prefs")], store=st)
    (op, f), = done
    assert f.file == "prefs.md" and f.fields["auto"].startswith(DAY + "T")
    assert f.fields["saved"] == f.fields["auto"]
    assert [x.text for x in st.facts(["prefs.md"])] == ["Likes tea"]


def test_an_add_already_saved_anywhere_or_nearly_in_its_file_is_only_marked_used(st):
    tea = st.save("Likes tea", "core")
    age_fact(st, "core.md", "Likes tea", saved=ago(200))
    coffee = st.save("Drinks black coffee every morning before work", "prefs")
    age_fact(st, "prefs.md", coffee.text, saved=ago(200))
    done = extract.apply([Op("add", "likes tea.", "prefs"),
                          Op("add", "Drinks black coffee every single morning before work", "prefs")], store=st)
    assert done == []
    assert len(st.facts()) == 2
    assert {f.id: f.fields.get("used") for f in st.facts()} == {tea.id: DAY, coffee.id: DAY}


def test_a_similar_fact_in_another_file_is_still_added(st):
    st.save("Drinks black coffee every morning before work", "prefs")
    done = extract.apply([Op("add", "Drinks black coffee every single morning before work", "core")], store=st)
    assert len(done) == 1 and done[0][1].file == "core.md"


def test_update_replace_and_close(st):
    tea = st.save("Likes tea", "prefs")
    city = st.save("Lives in Lisbon", "core")
    job = st.save("Waiting on the passport renewal", "loops")
    known = {f.id: f for f in st.facts()}
    done = extract.apply([Op("update", "Likes green tea", id=tea.id, fact=known[tea.id]),
                          Op("replace", "Lives in Porto", id=city.id, fact=known[city.id]),
                          Op("close", id=job.id, fact=known[job.id])], store=st)
    assert [op.op for op, _ in done] == ["update", "replace", "close"]
    by_text = {f.text: f for f in all_facts(st)}
    assert by_text["Likes green tea"].fields["auto"].startswith(DAY) and by_text["Likes green tea"].id == tea.id
    porto = by_text["Lives in Porto"]
    assert porto.fields["auto"].startswith(DAY) and porto.id != city.id
    assert by_text["Lives in Lisbon"].fields.get("replaced") == porto.id
    assert by_text["Waiting on the passport renewal"].fields.get("closed") == DAY
    assert {f.text for f in st.facts()} == {"Likes green tea", "Lives in Porto"}     # the old ones aren't active


@pytest.mark.parametrize("kind", ["update", "replace"])
def test_an_update_into_words_another_fact_has_closes_the_old_one(st, kind):
    tea = st.save("Likes tea", "prefs")
    green = st.save("Likes green tea", "core")
    known = {f.id: f for f in st.facts()}
    (op, got), = extract.apply([Op(kind, "likes green tea", id=tea.id, fact=known[tea.id])], store=st)
    assert got.fields.get("closed") == DAY
    assert [f.text for f in st.facts()] == ["Likes green tea"]
    assert st.facts()[0].id == green.id and st.facts()[0].fields.get("used") == DAY


def test_a_fact_pinned_or_forgotten_since_is_left_alone(st):
    tea = st.save("Likes tea", "prefs")
    gone = st.save("Lives in Lisbon", "core")
    known = {f.id: f for f in st.facts()}
    st.pin(known[tea.id])
    st.remove(known[gone.id])
    done = extract.apply([Op("update", "Likes green tea", id=tea.id, fact=known[tea.id]),
                          Op("close", id=gone.id, fact=known[gone.id])], store=st)
    assert done == []
    assert [f.text for f in st.facts()] == ["Likes tea"]


def test_an_id_another_fact_took_since_is_left_alone(st):
    tea = st.save("Likes tea", "prefs")
    (op,) = extract.facts([ex("I like green tea")], store=st,
                          ask=answering({"op": "update", "id": tea.id, "text": "Likes green tea", "from": [1]}))
    with (memory.ROOT / "loops.md").open("a") as f:         # copied by hand meanwhile
        f.write(f"- Call the plumber <!-- id={tea.id} -->\n")
    assert extract.apply([op], store=st) == []
    assert {f.text for f in st.facts()} == {"Likes tea", "Call the plumber"}


def test_apply_does_nothing_once_memory_was_switched_or_extraction_turned_off(st):
    gen = memory.state()[1]
    write_history(record("I like tea", gen=gen))
    end = memory.HISTORY_FILE.stat().st_size
    memory.switch(False)
    memory.switch(True)
    assert extract.apply([Op("add", "Likes tea", "prefs")], store=st, gen=gen,
                         checkpoint=(memory.HISTORY_FILE, end, 0)) is None
    assert st.facts() == [] and extract.load_checkpoint(st) == 0
    settings.save({"memory.extract": False})
    assert extract.apply([Op("add", "Likes tea", "prefs")], store=st) is None
    assert st.facts() == []


def test_apply_drops_a_secret_saved_meanwhile(st):
    (op,) = extract.facts([ex("hi")], store=st, ask=answering(add(f"Garage opener is {VALUE}")))
    st.save(VALUE, "secrets", "garage")
    assert extract.apply([op], store=st) == []
    assert [f.file for f in st.facts()] == []


def test_extraction_can_never_save_a_secret(st):
    with pytest.raises(ValueError):
        st.save(VALUE, "secrets", "garage", auto=True)


# --- the checkpoint and history.jsonl -------------------------------------------------------------------

def record(said, reply="Okay.", gen=None, **extra):
    rec = {"at": 1.0, "source": "voice", "transcript": said, "reply": reply, **extra}
    if gen is not None:
        rec["memory"] = gen
    return json.dumps(rec) + "\n"


def write_history(*lines, append=False):
    with memory.HISTORY_FILE.open("a" if append else "w") as f:
        f.write("".join(lines))


def test_run_reads_new_exchanges_once_and_the_checkpoint_moves_on(st):
    gen = memory.state()[1]
    write_history(record("I like tea", gen=gen))
    calls = []
    tea = add("Likes tea", "prefs")
    assert extract.run(ask=answering(tea, calls=calls)) == 1
    assert extract.load_checkpoint(st) == memory.HISTORY_FILE.stat().st_size
    assert extract.run(ask=answering(tea, calls=calls)) == 0
    assert len(calls) == 1                      # nothing new: no call
    write_history(record("I work at Acme", gen=gen), append=True)
    assert extract.run(ask=answering(add("Works at Acme"), calls=calls)) == 1
    (only,) = calls[1]["exchanges"]
    assert "I work at Acme" in only["text"] and "I like tea" not in only["text"]
    assert {f.text for f in st.facts()} == {"Likes tea", "Works at Acme"}


@pytest.mark.parametrize("error", [UsageLimit("limited"), BrainError("not installed")])
def test_a_failed_call_leaves_the_checkpoint_and_logs_no_words(st, error, caplog):
    gen = memory.state()[1]
    write_history(record("I like tea", gen=gen))

    def failing(system, message):
        raise error
    with caplog.at_level(logging.INFO):
        assert extract.run(ask=failing) == 0
    assert extract.load_checkpoint(st) == 0
    assert "limited" not in caplog.text and "not installed" not in caplog.text
    assert extract.run(ask=answering(add("Likes tea", "prefs"))) == 1


def test_an_unreadable_answer_is_tried_again_and_skipped_after_three(st, caplog):
    gen = memory.state()[1]
    write_history(record("I like tea", gen=gen))
    calls = []

    def babble(system, message):
        calls.append(message)
        return "I like tea too! the user said so"
    with caplog.at_level(logging.INFO):
        for _ in range(extract.STRIKES - 1):
            assert extract.run(ask=babble) == 0
            assert extract.load_checkpoint(st) == 0
        assert extract.run(ask=babble) == 0
    assert extract.load_checkpoint(st) == memory.HISTORY_FILE.stat().st_size     # skipped
    assert len(calls) == extract.STRIKES
    assert "like tea" not in caplog.text and caplog.text.count("skipped") == 1


def test_a_good_answer_between_clears_the_strikes(st):
    gen = memory.state()[1]
    write_history(record("I like tea", gen=gen))
    assert extract.run(ask=lambda s, m: "nope") == 0
    assert extract.run(ask=answering()) == 0
    write_history(record("I work at Acme", gen=gen), append=True)
    for _ in range(extract.STRIKES - 1):
        assert extract.run(ask=lambda s, m: "nope") == 0
    assert extract.load_checkpoint(st) == len(record("I like tea", gen=gen))


def test_only_exchanges_had_with_memory_on_in_this_generation_are_read(st):
    gen = memory.state()[1]
    kept_aside = "the garage opener is in the blue drawer"
    assert not secretive(kept_aside)             # only the memory_secret tool marks it
    write_history(record("said while off"), record("said before a wipe", gen=gen - 1 if gen else 99),
                  record("", gen=gen), record("cancelled", "(cancelled)", gen=gen),
                  record(kept_aside, gen=gen, tools=["memory_secret"]),
                  record("", gen=gen, source="forget"), record("I like tea", gen=gen),
                  record("true is not a generation", gen=True))
    calls = []
    extract.run(ask=answering(calls=calls))
    assert len(calls) == 1
    sent = [e["text"] for e in calls[0]["exchanges"]]
    assert len(sent) == 1 and "I like tea" in sent[0]


def test_a_line_being_written_waits_and_a_new_history_is_read_from_the_start(st):
    gen = memory.state()[1]
    write_history(record("I like tea", gen=gen), '{"transcript": "half')
    got, end, start = extract.pending(memory.HISTORY_FILE, 0, gen)
    assert [e.said for e in got] == ["I like tea"] and end == len(record("I like tea", gen=gen)) and start == 0
    write_history(record("new file", gen=gen))
    got, _, _ = extract.pending(memory.HISTORY_FILE, 10_000, gen)
    assert [e.said for e in got] == ["new file"]


def test_upto_reads_only_what_was_said_before_it(st):
    gen = memory.state()[1]
    write_history(record("I like tea", gen=gen), record("I work at Acme", gen=gen))
    calls = []
    extract.run(ask=answering(calls=calls), upto=len(record("I like tea", gen=gen)))
    assert [len(c["exchanges"]) for c in calls] == [1] and "I like tea" in calls[0]["exchanges"][0]["text"]
    extract.run(ask=answering(calls=calls))
    assert "I work at Acme" in calls[1]["exchanges"][0]["text"]


def test_a_batch_is_at_most_batch_long_and_the_checkpoint_is_written_with_nothing_saved(st, monkeypatch):
    gen = memory.state()[1]
    monkeypatch.setattr(extract, "BATCH", 2)
    write_history(*(record(f"thing {i}", gen=gen) for i in range(5)))
    calls = []
    extract.run(ask=answering(calls=calls))
    assert [len(c["exchanges"]) for c in calls] == [2, 2, 1]
    assert extract.load_checkpoint(st) == memory.HISTORY_FILE.stat().st_size
    assert extract.checkpoint_file(st).parent == memory.ROOT.parent and not memory.ROOT.exists()
    extract.run(ask=answering(calls=calls))
    assert len(calls) == 3                       # not read again


def test_a_checkpoint_for_another_history_reads_from_the_start(st):
    gen = memory.state()[1]
    first = record("I like tea", gen=gen)
    write_history(first)
    extract.run(ask=answering())
    assert extract.load_checkpoint(st) == len(first)
    write_history(record("I like tee", gen=gen))       # the same length, other words: a new file's line
    assert extract.load_checkpoint(st) == 0
    # The same words, another file. The old one is moved aside, not deleted: a deleted file's inode can go to
    # the next file made (ext4 does), and the same inode and bytes are the same file to the checkpoint.
    memory.HISTORY_FILE.rename(memory.HISTORY_FILE.with_name("old-history.jsonl"))
    write_history(first)
    assert extract.load_checkpoint(st) == 0


def test_a_bad_checkpoint_reads_from_the_start(st):
    write_history(record("I like tea", gen=1))
    extract.checkpoint_file(st).parent.mkdir(parents=True, exist_ok=True)
    for text in ("", "nope", '{"offset": -1}', '{"offset": true}', "[3]", '{"offset": 5, "start": 0}'):
        extract.checkpoint_file(st).write_text(text)
        assert extract.load_checkpoint(st) == 0


def test_extract_false_or_memory_off_runs_nothing(st):
    gen = memory.state()[1]
    write_history(record("I like tea", gen=gen))
    calls = []
    settings.save({"memory.extract": False})
    assert not extract.wanted()
    assert extract.run(ask=answering(add("Likes tea", "prefs"), calls=calls)) == 0
    settings.save({"memory.extract": True})
    assert extract.wanted()
    memory.switch(False)
    assert extract.run(ask=answering(add("Likes tea", "prefs"), calls=calls)) == 0
    assert extract.facts([ex("I like tea")], ask=answering(calls=calls)) == []
    assert calls == []
    assert not memory.ROOT.exists() and not extract.checkpoint_file(st).exists()


def test_run_stops_once_shutting_down(st, monkeypatch):
    gen = memory.state()[1]
    write_history(record("I like tea", gen=gen))
    monkeypatch.setattr(oneoff, "_closed", threading.Event())

    def closing(system, message):
        oneoff.close()
        return json.dumps({"ops": [add("Likes tea")]})
    assert extract.run(ask=closing) == 0
    assert st.facts() == [] and extract.load_checkpoint(st) == 0


# --- the one-off call -----------------------------------------------------------------------------------

def _claude_says(monkeypatch, code, out, err=""):
    monkeypatch.setattr(oneoff.shutil, "which", lambda name: "/usr/bin/claude")
    sent = []
    monkeypatch.setattr(oneoff, "_run", lambda cmd, text, timeout, call=None: sent.append(cmd) or (code, out, err))
    return sent


def test_claude_only_with_no_tools_and_no_mcp(monkeypatch):
    sent = _claude_says(monkeypatch, 0, json.dumps({"result": '{"ops": []}'}))
    assert oneoff.once("rules", "message") == '{"ops": []}'
    (cmd,) = sent
    assert cmd[0] == "claude" and cmd[cmd.index("--tools") + 1] == ""
    assert "--strict-mcp-config" in cmd and json.loads(cmd[cmd.index("--mcp-config") + 1]) == {"mcpServers": {}}
    assert not hasattr(oneoff, "codex")


@pytest.mark.parametrize("out,err", [
    (json.dumps({"is_error": True, "result": "You've hit your session limit · resets 3pm"}), ""),
    (json.dumps({"is_error": True, "result": "API Error", "api_error_status": 429}), ""),
    ("", "Error: 429 Too Many Requests"),
])
def test_a_limit_is_a_usage_limit(monkeypatch, out, err):
    _claude_says(monkeypatch, 1, out, err)
    with pytest.raises(UsageLimit):
        oneoff.once("rules", "message")


def test_an_error_never_carries_what_was_said(monkeypatch):
    _claude_says(monkeypatch, 1, json.dumps({"is_error": True, "result": "echo: I like tea"}), "stderr: I like tea")
    with pytest.raises(BrainError) as e:
        oneoff.once("rules", "I like tea")
    assert "tea" not in str(e.value)


def _real_oneoff(tmp_path):
    """oneoff as it is, without conftest's stand-in for the call: a copy of the module."""
    spec = importlib.util.spec_from_file_location("auren.brain._oneoff_copy", oneoff.__file__)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.brain_dir = lambda: tmp_path
    return mod


@pytest.mark.parametrize("how", ["cancel", "close"])
def test_a_running_call_is_ended_and_after_close_none_starts(tmp_path, how):
    mod = _real_oneoff(tmp_path)
    got = []

    def call_it():
        try:
            got.append(mod._run(["sleep", "30"], "", 60)[0])     # killed: not 0 (claude() raises on it)
        except BrainError as e:
            got.append(e)
    t = threading.Thread(target=call_it)
    t0 = time.monotonic()
    t.start()
    while not mod._calls and time.monotonic() - t0 < 10:
        time.sleep(0.01)
    getattr(mod, how)()
    t.join(10)
    assert not t.is_alive() and time.monotonic() - t0 < 10 and not mod._calls
    assert got and got[0] != 0
    if how == "close":
        with pytest.raises(BrainError, match="shutting down"):
            mod._run(["true"], "", 5)
    else:
        assert mod._run(["true"], "", 5)[0] == 0


# --- ageing ---------------------------------------------------------------------------------------------

def test_a_fact_unused_for_90_days_leaves_the_core_and_a_search_brings_it_back(st):
    st.save("Old fact about otters", "core")
    st.save("Old but pinned", "core", pinned=True)
    st.save("Used lately", "core")
    age_fact(st, "core.md", "Old fact about otters", saved=ago(200))
    age_fact(st, "core.md", "Old but pinned", saved=ago(200))
    age_fact(st, "core.md", "Used lately", saved=ago(200), used=ago(10))
    assert core.render(st) == "- Old but pinned\n- Used lately"
    old = [f for f in st.facts() if f.text == "Old fact about otters"]
    assert age.stale(old[0]) and old[0] in st.facts()        # still saved, still searchable
    assert "Old fact about otters" in call("memory_search", words="otters")
    assert "- Old fact about otters" in core.render(st)


def test_the_age_is_the_later_of_saved_and_used():
    today = datetime.date(2026, 11, 29)
    assert age.stale(Fact("x", "core.md", {"saved": "2026-08-31"}), today)          # 90 days
    assert not age.stale(Fact("x", "core.md", {"saved": "2026-09-01"}), today)      # 89
    assert age.stale(Fact("x", "core.md", {"saved": "2026-08-31T23:59:59"}), today)  # a time: its day
    assert not age.stale(Fact("x", "core.md", {"saved": "2026-09-01T00:00:01"}), today)
    assert not age.stale(Fact("x", "core.md", {"saved": "2020-01-01", "used": "2026-11-01"}), today)
    assert not age.stale(Fact("x", "core.md", {}), today)                           # no date: kept
    assert not age.stale(Fact("x", "core.md", {"saved": "2020-01-01", "pinned": "1"}), today)


# --- the Memory page ------------------------------------------------------------------------------------

def test_status_with_memory_off_reads_and_makes_nothing():
    memory.switch(False)
    got = page.status(settings.load())
    assert got["enabled"] is False and "facts" not in got
    assert set(got["toggles"]) == set(page.TOGGLES)
    for how in (page.recent, page.core_facts, page.open_folder, lambda: page.pin("abcdef"),
                lambda: page.delete("abcdef")):
        with pytest.raises(page.Refused, match="memory is off"):
            how()
    assert not memory.ROOT.exists()


def test_memory_turned_off_while_a_listing_waited_gets_nothing(st, monkeypatch):
    st.save("Likes tea", "core")
    real = page.reading

    def then_off(root):
        settings.save({"memory.enabled": False})     # turned off while it waited for the lock
        return real(root)
    monkeypatch.setattr(page, "reading", then_off)
    assert "facts" not in page.status(settings.load())
    settings.save({"memory.enabled": True})
    with pytest.raises(page.Refused, match="memory is off"):
        page.recent()
    settings.save({"memory.enabled": True})
    with pytest.raises(page.Refused, match="memory is off"):
        page.core_facts()


def test_status_counts(st):
    st.save("Likes tea", "prefs")
    extract.apply([Op("add", "Works at Acme", "core")], store=st)
    st.save(VALUE, "secrets", "garage")
    got = page.status(settings.load())
    assert (got["enabled"], got["facts"], got["secrets"], got["auto"]) == (True, 2, 1, 1)


def test_recent_lists_automatic_saves_newest_first_and_delete_forgets_one(st):
    st.save("Saved by hand", "prefs")
    extract.apply([Op("add", "Works at Acme", "core")], store=st)
    extract.apply([Op("add", "Likes tea", "prefs")], store=st)
    extract.apply([Op("add", "Is learning Rust", "prefs")], store=st)
    for file, text, when in (("core.md", "Works at Acme", ago(3)), ("prefs.md", "Likes tea", f"{DAY}T09:00:00"),
                             ("prefs.md", "Is learning Rust", DAY)):        # a date alone, as before
        pg = st.read(file)
        next(f for f in pg.facts if f.text == text).fields["auto"] = when
        st.write(pg)
    rows = page.recent()
    assert [r["text"] for r in rows] == ["Likes tea", "Is learning Rust", "Works at Acme"]
    assert page.delete(rows[0]["id"]) == f"deleted {rows[0]['id']}"
    assert [r["text"] for r in page.recent()] == ["Is learning Rust", "Works at Acme"]
    with pytest.raises(page.Refused, match="no saved fact"):
        page.delete(rows[0]["id"])


def test_core_shows_pinned_first_what_is_in_the_prompt_and_what_aged(st):
    st.save("Old fact", "core")
    st.save("New fact", "core")
    st.save("Name is Sam", "core", pinned=True)
    age_fact(st, "core.md", "Old fact", saved=ago(200))
    rows = page.core_facts()
    assert [(r["text"], r["pinned"], r["in_prompt"], r["aged"]) for r in rows] == [
        ("Name is Sam", True, True, False), ("Old fact", False, False, True), ("New fact", False, True, False)]
    old = rows[1]["id"]
    assert page.pin(old) == f"pinned {old}"
    assert {r["text"] for r in page.core_facts() if r["in_prompt"]} == {"Name is Sam", "Old fact", "New fact"}
    assert page.pin(old, False) == f"unpinned {old}"
    assert [r["in_prompt"] for r in page.core_facts() if r["id"] == old] == [False]


def test_open_folder_needs_the_folder(monkeypatch, st):
    with pytest.raises(page.Refused, match="isn't there"):
        page.open_folder()
    st.save("Likes tea", "prefs")
    started = []
    monkeypatch.setattr(page.shutil, "which", lambda name: "/usr/bin/xdg-open")
    monkeypatch.setattr(page.subprocess, "Popen", lambda cmd, **kw: started.append(cmd))
    assert page.open_folder().startswith("opened")
    assert started == [["/usr/bin/xdg-open", str(memory.ROOT)]]


# --- the daemon: history, the socket, when extraction runs ---------------------------------------------

class _Daemon(daemon.Daemon):
    def __init__(self, tmp_path):
        self.settings = settings.load()
        self._memory_seen = memory.state()
        self.loop = None
        self.listening = None
        self.brain = types.SimpleNamespace(starts_fresh=False)


@pytest.fixture
def history(monkeypatch):
    """The daemon writes and reads conftest's temporary history.jsonl."""
    monkeypatch.setattr(daemon, "STATE_DIR", memory.HISTORY_FILE.parent)
    return memory.HISTORY_FILE


def test_history_tags_exchanges_had_with_memory_and_extraction_on(tmp_path, history):
    d = _Daemon(tmp_path)
    gen = d._memory_seen[1]
    d._history({"source": "voice", "transcript": "hi", "reply": "Hello."})
    d._history({"source": "voice", "transcript": "hi", "reply": "(cancelled)"})
    d._history({"source": "forget", "transcript": "", "reply": "(fresh conversation)"})
    d.settings["memory.extract"] = False
    d._history({"source": "voice", "transcript": "extraction off", "reply": "Okay."})
    d.settings["memory.extract"] = True
    d._memory_seen = (False, 0)
    d._history({"source": "voice", "transcript": "off now", "reply": "Okay."})
    lines = [json.loads(x) for x in history.read_text().splitlines()]
    assert [x.get("memory") for x in lines] == [gen, None, None, None, None]
    assert lines[4] == {"source": "voice", "transcript": "off now", "reply": "Okay."}     # as it was


def test_a_line_cut_short_gets_its_newline_first(tmp_path, history):
    history.write_text(record("I like tea", gen=0) + '{"transcript": "half')
    _Daemon(tmp_path)._history({"source": "voice", "transcript": "next", "reply": "Okay."})
    lines = history.read_text().split("\n")
    assert lines[1] == '{"transcript": "half' and json.loads(lines[2])["transcript"] == "next"


def test_the_socket_memory_commands(tmp_path, st):
    saved = st.save("Likes tea", "core")

    async def go():
        d = _Daemon(tmp_path)
        d.loop = asyncio.get_running_loop()
        out = {}
        out["status"] = json.loads(await d.command("memory status"))
        out["core"] = json.loads(await d.command("memory core"))
        out["pin"] = await d.command(f"memory pin {saved.id}")
        out["unpin"] = await d.command(f"memory unpin {saved.id}")
        out["recent"] = json.loads(await d.command("memory recent 5"))
        out["folder"] = await d.command("memory folder")
        out["set"] = await d.command("memory set extract off")
        out["bad set"] = await d.command("memory set volume off")
        out["missing"] = await d.command("memory delete ffffff")
        out["delete"] = await d.command(f"memory delete {saved.id}")
        out["nothing"] = await d.command("memory")
        return d, out
    d, out = asyncio.run(go())
    assert out["status"]["enabled"] is True and out["status"]["facts"] == 1
    assert [r["text"] for r in out["core"]] == ["Likes tea"]
    assert (out["pin"], out["unpin"]) == (f"pinned {saved.id}", f"unpinned {saved.id}")
    assert out["recent"] == [] and out["folder"] == str(memory.ROOT)
    assert out["set"] == "memory.extract off" and d.settings["memory.extract"] is False
    assert settings.load()["memory.extract"] is False
    assert out["bad set"].startswith("usage: memory set")
    assert out["missing"].startswith("error: no saved fact")
    assert out["delete"] == f"deleted {saved.id}" and st.facts() == []
    assert out["nothing"] == daemon.Daemon.MEMORY_USAGE


def test_memory_set_says_when_it_could_not_save(tmp_path, monkeypatch):
    monkeypatch.setattr(daemon, "save_settings", lambda changes: False)

    async def go():
        d = _Daemon(tmp_path)
        d.loop = asyncio.get_running_loop()
        return d, await d.command("memory set extract off")
    d, got = asyncio.run(go())
    assert got.startswith("error:") and d.settings.get("memory.extract", True) is True


def test_what_was_said_while_extraction_was_off_is_never_looked_over(tmp_path, st, history):
    gen = memory.state()[1]
    write_history(record("said before it was off", gen=gen))

    async def go():
        d = _Daemon(tmp_path)
        d.loop = asyncio.get_running_loop()
        await d.command("memory set extract off")
        d._history({"source": "voice", "transcript": "said while off", "reply": "Okay."})
        await d.command("memory set extract on")
    asyncio.run(go())
    calls = []
    extract.run(ask=answering(calls=calls), history=history)
    assert calls == [] and extract.load_checkpoint(st, history) == history.stat().st_size


def _no_rounds(monkeypatch):
    rounds = []
    monkeypatch.setattr(extract, "run", lambda brain=None, ask=None, history=None, upto=None:
                        rounds.append(upto) or 0)
    return rounds


def test_the_idle_wait_runs_extraction_only_when_nothing_else_does(tmp_path, monkeypatch):
    rounds = _no_rounds(monkeypatch)

    async def go():
        d = _Daemon(tmp_path)
        d.busy = asyncio.Lock()
        loop = asyncio.get_running_loop()
        d.loop = loop
        later = []
        monkeypatch.setattr(loop, "call_later", lambda delay, fn: later.append((delay, fn)) or
                            types.SimpleNamespace(cancel=lambda: None))
        d._extract_later()
        assert [delay for delay, _ in later] == [daemon.EXTRACT_IDLE]
        async with d.busy:                       # an answer is going when the wait runs out
            later[-1][1]()
        assert len(later) == 2 and d._extracting is None
        d.listening = object()                   # someone is talking
        later[-1][1]()
        assert len(later) == 3 and d._extracting is None
        d.listening = None
        later[-1][1]()
        await d._extracting
    asyncio.run(go())
    assert rounds == [None]


class _FullBrain(_Brain):
    starts_fresh = True


@pytest.mark.parametrize("how", ["start fresh", "talk-fresh", "full"])
def test_a_fresh_conversation_looks_over_what_the_old_one_said(tmp_path, monkeypatch, history, how):
    """The real paths: "start fresh" (forget()), the talk-fresh key (_forget_quietly), and Claude's
    conversation filling up (the brain says it starts fresh): each reads history.jsonl as it was then."""
    rounds = _no_rounds(monkeypatch)
    history.write_text(record("I like tea", gen=memory.state()[1]))
    size = history.stat().st_size

    async def go():
        d = _Harness(tmp_path)
        d.busy = daemon.Busy(d._between)
        d.loop = asyncio.get_running_loop()
        d.tools.set_level("ask")
        if how == "full":
            d.brain = _FullBrain()
            await d.respond("hello", source="voice")
        elif how == "talk-fresh":
            await d._forget_quietly()
        else:
            await d.respond(how, source="voice")
        await settle()
        return d
    d = asyncio.run(go())
    assert rounds == [size]
    assert (d.brain.forgot == 1) if how != "full" else d.brain.asked == ["hello"]


def test_a_wipe_is_asked_while_something_waits_to_be_looked_over(tmp_path, history):
    from test_memory import run
    write_history(record("I like tea", gen=memory.state()[1]))
    d = run(tmp_path, "erase your memory")
    assert d._wipe_pending is not None
    history.unlink()
    d = run(tmp_path, "erase your memory")
    assert d.said == ["There's nothing in my memory to wipe."]


def test_a_wipe_cancels_what_waits_and_runs(tmp_path, monkeypatch, history):
    from test_memory import session
    write_history(record("I like tea", gen=memory.state()[1]))
    cancelled = []
    monkeypatch.setattr(oneoff, "cancel", lambda: cancelled.append(1))

    async def steps(d):
        d._extract_timer = types.SimpleNamespace(cancel=lambda: cancelled.append("timer"))
        d._extracting = asyncio.get_running_loop().create_future()      # a round running
        await d.respond("wipe your memory", source="voice")
        await d.respond("yes", source="voice")
        d._extracting.set_result(None)
    d = session(tmp_path, steps)
    assert cancelled == ["timer", 1] and d._extract_timer is None
    calls = []
    extract.run(ask=answering(calls=calls), history=history)
    assert calls == []                           # a new generation: what was said before isn't read


def test_shutting_down_ends_the_call_and_waits_for_the_round(tmp_path, monkeypatch):
    monkeypatch.setattr(oneoff, "_closed", threading.Event())
    ended = []
    running = oneoff.Call()
    running.stop = lambda: ended.append("stopped")      # a call running now (extraction's or a briefing's)
    monkeypatch.setattr(oneoff, "_calls", {running})
    monkeypatch.setattr(extract, "wait", lambda timeout: ended.append(timeout) or True)

    async def go():
        d = _Daemon(tmp_path)
        d._extract_timer = types.SimpleNamespace(cancel=lambda: ended.append("timer"))
        await d._shut_extraction()
    asyncio.run(go())
    assert ended == ["timer", "stopped", 5.0] and oneoff.closed()


def test_with_memory_off_no_extraction_starts(tmp_path, monkeypatch):
    memory.switch(False)
    rounds = _no_rounds(monkeypatch)

    async def go():
        d = _Daemon(tmp_path)
        d.loop = asyncio.get_running_loop()
        d._extract_now()
        await asyncio.sleep(0)
        return d
    d = asyncio.run(go())
    assert rounds == [] and d._extracting is None
    assert not memory.ROOT.exists()
