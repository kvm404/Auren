"""Memory (decision 0004): the files, the index, the core, the tools, and the daemon's switch and wipe.
Everything here runs in a temporary folder (conftest's _own_memory); nothing waits on time or threads."""

import asyncio
import datetime
import fcntl
import json
import logging
import os
import re
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import pytest

from auren import config, ctl, daemon, live, memory, settings, tools
from auren.brain import prompt
from auren.memory import cli as memory_cli
from auren.memory import core, guard, index, store
from auren.memory.store import LOCKFILE, SECRETS, Store, beside, named, parse_line
from auren.safety import TOKEN_TTL
from auren.tools import Runtime

SESSION = daemon.SESSION


DAY = "2026-11-29"


@pytest.fixture(autouse=True)
def _one_day(monkeypatch):
    """The date facts are saved and used on doesn't change in the middle of a test (at midnight)."""
    from auren.memory import store
    monkeypatch.setattr(store, "today", lambda: DAY)


def today():
    return DAY


def mode(path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


@pytest.fixture
def st():
    return memory.open_store()


def call(tool, **args):
    return Runtime(memory.ROOT.parent / "tools.sock").call("daemon", tool, args)[0]


def remembered() -> list[str]:
    """What is in the memory folder (its lock, tombstones and generation are next to it)."""
    if not memory.ROOT.exists():
        return []
    return sorted(str(p.relative_to(memory.ROOT)) for p in memory.ROOT.rglob("*"))


# --- the files ----------------------------------------------------------------------------------------

def test_a_fact_is_a_list_item_with_its_fields_in_a_comment(st):
    f = st.save("Uses Zen for work", "prefs")
    assert (memory.ROOT / "prefs.md").read_text() == (
        f"# Preferences\n\n- Uses Zen for work <!-- id={f.id} saved={today()} -->\n")
    assert len(f.id) == 12 and int(f.id, 16) >= 0              # 48 bits, as Store.save gives them
    again = parse_line(f.line(), "prefs.md")
    assert (again.text, again.id, again.fields) == (f.text, f.id, f.fields)


def test_saves_go_to_their_files_and_come_back(st):
    st.save("Name is Sam", "core", pinned=True)
    st.save("Mira is the sister", "people", "Mira")
    st.save("Moves billing to Postgres 17", "projects", "Billing migration")
    st.save("Call the landlord", "loops")
    st.save("hunter22", "secrets", "router")
    assert st.files() == ["core.md", "loops.md", "people/mira.md", "projects/billing-migration.md"]
    assert [f.text for f in st.facts()] == ["Name is Sam", "Call the landlord", "Mira is the sister",
                                            "Moves billing to Postgres 17"]
    assert st.facts(["core.md"])[0].pinned
    assert (memory.ROOT / "people/mira.md").read_text().startswith("# Mira\n")
    assert st.secret("router").value == "hunter22" and st.secret_names() == ["router"]
    assert st.count() == 5


def test_the_same_fact_twice_is_kept_once(st):
    a = st.save("Likes tea", "prefs")
    b = st.save("  likes   TEA ", "prefs")
    assert a.id == b.id and len(st.facts()) == 1


def test_text_is_one_line_and_cant_hide_its_id(st):
    f = st.save("Likes\ntea <!-- id=000000 pinned --> a lot", "prefs")
    back = st.facts(["prefs.md"])[0]
    assert back.id == f.id and not back.pinned and "\n" not in back.text and "<!--" not in back.text
    s = st.save("x", "secrets", "router: admin")
    assert s.name == "router admin" and st.secret("router admin").value == "x"


def test_bad_places_and_empty_text_are_refused(st):
    for args in (("x", "diary"), ("", "core"), ("x", "people"), ("x", "secrets")):
        with pytest.raises(ValueError):
            st.save(*args)
    assert not memory.ROOT.exists()


def test_hand_written_lines_are_kept_and_hand_written_items_are_facts(st):
    memory.ROOT.mkdir(mode=0o700)
    (memory.ROOT / "prefs.md").write_text("# Prefs\n\nSome prose I wrote.\n\n- Runs on Saturdays\n")
    hand = st.facts()[0]
    assert hand.text == "Runs on Saturdays" and hand.id == st.facts()[0].id      # its id comes from its text
    st.save("Likes tea", "prefs")
    text = (memory.ROOT / "prefs.md").read_text()
    assert text.startswith("# Prefs\n\nSome prose I wrote.\n\n- Runs on Saturdays <!-- id=" + hand.id)
    assert st.find(hand.id)[0].text == "Runs on Saturdays"


def test_files_are_private_and_secrets_md_is_0600(st):
    st.save("Name is Sam")
    st.save("hunter22", "secrets", "router")
    st.save("Mira is the sister", "people", "Mira")
    assert mode(memory.ROOT) == 0o700 and mode(memory.ROOT / "people") == 0o700
    assert mode(memory.ROOT / SECRETS) == 0o600
    assert mode(memory.ROOT / "core.md") == 0o600 and mode(memory.ROOT / "people/mira.md") == 0o600


def test_a_write_that_fails_leaves_the_old_file_and_no_temporary_one(st, monkeypatch):
    st.save("Name is Sam")
    before = (memory.ROOT / "core.md").read_text()

    def broken(src, dst):
        raise OSError("disk full")
    monkeypatch.setattr(os, "replace", broken)
    with pytest.raises(OSError):
        st.save("Likes tea")
    assert (memory.ROOT / "core.md").read_text() == before
    assert sorted(p.name for p in memory.ROOT.iterdir()) == ["core.md"]


def test_forget_pin_touch_close_and_replace(st):
    tea = st.save("Likes tea", "prefs")
    mira = st.save("Mira is the sister", "people", "Mira")
    pinned = st.pin(tea)
    assert pinned.file == "core.md" and pinned.id == tea.id and pinned.pinned
    assert [f.id for f in st.facts(["prefs.md"])] == []
    assert not st.pin(pinned, False).pinned and st.facts(["core.md"])[0].file == "core.md"
    st.touch(st.facts(["core.md"]))
    assert st.facts(["core.md"])[0].fields["used"] == today()
    loop = st.save("Call the landlord", "loops")
    st.close(loop)
    assert st.facts(["loops.md"]) == [] and st.facts(["loops.md"], inactive=True)[0].fields["closed"] == today()
    new = st.replace(st.save("Edits in VS Code", "prefs"), "Edits in Neovim")
    assert [f.text for f in st.facts(["prefs.md"])] == ["Edits in Neovim"]
    assert st.facts(["prefs.md"], inactive=True)[0].fields["replaced"] == new.id
    st.remove(mira)
    assert not (memory.ROOT / "people/mira.md").exists()       # nothing left about her: the file goes
    with pytest.raises(ValueError):
        st.remove(mira)
    with pytest.raises(ValueError):
        st.pin(st.save("x", "secrets", "router"))


def test_find_by_id_or_by_all_the_words(st):
    a = st.save("Uses Zen for work", "prefs")
    st.save("Uses Chrome for banking", "prefs")
    st.save("x", "secrets", "router")
    assert st.find(a.id) == [a] and len(st.find("uses")) == 2 and st.find("zen work")[0].id == a.id
    assert st.find("router") == [] and st.find("router", secrets=True)[0].secret


def test_wipe_deletes_what_is_remembered_and_keeps_the_tombstones(st):
    st.save("Name is Sam")
    st.save("Mira is the sister", "people", "Mira")
    st.save("hunter22", "secrets", "router")
    memory.open_index().search("Sam")
    tombstones = st.tombstones_file.read_text()
    assert st.wipe() and not memory.ROOT.exists() and not st.wipe()          # the folder goes, index and all
    assert st.tombstones_file == beside(memory.ROOT, guard.TOMBSTONES) and st.tombstones_file.name == "memory.tombstones"
    assert st.tombstones_file.read_text() == tombstones and "hunter22" not in tombstones
    assert not Store(memory.ROOT.parent / "never-made").wipe()


# --- secrets, exactly as they were given -----------------------------------------------------------------

@pytest.mark.parametrize("value", ["two  spaces", " edges ", "a<!--b-->c", "pässwörd 🔑", "line\u2028sep",
                                   'quote " and \\ back', "new\nline", "-->", '"already quoted"', "x:y: z"])
def test_a_secret_comes_back_exactly_as_it_was_saved(st, value):
    st.save(value, "secrets", "router")
    assert st.secret("router").value == value
    assert call("memory_secret", name="router") == value
    text = (memory.ROOT / SECRETS).read_text()
    assert text.count("\n") == 3 and "<!--" not in text.split("\n")[2].split(" <!-- id=")[0]
    assert st.facts([SECRETS])[0].id                      # its id is still read back
    assert text.isascii()


def test_a_secret_written_by_hand_is_read_as_it_is(st):
    memory.ROOT.mkdir(mode=0o700)
    (memory.ROOT / SECRETS).write_text("# Secrets\n\n- wifi: purple otter 42\n- bank: \"in quotes\"\n")
    assert st.secret("wifi").value == "purple otter 42" and st.secret("bank").value == "in quotes"


def test_only_an_empty_secret_is_refused(st):
    for value in ("", "   "):
        with pytest.raises(ValueError):
            st.save(value, "secrets", "router")


# --- the index ----------------------------------------------------------------------------------------

def history(*records):
    with memory.HISTORY_FILE.open("a") as f:
        for at, said, reply, used in records:
            f.write(json.dumps({"at": at, "source": "voice", "transcript": said, "reply": reply, "tools": used}) + "\n")


def test_search_finds_facts_and_past_exchanges(st):
    st.save("Mira is the sister", "people", "Mira")
    history((1764000000.5, "which pizza place was it", "Forno Rosso.", []))
    hits = memory.open_index().search("pizza sister")
    assert [(h.kind, h.text) for h in hits] == [("fact", "Mira is the sister"),
                                                ("exchange", "You said: which pizza place was it\nAuren: Forno Rosso.")]
    assert hits[1].at == index.day(1764000000.5) and hits[0].file == "people/mira.md"
    assert mode(memory.ROOT / index.NAME) == 0o600


def test_secrets_are_never_indexed_or_returned(st):
    st.save("purple-otter-42", "secrets", "wifi")
    history((1.0, "what's the wifi password", "Here.", []),
            (2.0, "fill in the wifi page", "Done.", ["memory_secret"]),
            (3.0, "connect me", "The key is purple-otter-42.", []),
            (4.0, "my access key is xyz", "Got it.", ["memory_save"]))
    ix = memory.open_index()
    assert ix.search("wifi password purple otter key connect access", facts=50, exchanges=50) == []
    with sqlite3.connect(memory.ROOT / index.NAME) as db:
        bodies = " ".join(r[0] for r in db.execute("SELECT body FROM docs"))
    assert "purple" not in bodies and "wifi" not in bodies


def test_the_index_follows_the_files_and_the_history(st):
    ix = memory.open_index()
    assert ix.search("tea") == []
    st.save("Likes tea", "prefs")
    assert [h.text for h in ix.search("tea")] == ["Likes tea"]
    (memory.ROOT / "prefs.md").write_text("# Prefs\n\n- Likes green tea a lot\n")   # an edit by hand
    assert [h.text for h in ix.search("tea")] == ["Likes green tea a lot"]
    history((1.0, "what about the gym", "Mondays.", []))
    with memory.HISTORY_FILE.open("a") as f:
        f.write('{"at": 2.0, "transcript": "gym again')              # still being written: not read yet
    assert len(ix.search("gym")) == 1
    with memory.HISTORY_FILE.open("a") as f:
        f.write('", "reply": "Fridays."}\n')
    assert len(ix.search("gym")) == 2
    memory.HISTORY_FILE.write_text("")                              # replaced by a shorter one
    assert ix.search("gym") == []


def test_the_history_offset_is_read_under_the_write_lock(st, monkeypatch):
    """Two searches at once (tools run in threads; `auren memory` is another process) mustn't both read the
    same offset and add the same lines twice: when it is read, nobody else can write. Checked directly,
    not by racing threads."""
    st.save("Likes tea")
    memory.open_index().search("tea")
    history((1.0, "gym question", "Mondays.", []))
    seen = []
    real = index.Index._meta

    def meta(db, key):
        if key == "history":
            other = sqlite3.connect(memory.ROOT / index.NAME, timeout=0)
            try:
                other.execute("BEGIN IMMEDIATE")
                seen.append("free")
            except sqlite3.OperationalError:
                seen.append("locked")
            finally:
                other.close()
        return real(db, key)
    monkeypatch.setattr(index.Index, "_meta", staticmethod(meta))
    assert len(memory.open_index().search("gym")) == 1
    assert seen == ["locked"]


def test_a_corrupt_index_is_built_again(st, caplog):
    st.save("Likes tea", "prefs")
    memory.open_index().search("tea")
    (memory.ROOT / index.NAME).write_bytes(b"this is not a database" * 100)
    assert [h.text for h in memory.open_index().search("tea")] == ["Likes tea"]
    assert "building it again" in caplog.text


def test_an_index_from_another_version_is_built_again(st):
    """An index made by another version is emptied: a row it holds is never returned, even when what it
    says of the files and the history is as they are now (nothing else would make it read them again)."""
    st.save("Likes tea", "prefs")
    memory.open_index().search("tea")
    with sqlite3.connect(memory.ROOT / index.NAME) as db:
        db.execute("UPDATE meta SET value = '0' WHERE key = 'version'")
        db.execute("INSERT INTO docs (body, kind, ref, at, shown) VALUES ('stale tea', 'fact', 'prefs.md#000000', '',"
                   " 'Stale tea')")
    assert [h.text for h in memory.open_index().search("tea")] == ["Likes tea"]
    with sqlite3.connect(memory.ROOT / index.NAME) as db:
        assert db.execute("SELECT value FROM meta WHERE key = 'version'").fetchone() == (index.VERSION,)


def test_a_busy_index_is_kept_and_the_search_says_so(st, monkeypatch):
    """Another search writing the index (here: a transaction held open) isn't corruption: the index stays."""
    st.save("Likes tea", "prefs")
    memory.open_index().search("tea")
    monkeypatch.setattr(index, "BUSY", 0)                 # don't wait for the other one
    other = sqlite3.connect(memory.ROOT / index.NAME)
    other.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            memory.open_index().search("tea")
        assert call("memory_search", words="tea") == "error: memory is busy just now: try again in a moment"
        assert (memory.ROOT / index.NAME).exists()
        assert other.execute("SELECT count(*) FROM docs").fetchone()[0] == 1     # still the same database
    finally:
        other.rollback()
        other.close()
    assert [h.text for h in memory.open_index().search("tea")] == ["Likes tea"]


def test_what_counts_as_a_corrupt_index():
    assert index.corrupt(sqlite3.DatabaseError("file is not a database"))
    assert index.corrupt(sqlite3.OperationalError("no such table: docs"))
    assert not index.corrupt(sqlite3.OperationalError("database is locked"))
    assert not index.corrupt(sqlite3.OperationalError("database table is locked: docs"))
    assert not index.corrupt(sqlite3.OperationalError("disk I/O error"))


@pytest.mark.parametrize("said", ["remember my door PIN is 739", "my pin is four four", "the key is purple",
                                  "my passcode is 1234", "the gate code is 4321", "use code 99812 to log in",
                                  "the 2FA codes are in the drawer", "my CVV is on the back", "the passphrase is long",
                                  "write down the seed phrase", "my login credentials are in the note"])
def test_a_secret_said_keeps_the_exchange_out(said):
    assert index.exchange({"transcript": said, "reply": "Got it."}) is None
    assert index.exchange({"transcript": "okay", "reply": said}) is None


@pytest.mark.parametrize("said", ["what's the weather", "the keyboard shortcut for copy", "the key binding for this",
                                  "write the code for the parser", "what pinned tabs do I have"])
def test_an_ordinary_exchange_is_kept(said):
    assert index.exchange({"transcript": said, "reply": "Sure."}) == f"You said: {said}\nAuren: Sure."


def test_a_secret_forgotten_or_changed_stays_out_of_search(st):
    """Its value is kept as a hash (.tombstones) when it's saved: what was said with it stays out of search
    after it's changed or forgotten, even with no search in between."""
    history((1.0, "the router sticker said purple-otter-42", "Noted.", []),
            (2.0, "the router sticker is blue", "Noted.", []),
            (3.0, "the router sticker now says green-heron-7", "Noted.", []))
    st.save("purple-otter-42", "secrets", "wifi")
    st.save("green-heron-7", "secrets", "wifi")             # changed: the old value is gone from secrets.md
    assert "purple" not in (memory.ROOT / SECRETS).read_text()
    ix = memory.open_index()
    blue = ["You said: the router sticker is blue\nAuren: Noted."]
    assert [h.text for h in ix.search("router sticker")] == blue
    assert [h.at for h in ix.search("router sticker")] == [index.day(2.0)]
    st.remove(st.secret("wifi"))                             # and forgotten
    assert "heron" not in (memory.ROOT / SECRETS).read_text()
    assert [h.text for h in ix.search("router sticker")] == blue
    buried = st.tombstones_file.read_text()
    assert "purple" not in buried and "heron" not in buried and mode(st.tombstones_file) == 0o600
    lines = buried.splitlines()
    assert lines[0].startswith("salt ") and sorted(line.split()[1] for line in lines[1:]) == ["3", "3", "=1", "=1"]


def test_a_secret_written_by_hand_is_buried_too(st):
    memory.ROOT.mkdir(mode=0o700)
    (memory.ROOT / SECRETS).write_text("# Secrets\n\n- bank: blue-falcon-9\n")
    history((1.0, "the bank one is blue-falcon-9", "Okay.", []))
    assert memory.open_index().search("bank falcon") == []
    (memory.ROOT / SECRETS).unlink()                         # removed by hand
    assert memory.open_index().search("bank falcon") == []


def test_a_short_secret_matches_inside_words_while_its_saved(st):
    """A secret now saved is found anywhere, inside a longer word too; once forgotten, only its hash is
    kept, which is found as whole words."""
    st.save("739", "secrets", "door")
    history((1.0, "bus 739 is late", "Sorry.", []), (2.0, "bus 7390 is late", "Sorry.", []),
            (3.0, "the bus was (739).", "Sorry.", []), (4.0, "bus 739000 is late", "Sorry.", []))
    assert memory.open_index().search("bus late was") == []
    with sqlite3.connect(memory.ROOT / index.NAME) as db:           # not indexed, not only not returned
        assert [r[0] for r in db.execute("SELECT body FROM docs WHERE kind = 'exchange'")] == []
    st.remove(st.secret("door"))           # buried: a piece with up to two characters more on it stays out
    assert [h.text for h in memory.open_index().search("bus late was")] == ["You said: bus 739000 is late\nAuren: Sorry."]


def test_the_guard():
    g = guard.Guard(["739", "hunter-two", "correct horse"])
    assert g.holds("code: 739!") and g.holds("it's \"739\".") and g.holds("7390") and not g.holds("17 39")
    assert g.holds("xxhunter-twoxx") and g.holds("Correct   HORSE") and g.holds("a correct  horse b")
    assert g.holds(named("projects/hunter-two.md")) and g.holds(named("people/sam-739.md"))
    assert g.holds(named("people/sam-7390.md")) and g.holds(named("projects/correct-horse.md"))
    assert g.holds("entry=739") and g.holds("739/740") and g.holds("a_739_b") and g.holds("a739")
    buried = guard.Guard([], b"salt", {1: {guard.digest(b"salt", ("739",))},
                                       2: {guard.digest(b"salt", ("a", "b"))}})
    assert buried and buried.holds("door 739.") and buried.holds("x a b y") and not buried.holds("7390 ab")
    assert buried.holds("entry=739") and buried.holds("739/740") and buried.holds("x a-b y")
    assert buried.holds(named("people/739.md")) and not guard.Guard()
    assert named("core.md") == "" and named("people/purple-otter.md") == "purple-otter"


def test_a_secret_with_no_letter_or_digit_is_guarded_and_buried(st):
    st.save("!@#", "secrets", "alarm")
    g = st.guard()
    assert g.holds("the sticker is !@#") and g.holds("x!@#y") and not g.holds("the sticker is !@")
    st.remove(st.secret("alarm"))
    buried = st.guard()
    assert buried.holds("the sticker is !@#.") and buried.holds("it was `!@#`") and not buried.holds("!@")
    assert "!@#" not in st.tombstones_file.read_text()


def test_a_secret_is_found_in_its_file_name_form(st):
    """"Café Door" is caf-door as a file's name (store.slug)."""
    st.save("Café Door", "secrets", "gate")
    assert st.guard().holds(named("projects/caf-door.md"))
    st.remove(st.secret("gate"))
    assert st.guard().holds(named("projects/caf-door.md")) and st.guard().holds("the café door one")


def test_a_forgotten_secret_inside_a_longer_word_is_a_known_gap(st):
    """Documented in docs/privacy.md: a hash can't be looked for inside a word."""
    st.save("purple-otter-42", "secrets", "wifi")
    assert st.guard().holds("xxxpurple-otter-42xxx")
    st.remove(st.secret("wifi"))
    assert st.guard().holds("it was purple-otter-42.") and st.guard().holds("xxpurple-otter-42xx")
    assert not st.guard().holds("xxxpurple-otter-42xxx")


def test_an_old_tombstones_file_in_the_folder_is_never_read(st):
    st.save("Likes tea")
    old = memory.ROOT / ".tombstones"
    old.write_text("salt 00\n" + guard.digest(bytes.fromhex("00"), ("tea",)) + " 1\n")
    assert not st.guard().holds("tea") and st.tombstones_file != old
    assert st.tombstones_file.parent == memory.ROOT.parent


def test_the_index_on_disk_holds_no_secret(st):
    st.save("purple-otter-42", "secrets", "wifi")
    st.save("Wifi is purple-otter-42", "prefs")
    st.save("Likes tea")
    history((1.0, "the router says purple-otter-42", "Noted.", []), (2.0, "tea please", "Sure.", []))
    assert memory.open_index().search("tea wifi router purple otter")
    with sqlite3.connect(memory.ROOT / index.NAME) as db:
        rows = [" ".join(map(str, r)) for t in ("docs", "meta") for r in db.execute(f"SELECT * FROM {t}")]
    assert rows and not any("purple" in r.lower() or "prefs" in r for r in rows if "Likes tea" not in r)
    assert not any("otter" in r.lower() for r in rows)


def test_implicit_ids_are_48_bits(st):
    memory.ROOT.mkdir(mode=0o700)
    (memory.ROOT / "prefs.md").write_text("- Likes tea\n")
    f = st.facts(["prefs.md"])[0]
    assert len(f.id) == 12 and int(f.id, 16) >= 0
    saved = st.save("Likes jam", "prefs")                               # and those Store.save gives
    assert len(saved.id) == 12 and int(saved.id, 16) >= 0 and saved.id != f.id


def test_an_id_copied_by_hand_asks_which_one(st):
    memory.ROOT.mkdir(mode=0o700)
    (memory.ROOT / "prefs.md").write_text("- Likes tea <!-- id=aaaaaa -->\n- Likes coffee <!-- id=aaaaaa -->\n")
    for tool in ("memory_forget", "memory_pin"):
        out = call(tool, what="aaaaaa")
        assert out.startswith("several match") and "Likes tea" in out and "Likes coffee" in out
    assert sorted(f.text for f in st.facts(["prefs.md"])) == ["Likes coffee", "Likes tea"]
    assert not any("pinned" in f.fields for f in st.facts(["prefs.md"]))


def test_two_secrets_with_the_same_id_are_both_guarded(st):
    memory.ROOT.mkdir(mode=0o700)
    (memory.ROOT / SECRETS).write_text("# Secrets\n\n- wifi: blue-falcon-9 <!-- id=bbbbbb -->\n"
                                       "- bank: green-heron-7 <!-- id=bbbbbb -->\n")
    g = st.guard()
    assert g.holds("it was blue-falcon-9") and g.holds("it was green-heron-7")
    assert call("memory_forget", what="bbbbbb").startswith("several match")
    assert st.guard().holds("green-heron-7") and st.guard().holds("blue-falcon-9")


LONG = "q7" * 31                                                        # 62 characters: its file has 60


@pytest.mark.parametrize("forgotten", [False, True], ids=["current", "forgotten"])
def test_a_long_secret_is_found_in_its_cut_file_name(st, forgotten):
    """A project named with a 62-character secret is saved as a 60-character file name (store.slug): the
    guard finds that too, the secret saved or forgotten, so the name is neither said back nor searched."""
    st.save(LONG, "secrets", "vault")
    if forgotten:
        st.remove(st.secret("vault"))
    assert call("memory_save", text="Ships on Friday", where="projects", name=LONG) == "saved"
    (file,) = st.files()
    assert file == f"projects/{LONG[:60]}.md" and st.guard().holds(named(file))
    assert call("memory_search", words="ships friday") == "nothing found"


def test_copied_ids_with_the_same_words_are_two_facts_and_a_handle_picks_one(st):
    """Two lines under one id whose texts differ only in punctuation are two facts: both secrets are
    guarded, and a forget or pin by that id lists handles that tell them apart, which a retry takes."""
    memory.ROOT.mkdir(mode=0o700)
    (memory.ROOT / SECRETS).write_text("# Secrets\n\n- wifi: !@# <!-- id=cccccc -->\n- wifi: $%^ <!-- id=cccccc -->\n")
    (memory.ROOT / "prefs.md").write_text("- Likes tea! <!-- id=aaaaaa -->\n- Likes tea? <!-- id=aaaaaa -->\n")
    g = st.guard()
    assert g.holds("it was !@#") and g.holds("it was $%^")
    out = call("memory_forget", what="cccccc")
    assert out.startswith("several match")
    handles = re.findall(r"^\[(\S+)\]", out, re.M)
    assert len(set(handles)) == 2 and all(h.startswith("cccccc.") for h in handles)
    assert call("memory_forget", what=handles[0]) == "forgot the secret 'wifi'"
    left = st.facts([SECRETS])
    assert len(left) == 1 and st.guard().holds("it was !@#") and st.guard().holds("it was $%^")
    out = call("memory_pin", what="aaaaaa")
    handles = re.findall(r"^\[(\S+)\]", out, re.M)
    assert out.startswith("several match") and len(set(handles)) == 2
    assert call("memory_pin", what=handles[1]) == "pinned [aaaaaa]"
    pinned = [f.text for f in st.facts() if f.pinned]
    assert pinned == ["Likes tea?"] and sorted(f.text for f in st.facts()) == ["Likes tea!", "Likes tea?"]


def test_a_search_marks_the_fact_it_found_not_another_with_its_id(st):
    memory.ROOT.mkdir(mode=0o700)
    (memory.ROOT / "prefs.md").write_text("- Likes tea <!-- id=dddddd -->\n")
    (memory.ROOT / "loops.md").write_text("- Call the plumber <!-- id=dddddd -->\n")
    assert "Call the plumber" in call("memory_search", words="plumber")
    assert st.facts(["loops.md"])[0].fields.get("used") == today()
    assert "used" not in st.facts(["prefs.md"])[0].fields


def test_an_index_that_held_a_secret_before_it_was_one_keeps_no_trace_of_it(st):
    """An exchange indexed before its value was saved as a secret: the next search takes it out, and the
    database file (deleted pages, FTS5's own index included) no longer holds it."""
    st.save("Likes tea")
    history((1.0, "the router says zebrawombat", "Noted.", []), (2.0, "tea please", "Sure.", []))
    assert memory.open_index().search("zebrawombat")                     # in the index, on disk
    assert b"zebrawombat" in (memory.ROOT / index.NAME).read_bytes()
    st.save("zebrawombat", "secrets", "router")
    assert not memory.open_index().search("zebrawombat router")
    on_disk = b"".join(p.read_bytes() for p in memory.ROOT.glob(index.NAME + "*"))
    assert b"zebrawombat" not in on_disk


def test_an_index_from_before_secure_delete_is_rebuilt_without_old_pages(st):
    st.save("Likes tea")
    history((1.0, "the code word is zebrawombat", "Noted.", []))
    memory.open_index().search("tea")
    with sqlite3.connect(memory.ROOT / index.NAME) as db:                # as version 2 left it
        db.execute("UPDATE meta SET value = '2' WHERE key = 'version'")
        db.execute("PRAGMA secure_delete = OFF")
    st.save("zebrawombat", "secrets", "word")
    memory.open_index().search("tea")
    on_disk = b"".join(p.read_bytes() for p in memory.ROOT.glob(index.NAME + "*"))
    assert b"zebrawombat" not in on_disk


def test_a_fact_that_holds_a_secret_is_never_shown(st):
    """Copied into a fact by hand, or used as a project's name, a secret's value stays out of the core, the
    index, search and the listings."""
    st.save("Purple-Otter-42", "secrets", "wifi")
    st.save("Wifi is Purple-Otter-42", "core")
    st.save("Name is Sam", "core")
    st.save("Ships on Friday", "projects", "Purple Otter 42")
    st.save("Ships on Monday", "projects", "Billing")
    assert core.render(st) == "- Name is Sam"
    assert "Otter" not in prompt.memory_block()
    hits = memory.open_index().search("wifi purple otter ships friday monday sam", facts=50, exchanges=50)
    assert sorted(h.text for h in hits) == ["Name is Sam", "Ships on Monday"]
    with sqlite3.connect(memory.ROOT / index.NAME) as db:
        bodies = " ".join(r[0] for r in db.execute("SELECT body FROM docs")).lower()
    assert "otter" not in bodies and "friday" not in bodies
    found = call("memory_search", words="ships friday otter purple")
    assert "otter" not in found.lower()
    listed = call("memory_forget", what="otter")
    assert "otter" not in listed.lower().replace("(it holds a secret: not shown)", "")


def test_queries_drop_stop_words_and_quote_the_rest():
    assert index.query("what's my sister's name?") == '"sister" OR "name"'
    assert index.query('the "AND" OR NOT') == '"not"'
    assert index.query("the") == '"the"' and index.query("!!") == ""


# --- the core -----------------------------------------------------------------------------------------

def test_the_core_has_pinned_facts_first_then_the_latest(st):
    st.save("Old fact", "core")
    st.save("Name is Sam", "core", pinned=True)
    page = st.read("core.md")
    page.facts[0].fields["saved"] = (datetime.date.today() - datetime.timedelta(days=30)).isoformat()   # older, not aged out
    st.write(page)
    st.save("New fact", "core")
    assert core.render(st) == "- Name is Sam\n- New fact\n- Old fact"


def test_the_core_stays_within_its_budget(st):
    st.save("Pinned and short", "core", pinned=True)
    st.save("A pinned fact far too long to fit " + "x" * 400, "core", pinned=True)
    for i in range(50):
        st.save(f"Fact number {i} with a few words", "core")
    picked = core.picked(st, budget=60)
    assert picked[0].text == "Pinned and short" and all("far too long" not in f.text for f in picked)
    assert core.tokens("".join(f"- {f.text}\n" for f in picked)) <= 60
    assert len(picked) > 3
    assert core.tokens(core.render(st)) <= core.BUDGET


def test_the_core_goes_with_each_message_as_it_is_then(st):
    """Not in the system prompt (a warm Claude keeps that): a fact forgotten is gone from the next message."""
    st.save("Name is Sam", "core")
    assert "Name is Sam" not in prompt.system_prompt("context") and prompt.MEMORY in prompt.system_prompt("context")
    message = prompt.user_message("hi", "live")
    assert message.startswith("<snapshot>\nlive\n</snapshot>\n\n<memory>\n- Name is Sam\n</memory>")
    st.remove(st.facts()[0])
    assert "<memory>\n- Nothing saved yet.\n</memory>" in prompt.user_message("hi", "live")
    memory.set_enabled(False)
    assert "<memory>" not in prompt.user_message("hi", "live") and prompt.MEMORY not in prompt.system_prompt("c")


# --- what is said ---------------------------------------------------------------------------------------

TOGGLE_ON = ["turn on your memory", "Turn your memory back on.", "switch the memory on", "memory on",
             "okay auren, turn your memory on please", "turn back on your memory"]
TOGGLE_OFF = ["turn off your memory", "Turn your memory off!", "switch off the memory", "Memory off.",
              "hey auren please turn off your memory"]
WIPE_SAID = ["wipe your memory", "Erase all of your memory.", "delete your memory about me", "please wipe the memory",
             "auren, erase your memory of me"]
FRESH = ["start fresh", "new conversation", "forget everything", "reset the conversation", "clear your memory"]
NONE_OF_THEM = ["what's in your memory", "turn off the lights", "the memory of the trip",
                "remember to turn off your memory tomorrow", "wipe the table", "memory leak on the server",
                "Memory off?", '"memory off"', "'turn off your memory'", "memory offplease", "memory onwards",
                "Delete your memoryplease", "wipe your memory?", "turn off your memory?", "is your memory on",
                "memory off and open spotify", "wipe your memory of the trip", "wipe your memoryless cache"]


def test_the_switch_phrases(monkeypatch):
    for s in TOGGLE_ON + TOGGLE_OFF:
        m = daemon.MEMORY_TOGGLE.match(s)
        assert m, s
        assert ((m["a"] or m["b"] or m["c"]).lower() == "on") == (s in TOGGLE_ON), s
    for s in WIPE_SAID:
        assert daemon.MEMORY_WIPE.match(s), s


def test_no_phrase_is_taken_by_two_patterns_and_questions_and_quotes_are_none():
    patterns = {"fresh": daemon.FORGET, "toggle": daemon.MEMORY_TOGGLE, "wipe": daemon.MEMORY_WIPE}
    for s in TOGGLE_ON + TOGGLE_OFF + WIPE_SAID + FRESH + NONE_OF_THEM:
        assert sum(bool(p.match(s)) for p in patterns.values()) <= 1, s
    for s in FRESH:
        assert daemon.FORGET.match(s), s
    for s in NONE_OF_THEM:
        assert not any(p.match(s) for p in patterns.values()), s


# --- the tools, with memory on --------------------------------------------------------------------------

def test_save_search_secret_forget_and_pin():
    assert call("memory_save", text="Uses Zen for work", where="prefs").startswith("saved [")
    assert call("memory_save", text="hunter22", where="secrets", name="router") == "saved a secret called 'router'"
    found = call("memory_search", words="zen browser")
    assert found.startswith("[") and "(prefs) Uses Zen for work" in found
    assert "hunter22" not in call("memory_search", words="router hunter22")
    assert call("memory_secret", name="router") == "hunter22"
    assert call("memory_secret", name="bank") == "no secret called 'bank'; saved ones: router"
    fid = found[1:found.index("]")]
    assert call("memory_pin", what=fid) == f"pinned [{fid}]"
    assert call("memory_pin", what="Likes short replies").startswith("saved and pinned [")
    assert call("memory_forget", what="router") == "forgot the secret 'router'"
    call("memory_save", text="Uses Chrome for banking", where="prefs")
    assert call("memory_forget", what="uses").startswith("several match")
    assert call("memory_forget", what=fid) == "forgot: Uses Zen for work"
    assert call("memory_forget", what="nothing like this") == "nothing saved matches that"
    assert call("memory_save", text="x", where="diary").startswith("error: where must be one of")


def test_search_marks_what_it_found_as_used(st):
    f = st.save("Uses Zen for work", "prefs")
    assert "used" not in st.facts()[0].fields
    call("memory_search", words="zen")
    assert st.find(f.id)[0].fields["used"] == today()


def test_what_was_asked_to_be_kept_stays_out_of_logs_and_live_text():
    logged = tools._loggable({"text": "hunter22", "where": "secrets", "name": "router"}, "memory_save")
    assert "hunter22" not in logged and "router" not in logged and "secrets" not in logged
    for name in memory.TOOLS:
        phrase, _ = live.describe(name, {"text": "hunter22", "name": "router", "words": "router", "what": "router"})
        assert "hunter22" not in phrase and "router" not in phrase, name
        assert live.notice_kind(name) is None
    for name in memory.TOOLS:
        t = tools.TOOLS[name]
        assert t.repeatable == (name in {"memory_search", "memory_secret"})


def test_a_secret_fetched_is_never_logged(st, caplog, monkeypatch):
    """Not even one that looks like an error, nor what an exception says."""
    caplog.set_level(logging.DEBUG)
    st.save("error:door-739", "secrets", "door")
    assert call("memory_secret", name="door") == "error:door-739"
    assert "door-739" not in caplog.text

    def broken(self, name):
        raise RuntimeError("error:door-739 was in here")
    monkeypatch.setattr(Store, "secret", broken)
    assert call("memory_secret", name="door").startswith("error: unexpected RuntimeError")
    assert "door-739" not in caplog.text and "memory_secret failed: RuntimeError" in caplog.text
    assert tools.TOOLS["memory_secret"].sensitive and not tools.TOOLS["memory_search"].sensitive


class _Probe:
    """Is memory.LOCK free, and the files' flock? Asked from another thread / another open file, as another
    worker or process would: nothing waits."""

    @staticmethod
    def lock_free() -> bool:
        got = []

        def look():
            ok = memory.LOCK.acquire(blocking=False)
            got.append(ok)
            if ok:
                memory.LOCK.release()
        t = threading.Thread(target=look)
        t.start()
        t.join()
        return got[0]

    @staticmethod
    def flock_free() -> bool:
        fd = os.open(beside(memory.ROOT, LOCKFILE), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        finally:
            os.close(fd)                    # closing it lets go of it, if it was taken
        return True


def test_a_memory_tool_holds_the_memory_lock_for_its_whole_work(st, monkeypatch):
    seen = []
    real = Store.save

    def save(self, *args, **kwargs):
        seen.append(_Probe.lock_free())
        return real(self, *args, **kwargs)
    monkeypatch.setattr(Store, "save", save)
    assert call("memory_save", text="Likes tea", where="prefs").startswith("saved [")
    assert seen == [False] and _Probe.lock_free()


@pytest.mark.parametrize("meanwhile, reply", [
    (lambda: memory.wipe(), memory.CHANGED),
    (lambda: memory.set_enabled(False), memory.OFF),
    (lambda: (memory.set_enabled(False), memory.set_enabled(True)), memory.CHANGED),
])
def test_a_tool_call_that_began_before_off_or_a_wipe_does_nothing(st, monkeypatch, meanwhile, reply):
    """A worker that came in before memory went off or was wiped (an interrupted answer's) and gets the lock
    after: it writes nothing, not even the index."""
    real = tools._Call

    def late(*args, **kwargs):
        c = real(*args, **kwargs)           # the generation it came in with is taken...
        meanwhile()                         # ...and then the daemon turns memory off, or wipes it
        return c
    monkeypatch.setattr(tools, "_Call", late)
    for tool, args in (("memory_search", {"words": "tea"}), ("memory_save", {"text": "Likes tea"}),
                       ("memory_pin", {"what": "Likes tea"}), ("memory_forget", {"what": "tea"}),
                       ("memory_secret", {"name": "router"})):
        assert call(tool, **args) == reply, tool
        assert remembered() == [], tool


# --- the files, from two workers or two processes ---------------------------------------------------------

def test_every_change_holds_the_files_lock(st, monkeypatch):
    tea = st.save("Likes tea", "prefs")
    mira = st.save("Mira is the sister", "people", "Mira")
    seen = []
    real = store._write_text

    def write(path, text):
        seen.append((path.name, _Probe.flock_free()))
        return real(path, text)
    monkeypatch.setattr(store, "_write_text", write)
    st.save("Name is Sam")
    st.save("hunter22", "secrets", "router")
    st.touch(st.facts(["prefs.md"]))
    st.replace(st.facts(["core.md"])[0], "Name is Samuel")
    st.pin(tea)
    st.remove(mira)
    assert seen and all(not free for _, free in seen), seen
    assert {name for name, _ in seen} >= {"core.md", SECRETS, "memory.tombstones", "prefs.md", "mira.md"}
    assert _Probe.flock_free()


def test_a_person_with_a_fact_left_keeps_their_file(st, monkeypatch):
    """The last fact of a page removed, then another saved there before the page is looked at: the page
    stays (it is looked at again under the lock)."""
    old = st.save("Mira is the sister", "people", "Mira")
    real = Store._tidy

    def tidy(self, file):
        assert not _Probe.flock_free()
        Store(self.root).save("Mira lives in Lisbon", "people", "Mira")      # same process: the lock is re-entered
        return real(self, file)
    monkeypatch.setattr(Store, "_tidy", tidy)
    st.remove(old)
    assert [f.text for f in st.facts(["people/mira.md"])] == ["Mira lives in Lisbon"]


def test_a_pin_that_cant_write_the_core_keeps_the_fact(st, monkeypatch):
    tea = st.save("Likes tea", "prefs")
    real = store._write_text

    def write(path, text):
        if path.name == "core.md":
            raise OSError("disk full")
        return real(path, text)
    monkeypatch.setattr(store, "_write_text", write)
    with pytest.raises(OSError):
        st.pin(tea)
    assert [f.text for f in st.facts(["prefs.md"])] == ["Likes tea"] and not (memory.ROOT / "core.md").exists()


SAVER = """
import sys, time
from pathlib import Path
from auren.memory.store import Store
st = Store(Path(sys.argv[1]))
gate, tag = Path(sys.argv[3]), sys.argv[2]
(gate / tag).touch()
while len(list(gate.iterdir())) < 2:            # both are ready: they save at the same time
    time.sleep(0.001)
start = time.monotonic()
for i in range(40):
    st.save(f"Fact {tag} number {i}", "prefs")
print(start, time.monotonic())
"""


def test_two_processes_saving_at_once_keep_every_fact(st):
    """The daemon and `auren ask` save to the same file: neither loses the other's facts."""
    memory.ROOT.mkdir(mode=0o700)
    here = memory.ROOT.parent
    env = {**os.environ, "XDG_STATE_HOME": str(here / "s"), "XDG_CONFIG_HOME": str(here / "c"),
           "XDG_CACHE_HOME": str(here / "k")}           # it only writes the folder it's given; just in case
    gate = here / "gate"
    gate.mkdir()
    procs = [subprocess.Popen([sys.executable, "-c", SAVER, str(memory.ROOT), tag, str(gate)], env=env,
                              stdout=subprocess.PIPE, text=True) for tag in "ab"]
    times = [tuple(map(float, p.communicate(timeout=120)[0].split())) for p in procs]
    assert [p.returncode for p in procs] == [0, 0]
    (a0, a1), (b0, b1) = times
    assert a0 < b1 and b0 < a1                          # they did overlap
    assert len(st.facts(["prefs.md"])) == 80


# --- the daemon: the switch and the wipe ----------------------------------------------------------------

class _Brain:
    mode, using_backup = "auto", False

    def __init__(self):
        self.asked, self.forgot, self.events = [], 0, []

    def forget(self):
        self.forgot += 1
        self.events.append("forget")

    def set_codex(self, model, effort):
        pass

    def set_claude(self, effort, model):
        self.events.append(("set_claude", effort, model))

    def warm(self):
        pass

    def interrupt(self):
        pass

    def ask(self, text):
        # What a real brain would be given now: the memory tools offered, and the core with the message.
        self.asked.append(text)
        self.events.append(("ask", text, memory.enabled(), not tools._memory_off(), prompt.memory_block()))
        yield ("say", "ok")


class _Harness(daemon.Daemon):
    def __init__(self, tmp_path):
        self.settings = settings.load()             # config.toml as it is (conftest's temporary one)
        self._memory_seen = memory.state()
        self._memory_applied = memory.enabled()
        self.tools = Runtime(tmp_path / "tools.sock")
        self.brain = _Brain()
        self.voice = self.profile = self.listening = None
        self.vocab = []
        self.said, self.history, self.shown = [], [], []
        self._request = ""
        self.state = "idle"
        self.level = types.SimpleNamespace(set=lambda v: None)
        self._waiting_for_busy = set()

    async def say(self, text):
        self.said.append(text)

    def set_state(self, state, detail="", **extra):
        self.state = state
        self.shown.append((state, detail))

    def _history(self, record):
        self.history.append(record)

    def _refresh_state(self):
        pass


async def settle():
    """Let what the daemon started in the background (Claude starting again) finish: callbacks it
    scheduled run first (sleep(0)), then every task they made is waited for. No timing involved."""
    while True:
        await asyncio.sleep(0)
        rest = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        if not rest:
            return
        await asyncio.gather(*rest)


def run(tmp_path, *said, level="ask"):
    async def go():
        d = _Harness(tmp_path)
        d.busy = daemon.Busy(d._between)
        d.loop = asyncio.get_running_loop()
        d.tools.set_level(level)
        for s in said:
            await d.respond(s, source="voice")
            await settle()
        return d
    return asyncio.run(go())


def session(tmp_path, steps, level="ask"):
    """steps(d): an async function that talks to the daemon as it likes (nothing is drained between)."""
    async def go():
        d = _Harness(tmp_path)
        d.busy = daemon.Busy(d._between)
        d.loop = asyncio.get_running_loop()
        d.tools.set_level(level)
        await steps(d)
        await settle()
        return d
    return asyncio.run(go())


async def queued(d, *said):
    """Say these while an answer holds the lock: each is waiting for it, in this order, when it ends."""
    await d.busy.acquire()
    tasks = [asyncio.create_task(d.respond(s, source="voice")) for s in said]
    for _ in said:
        await asyncio.sleep(0)              # each runs up to the lock (they don't await anything before it)
    assert len(d.busy._waiters or ()) == len(said)
    d.busy.release()
    await asyncio.gather(*tasks)


OFF_SAID = "Okay, memory's off. I won't remember or look up anything until you turn it back on."
ASK_WIPE = "Wipe everything I remember about you? This can't be undone."
WIPED = "Done. My memory of you is wiped."


def test_turning_memory_off_and_on_by_voice(tmp_path):
    d = run(tmp_path, "turn off your memory")
    assert settings.current()["memory.enabled"] is False and not memory.enabled()
    assert d.brain.forgot == 1 and d.brain.asked == []
    assert d.said == [OFF_SAID]
    assert d.history[-1]["source"] == "forget"
    d = run(tmp_path, "memory off", "turn your memory back on")
    assert d.said == ["My memory is already off.", "Okay, memory's on."] and d.brain.forgot == 1
    assert memory.enabled() and settings.current()["memory.enabled"] is True


def test_two_switches_waiting_for_an_answer_are_done_in_order(tmp_path):
    """Off then on, both said while an answer is going: each is checked when its turn comes."""
    d = session(tmp_path, lambda d: queued(d, "memory off", "memory on"))
    assert d.said == [OFF_SAID, "Okay, memory's on."] and d.brain.forgot == 2
    assert memory.enabled() and settings.current()["memory.enabled"] is True and d.settings["memory.enabled"]


def test_a_request_waiting_behind_the_switch_is_answered_after_all_of_it(tmp_path, st):
    st.save("Name is Sam")
    d = session(tmp_path, lambda d: queued(d, "memory off", "what's my name"))
    assert d.brain.events == ["forget", ("ask", "what's my name", False, False, "")]
    d = session(tmp_path, lambda d: queued(d, "memory on", "what's my name"))
    assert d.brain.events == ["forget", ("ask", "what's my name", True, True,
                                         "\n\n<memory>\n- Name is Sam\n</memory>")]


def test_a_switch_that_cant_be_saved_changes_nothing(tmp_path):
    """A mistake in config.toml is memory off (fail closed); turning it on can't be saved."""
    settings.CONFIG_FILE.write_text("this is = = not toml\n")

    async def steps(d):
        await d.respond("turn on your memory", source="voice")
        await d.respond("turn off your memory", source="voice")
    d = session(tmp_path, steps)
    assert d.said == ["I couldn't turn my memory on: my settings file has a mistake in it (auren config edit).",
                      "My memory is already off."]
    assert not memory.enabled() and d.brain.forgot == 0
    assert settings.CONFIG_FILE.read_text() == "this is = = not toml\n"


def test_the_switch_from_the_socket(tmp_path):
    replies = []

    async def steps(d):
        replies.append(await d.command("memory off"))
        replies.append(await d.command("memory off"))
        replies.append(await d.command("memory maybe"))
        replies.append(await d.command("memory on"))
    d = session(tmp_path, steps)
    assert replies == [OFF_SAID, "My memory is already off.", daemon.Daemon.MEMORY_USAGE, "Okay, memory's on."]
    assert d.said == [] and d.brain.forgot == 2 and memory.enabled()


def test_on_macos_memory_isnt_there(tmp_path, monkeypatch, st):
    st.save("Name is Sam")
    monkeypatch.setattr(daemon, "MAC", True)
    monkeypatch.setattr(config, "MAC", True)
    d = run(tmp_path, "turn off your memory", "wipe your memory", "yes")
    assert d.said[:2] == [memory.UNAVAILABLE, memory.UNAVAILABLE] and d.brain.forgot == 0
    assert remembered() == ["core.md"]

    keys = {"keys.talk": "ctrl+alt+a", "keys.talk_fresh": "ctrl+alt+shift+a"}      # a Mac's settings have them
    real = daemon.load_settings
    monkeypatch.setattr(daemon, "load_settings", lambda: {**real(), **keys})

    async def steps(d):
        d.settings.update(keys)
        settings.set_value("memory.enabled", "false")
        assert await d.command("reload") == "Auren picked it up"
    monkeypatch.setattr(daemon, "vocabulary", lambda profile: [])
    monkeypatch.setattr(settings, "_tell_daemon", lambda: "")
    d = session(tmp_path, steps)
    assert d.brain.forgot == 0 and d.said == []        # nothing to do: no fresh conversation


@pytest.mark.parametrize("level", ["ask", "never"])
def test_a_wipe_is_asked_first_at_every_level(tmp_path, st, level):
    st.save("Name is Sam")
    before = []

    async def steps(d):
        await d.respond("wipe your memory", source="voice")
        before.append((remembered(), d.tools.confirmations.batch(daemon.SESSION), d.brain.asked))
        await d.respond("yes", source="voice")
    d = session(tmp_path, steps, level=level)
    assert before == [(["core.md"], [], [])]           # nothing deleted, and nothing for the brain to approve
    assert d.said == [ASK_WIPE, WIPED]
    assert remembered() == [] and d.brain.forgot == 1 and d.brain.asked == []


def test_a_no_keeps_the_memory(tmp_path, st):
    st.save("Name is Sam")
    d = run(tmp_path, "wipe your memory", "no")
    assert d.said == [ASK_WIPE, "Okay, I won't."] and remembered() == ["core.md"] and d.brain.forgot == 0


async def _a_question(d):
    await d.respond("what would that delete?", source="voice")


async def _already_on(d):
    await d.respond("memory on", source="voice")


async def _a_button(d):
    assert d.yes_no(True, daemon.Turn("desk"), "button") == "nothing is waiting for an answer"


async def _shared_from_the_phone(d):
    await d.respond("yes", source="phone-share")


async def _stop(d):
    await d.cancel()


async def _too_late(d):
    d._wipe_pending = time.monotonic() - TOKEN_TTL - 1


async def _fresh_start(d):
    await d.respond("start fresh", source="voice")


@pytest.mark.parametrize("between", [_a_question, _already_on, _a_button, _shared_from_the_phone, _stop, _too_late,
                                     _fresh_start])
def test_only_the_next_thing_said_answers_the_wipe(tmp_path, st, between):
    """Anything between the question and the yes drops it: the yes is then an ordinary message."""
    st.save("Name is Sam")

    async def steps(d):
        await d.respond("wipe your memory", source="voice")
        await between(d)
        await d.respond("yes", source="voice")
    d = session(tmp_path, steps)
    assert remembered() == ["core.md"] and WIPED not in d.said and d._wipe_pending is None
    assert "yes" in d.brain.asked


def test_the_brain_cant_approve_a_wipe(tmp_path, st):
    """Asked about it, the brain is told of no question (there is no token to confirm)."""
    st.save("Name is Sam")

    async def steps(d):
        await d.respond("wipe your memory", source="voice")
        await d.respond("what would that delete?", source="voice")
    d = session(tmp_path, steps)
    assert "awaiting_confirmation" not in prompt.user_message("x", "y", d.tools.summary(daemon.SESSION))
    assert d.tools.confirmations.batch(daemon.SESSION) == [] and remembered() == ["core.md"]


def test_a_wipe_from_the_phone_share_is_never_asked(tmp_path, st):
    st.save("Name is Sam")

    async def steps(d):
        await d.respond("wipe your memory", source="phone-share")
        await d.respond("yes", source="voice")
    d = session(tmp_path, steps)
    assert d.brain.asked == ["wipe your memory", "yes"] and remembered() == ["core.md"]


def test_a_request_waiting_behind_the_wipe_sees_it_done(tmp_path, st):
    """A request made while the yes is being answered is answered after Claude started again, without the
    old core: the wipe and the fresh start are one step."""
    st.save("Name is Sam")

    async def steps(d):
        await d.respond("wipe your memory", source="voice")
        await queued(d, "yes", "what's my name")
    d = session(tmp_path, steps)
    assert d.said[:2] == [ASK_WIPE, WIPED]
    assert d.brain.events == ["forget", ("ask", "what's my name", True, True,
                                         "\n\n<memory>\n- Nothing saved yet.\n</memory>")]


def test_a_wipe_while_memory_is_off_starts_claude_again_too(tmp_path, st):
    """Whatever the brain was started with (memory switched off by hand, no reload, so it may still hold
    the old core), the next request finds one that never saw what was wiped."""
    st.save("Name is Sam")
    settings.set_value("memory.enabled", "false")
    d = run(tmp_path, "wipe your memory", "yes")
    assert d.said == [ASK_WIPE, WIPED] and remembered() == [] and d.brain.forgot == 1


def test_a_wipe_after_memory_was_switched_off_elsewhere_resets_the_brain(tmp_path, st):
    st.save("Name is Sam")

    async def steps(d):
        await d.respond("hello", source="voice")                        # started with memory on
        d._memory_seen = (False, 0)                                     # as if an off edit was followed
        settings.set_value("memory.enabled", "false")
        await d.respond("wipe your memory", source="voice")
        await d.respond("yes", source="voice")
    d = session(tmp_path, steps)
    assert d.said[-2:] == [ASK_WIPE, WIPED] and d.brain.events[-1] == "forget"


def test_nothing_to_wipe(tmp_path):
    d = run(tmp_path, "erase your memory")
    assert d.said == ["There's nothing in my memory to wipe."] and d._wipe_pending is None


def test_clear_your_memory_is_a_fresh_start_only_with_memory_off(tmp_path):
    d = run(tmp_path, "clear your memory")
    assert d.brain.asked == ["clear your memory"] and d.brain.forgot == 0
    settings.set_value("memory.enabled", "false")
    d = run(tmp_path, "clear your memory")
    assert d.brain.asked == [] and d.brain.forgot == 1


def test_reload_switches_memory_when_the_setting_changed(tmp_path, monkeypatch):
    monkeypatch.setattr(daemon, "vocabulary", lambda profile: [])
    monkeypatch.setattr(settings, "_tell_daemon", lambda: "")

    async def steps(d):
        settings.set_value("memory.enabled", "false")
        assert await d.command("reload") == "Auren picked it up"
    d = session(tmp_path, steps)
    assert d.brain.forgot == 1 and d.settings["memory.enabled"] is False and not memory.enabled()
    assert d.said == []


# --- the command line and the settings ------------------------------------------------------------------

def _no_daemon(line, timeout=30):
    raise FileNotFoundError("no socket")


def test_auren_memory(capsys, monkeypatch, st):
    monkeypatch.setattr(ctl, "send", _no_daemon)
    assert memory_cli.main(["off"]) == 0 and not memory.enabled()
    assert "memory off (used when Auren starts)" in capsys.readouterr().out
    assert memory_cli.main(["on"]) == 0 and memory.enabled()
    capsys.readouterr()
    assert memory_cli.main(["show"]) == 0 and "nothing saved yet" in capsys.readouterr().out
    st.save("Name is Sam")
    assert memory_cli.main([]) == 0
    out = capsys.readouterr().out
    assert "memory: on" in out and "files: 1" in out and f"of {core.BUDGET} tokens" in out
    assert memory_cli.main(["show"]) == 0 and "- Name is Sam <!--" in capsys.readouterr().out
    assert memory_cli.main(["path"]) == 0 and capsys.readouterr().out.strip() == str(memory.ROOT)
    assert memory_cli.main(["wipe"]) == 2 and memory_cli.main(["on", "now"]) == 2
    assert remembered() == ["core.md"]


@pytest.mark.parametrize("reply, code, out", [
    (OFF_SAID, 0, OFF_SAID),
    ("My memory is already off.", 0, "My memory is already off."),
    ("I couldn't turn my memory off: my settings file has a mistake in it (auren config edit).", 1, "I couldn't"),
])
def test_auren_memory_asks_the_daemon(capsys, monkeypatch, reply, code, out):
    sent = []
    monkeypatch.setattr(ctl, "send", lambda line, timeout=30: sent.append((line, timeout)) or reply)
    monkeypatch.setattr(settings, "set_value", lambda *a: pytest.fail("the daemon saves it"))
    assert memory_cli.main(["off"]) == code
    shown = capsys.readouterr()
    assert sent == [("memory off", memory_cli.SWITCH_WAIT)] and out in (shown.err if code else shown.out)


def test_auren_memory_when_the_daemon_is_busy_or_old(capsys, monkeypatch, st):
    st.save("Likes tea")
    def busy(line, timeout=30):
        raise TimeoutError
    monkeypatch.setattr(ctl, "send", busy)
    monkeypatch.setattr(settings, "_tell_daemon", lambda: "")
    assert memory_cli.main(["off"]) == 0
    assert "when the answer in progress ends" in capsys.readouterr().err
    assert settings.current()["memory.enabled"] is True          # the daemon will do it, not this
    monkeypatch.setattr(ctl, "send", lambda line, timeout=30: "unknown command: memory")
    gen = memory.generation()
    assert memory_cli.main(["off"]) == 0 and settings.current()["memory.enabled"] is False
    assert memory.generation() == gen + 1                       # switched here: an open chat follows it
    assert "(used when Auren starts)" in capsys.readouterr().out


def test_auren_memory_on_macos(capsys, monkeypatch):
    monkeypatch.setattr(config, "MAC", True)
    monkeypatch.setattr(ctl, "send", lambda *a, **k: pytest.fail("nothing to switch"))
    assert memory_cli.main(["off"]) == 1 and memory.UNAVAILABLE in capsys.readouterr().err


class _ChatBrain:
    def __init__(self):
        self.forgot = 0

    def forget(self):
        self.forgot += 1


def test_a_chat_follows_the_setting_before_each_message(monkeypatch, capsys, st):
    """`auren chat` starts its Claude again before the next message when memory was turned on or off (or
    wiped) elsewhere since: its prompt and tools are fixed when it starts."""
    from auren import cli
    monkeypatch.setattr(settings, "_tell_daemon", lambda: "")
    brain, seen = _ChatBrain(), memory.state()
    assert cli._follow_memory(brain, seen) == seen and brain.forgot == 0       # nothing changed
    settings.set_value("memory.enabled", "false")                             # by hand: no daemon, no switch
    assert not memory.enabled()
    seen = cli._follow_memory(brain, seen)
    assert brain.forgot == 1 and seen == (False, memory.generation()) and "(memory off: a fresh" in capsys.readouterr().out
    memory.switch(True)
    st.save("Name is Sam")
    memory.wipe()                                                             # on, then wiped: changed again
    seen = cli._follow_memory(brain, seen)
    assert brain.forgot == 2 and seen == memory.state()
    backup = types.SimpleNamespace(history=["x"])                             # the backup brain: no forget
    memory.switch(False)
    cli._follow_memory(backup, seen)
    assert backup.history == []


def test_a_chat_restarts_claude_with_the_new_setting_in_its_prompt(monkeypatch, tmp_path):
    """The real Claude command: the replacement forget() warms is built with the new memory state."""
    from auren import cli
    from auren.brain import Brain, ClaudeBrain
    monkeypatch.setattr(settings, "_tell_daemon", lambda: "")
    prompts = []

    def start(self):
        cmd = self._command()
        prompts.append(cmd[cmd.index("--system-prompt") + 1])
    monkeypatch.setattr(ClaudeBrain, "start", start)
    runtime, session = Runtime(tmp_path / "chat.sock"), "chat-1"
    brain = Brain(runtime, session)
    seen = memory.state()
    runtime.set_memory(session, seen)
    brain.warm()
    assert "memory_search" in prompts[-1]
    settings.set_value("memory.enabled", "false")
    seen = cli._follow_memory(brain, seen, runtime, session)
    assert len(prompts) == 2 and "memory_search" not in prompts[-1]
    assert prompts[-1] == prompt.system_prompt(brain.primary.profile.static_context(), memory_state=(False, 0))
    settings.set_value("memory.enabled", "true")
    cli._follow_memory(brain, seen, runtime, session)
    assert len(prompts) == 3 and "memory_search" in prompts[-1]


def test_the_chat_never_shows_a_secret_it_saves_or_reads():
    from auren import cli
    assert cli._call_shown("memory_secret", {"name": "router"}) == "(a secret: not shown)"
    for name, args in (("mcp__auren__memory_save", {"text": "hunter22", "where": " Secrets"}),
                       ("memory_save", {"text": "Wifi is hunter22", "where": "prefs"}),   # the brain's mistake
                       ("memory_forget", {"id": "hunter22"}), ("mcp__auren__memory_pin", {"id": "hunter22"})):
        assert "hunter22" not in cli._call_shown(name, args)
    assert "tea" in cli._call_shown("memory_search", {"words": "tea"})


def test_the_new_settings():
    d = settings.defaults()
    assert (d["memory.enabled"], d["memory.extract"]) == (True, True)
    assert (d["proactive.briefing"], d["proactive.interrupts"], d["proactive.heartbeat"]) == (True, True, False)
    assert (d["proactive.heartbeat_minutes"], d["proactive.daily_cap"]) == (30, 3)
    with pytest.raises(ValueError):
        settings.set_value("proactive.heartbeat_minutes", "1")
    with pytest.raises(ValueError):
        settings.set_value("memory.enabled", "maybe")
    assert settings.set_value("proactive.daily_cap", "0") == 0


def test_a_store_on_its_own_folder(tmp_path):
    s = Store(tmp_path / "elsewhere")
    s.save("Likes tea")
    assert (tmp_path / "elsewhere/core.md").exists() and not memory.ROOT.exists()


# --- review 2: secrets inside tokens, the shared lock, the switch across processes ----------------------

_SAID = [(1.0, "the gate said entry=739 earlier", "Good.", []),
         (2.0, "buses 739/740 were both late", "Sorry.", []),
         (3.0, "the router sticker=purple-otter-42", "Noted.", []),
         (4.0, "the gate and the router are fine", "Good.", [])]


@pytest.mark.parametrize("then", ["changed", "forgotten"])
def test_a_secret_inside_a_token_stays_out_now_and_after(st, then):
    """A value is matched as words: glued to `=` or `/`, in a file's name, now and once it is only a
    tombstone."""
    history(*_SAID)
    st.save("739", "secrets", "door")
    st.save("purple-otter-42", "secrets", "wifi")
    st.save("Gate entry=739 since May", "core")
    st.save("Name is Sam", "core")
    st.save("Has a sticker", "people", "Purple Otter 42")             # people/purple-otter-42.md
    st.save("Has a dog", "people", "Mira")
    fine = "You said: the gate and the router are fine\nAuren: Good."

    def check():
        assert core.render(st) == "- Name is Sam"
        hits = memory.open_index().search("gate entry buses late router sticker fine dog", facts=50, exchanges=50)
        assert sorted(h.text for h in hits) == ["Has a dog", fine]
        found = call("memory_search", words="gate entry buses late router sticker")
        assert "entry" not in found and "740" not in found and "otter" not in found.lower() and "fine" in found
    check()
    if then == "changed":
        st.save("1234", "secrets", "door")
        st.save("green-heron-7", "secrets", "wifi")
    else:
        st.remove(st.secret("door"))
        st.remove(st.secret("wifi"))
    text = (memory.ROOT / SECRETS).read_text() if (memory.ROOT / SECRETS).exists() else ""
    assert "739" not in text and "otter" not in text
    check()


def test_search_and_the_core_read_the_guard_under_the_files_lock(st, monkeypatch):
    """Shared, with every writer exclusive: a secret saved meanwhile is in the guard, or waits for it."""
    st.save("Name is Sam")
    st.save("x1y2z3", "secrets", "router")
    seen = []
    real = Store.guard

    def guard_(self):
        seen.append(_Probe.flock_free())
        return real(self)
    monkeypatch.setattr(Store, "guard", guard_)
    memory.open_index().search("Sam")
    core.render(st)
    assert len(seen) >= 2 and not any(seen) and _Probe.flock_free()
    with store.reading(memory.ROOT):
        assert not _Probe.flock_free()
        with store.reading(memory.ROOT):
            pass                                                        # re-entered
        with pytest.raises(RuntimeError):
            st.save("Likes tea")                                        # a write can't come in under a read
    with store.writing(memory.ROOT), store.reading(memory.ROOT):       # a read under a write is fine
        assert not _Probe.flock_free()
    assert _Probe.flock_free() and "Likes tea" not in (memory.ROOT / "core.md").read_text()


def test_a_wipe_after_the_turn_took_its_state_is_a_change(st):
    """The state is taken once, when the turn begins: a wipe (or switch) after that, before a memory tool
    runs, makes every memory tool of that turn do nothing."""
    st.save("Name is Sam")
    runtime = Runtime(Path("/nonexistent/tools.sock"))
    seen = memory.state()
    runtime.new_turn("s", memory=seen)
    memory.wipe()
    assert runtime.call("s", "memory_save", {"text": "Likes tea"}) == [memory.CHANGED]
    assert runtime.call("s", "memory_search", {"words": "sam"}) == [memory.CHANGED]
    assert remembered() == [] and prompt.memory_block(seen) == ""        # the old core isn't sent either


def test_the_prompt_and_the_tools_go_by_the_sessions_state(st):
    """Not by config.toml as it is when the prompt is built: the brain started with memory off keeps it
    off for the whole turn, and the other way round."""
    from auren import brain as brain_module
    st.save("Name is Sam")
    runtime = Runtime(Path("/nonexistent/tools.sock"))
    runtime.set_memory("s", (False, 0))
    state = brain_module._memory_of(runtime, "s")
    assert state == (False, 0) and prompt.memory(state) == "" and prompt.memory_block(state) == ""
    assert not set(runtime.offered("s")) & memory.TOOLS and memory.TOOLS <= set(runtime.offered("other"))
    runtime.new_turn("s")                                               # the state stays what it was
    assert runtime.call("s", "memory_search", {"words": "sam"}) == [memory.OFF]
    on = memory.state()
    runtime.set_memory("s", on)
    settings.set_value("memory.enabled", "false")
    assert prompt.memory(on) == prompt.MEMORY and memory.TOOLS <= set(runtime.offered("s"))
    assert runtime.call("s", "memory_search", {"words": "sam"}) == [memory.OFF]      # but nothing runs
    assert brain_module._memory_of(types.SimpleNamespace(), "s") is None             # a runtime without it


def test_a_stop_while_the_memory_state_is_read_sticks(tmp_path, monkeypatch, st):
    """The turn is counted and "thinking" shown before the memory state is read (in a thread): a Stop
    pressed meanwhile (the real one) isn't undone by the turn starting after it. The brain is never asked
    and nothing is said."""
    real = memory.state
    entered, go = threading.Event(), threading.Event()
    seen = []

    def state():
        if threading.current_thread() is not threading.main_thread():
            seen.append((d_box[0].shown[-1][0], d_box[0].tools._session(daemon.SESSION).turn))
            entered.set()
            go.wait(5)
        return real()
    d_box = []

    async def steps(d):
        d_box.append(d)
        monkeypatch.setattr(memory, "state", state)
        asked = asyncio.create_task(d.respond("what's my name", source="voice"))
        while not entered.is_set():
            await asyncio.sleep(0.01)
        await d.cancel()
        go.set()
        await asked
    d = session(tmp_path, steps)
    assert seen == [("thinking", 1)] and d.tools.cancelled(daemon.SESSION)
    assert d.brain.asked == [] and d.said == [] and d.state == "idle"
    assert d.history[-1]["reply"] == "(cancelled)" and d.history[-1]["brain"] == "none"


def test_memory_turned_off_in_config_toml_is_off_for_the_next_call(st):
    st.save("Likes tea", "prefs")
    assert "Likes tea" in call("memory_search", words="tea")
    settings.set_value("memory.enabled", "false")                       # by hand: no daemon, no switch
    assert call("memory_search", words="tea") == memory.OFF
    assert call("memory_save", text="Likes coffee") == memory.OFF
    assert "coffee" not in (memory.ROOT / "core.md").read_text() if (memory.ROOT / "core.md").exists() else True


_SWITCH = """
import sys
from pathlib import Path
from auren import memory, settings
settings.CONFIG_FILE = Path(sys.argv[1])
memory.ROOT = Path(sys.argv[2])
for on in sys.argv[3:]:
    assert memory.switch(on == "on")
"""


def _other_process(*ons):
    subprocess.run([sys.executable, "-c", _SWITCH, str(settings.CONFIG_FILE), str(memory.ROOT), *ons],
                   check=True, timeout=60)


@pytest.mark.parametrize("ons, reply", [(["off"], memory.OFF), (["off", "on"], memory.CHANGED)])
def test_another_process_switching_memory_reaches_a_call_already_made(st, monkeypatch, ons, reply):
    """`auren memory off` with no daemon, while a call (here, or in `auren chat`) is on its way."""
    real = tools._Call

    def late(*args, **kwargs):
        c = real(*args, **kwargs)
        _other_process(*ons)
        return c
    monkeypatch.setattr(tools, "_Call", late)
    assert call("memory_save", text="Likes tea") == reply
    assert remembered() == []
    # Off with no memory at all writes config.toml alone: the generation moves on only once there's some.
    assert memory.enabled() is (ons[-1] == "on") and memory.generation() == len(ons) - 1


def test_the_daemon_follows_memory_switched_or_wiped_elsewhere(tmp_path, st):
    st.save("Name is Sam")
    sam = "\n\n<memory>\n- Name is Sam\n</memory>"

    async def steps(d):
        await d.respond("hello", source="voice")
        settings.set_value("memory.enabled", "false")                   # by hand, and no reload
        await d.respond("what's my name", source="voice")
        await asyncio.to_thread(_other_process, "on")
        await d.respond("and now", source="voice")
        await d.respond("still there", source="voice")                  # nothing changed: no fresh start
        await asyncio.to_thread(memory.wipe)                            # wiped by another process
        await d.respond("and after", source="voice")
    d = session(tmp_path, steps)
    assert d.brain.events == [("ask", "hello", True, True, sam), "forget",
                              ("ask", "what's my name", False, False, ""), "forget",
                              ("ask", "and now", True, True, sam), ("ask", "still there", True, True, sam), "forget",
                              ("ask", "and after", True, True, "\n\n<memory>\n- Nothing saved yet.\n</memory>")]


def _beside_it():
    return {p.name for p in memory.ROOT.parent.iterdir() if p.name.startswith(memory.ROOT.name)}


def test_memory_off_creates_nothing_in_the_memory_folder_or_next_to_it(tmp_path, monkeypatch):
    """Off from the start (config.toml says so, nothing made before): a daemon starting, its answers, its
    switch, the tools, a reload, and `auren chat`'s check make no file at all."""
    from auren import cli
    settings.CONFIG_FILE.write_text("[memory]\nenabled = false\n")
    monkeypatch.setattr(daemon, "vocabulary", lambda profile: [])
    for tool, args in (("memory_search", {"words": "tea"}), ("memory_save", {"text": "Likes tea"}),
                       ("memory_secret", {"name": "router"})):
        assert call(tool, **args) == memory.OFF

    async def steps(d):
        await d.respond("what's my name", source="voice")
        await d.respond("turn off your memory", source="voice")
        await d.respond("wipe your memory", source="voice")
        await d.command("memory off")
        await d.command("reload")
    d = session(tmp_path, steps)
    assert d.said[1:] == ["My memory is already off.", "There's nothing in my memory to wipe."]
    assert cli._follow_memory(_ChatBrain(), memory.state()) == (False, 0)
    assert memory.switch(False) and memory.changed() == (False, 0) and memory.state() == (False, 0)
    assert "<memory>" not in prompt.user_message("hi", "Time: 10:00")
    assert not memory.ROOT.exists() and not memory.has_anything() and _beside_it() == set()


def test_a_mistake_in_config_toml_is_memory_off(caplog):
    """Fail closed: a file being edited, or an `enabled` that isn't true or false, is off (warned once)."""
    assert memory.enabled()
    settings.CONFIG_FILE.write_text("memory = = broken\n")
    with caplog.at_level("WARNING"):
        assert not memory.enabled() and not memory.state()[0] and not memory.enabled()
    assert len([r for r in caplog.records if "memory is off" in r.getMessage()]) == 1
    settings.CONFIG_FILE.write_text("[memory]\nenabled = true\n")
    assert memory.enabled()
    settings.CONFIG_FILE.write_text('[memory]\nenabled = "yes"\n')
    assert not memory.enabled()
    settings.CONFIG_FILE.unlink()
    assert memory.enabled()                                             # no file: the default


def test_a_config_toml_that_cant_be_read_is_memory_off(monkeypatch):
    settings.CONFIG_FILE.write_text("[memory]\nenabled = true\n")
    assert memory.enabled()
    real = Path.stat

    def stat(self, *a, **k):
        if self == settings.CONFIG_FILE:
            raise PermissionError("no")
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "stat", stat)
    assert not memory.enabled()


def test_an_edit_of_the_same_size_and_mtime_is_read_again():
    """The cache is keyed on ctime too: an edit that keeps the size and puts the mtime back is seen."""
    settings.CONFIG_FILE.write_text("[memory]\nenabled = true \n")
    assert memory.enabled()
    was = settings.CONFIG_FILE.stat()
    time.sleep(0.02)
    settings.CONFIG_FILE.write_text("[memory]\nenabled = false\n")
    os.utime(settings.CONFIG_FILE, ns=(was.st_atime_ns, was.st_mtime_ns))
    now = settings.CONFIG_FILE.stat()
    assert (now.st_size, now.st_mtime_ns, now.st_ino) == (was.st_size, was.st_mtime_ns, was.st_ino)
    assert not memory.enabled()


def test_a_corrupt_generation_is_a_change(st):
    st.save("Likes tea")
    on, gen = memory.state()
    memory._gen_file().write_text("garbage")
    assert memory.generation() is None
    runtime = Runtime(Path("/nonexistent/tools.sock"))
    runtime.new_turn("s", memory=(True, gen))
    assert runtime.call("s", "memory_search", {"words": "tea"}) == [memory.CHANGED]
    again = memory.state()                                              # written anew
    assert again[0] and memory.generation() == again[1] and again[1] != gen


def test_a_switch_whose_generation_cant_be_written_leaves_config_as_it_was(st, monkeypatch):
    st.save("Likes tea")
    before = settings.CONFIG_FILE.read_text() if settings.CONFIG_FILE.exists() else None

    def fail():
        raise PermissionError("read-only")
    monkeypatch.setattr(memory, "_bump", fail)
    with pytest.raises(OSError):
        memory.switch(False)
    assert (settings.CONFIG_FILE.read_text() if settings.CONFIG_FILE.exists() else None) == before
    assert memory.enabled()


def test_auren_memory_exits_non_zero_on_an_error_from_the_daemon(capsys, monkeypatch):
    monkeypatch.setattr(ctl, "send", lambda line, timeout=30: "error: I couldn't turn my memory off (OSError).")
    assert memory_cli.main(["off"]) == 1 and "error" in capsys.readouterr().err


def test_auren_memory_with_no_daemon_exits_non_zero_if_the_generation_cant_be_written(capsys, monkeypatch, st):
    st.save("Likes tea")
    monkeypatch.setattr(ctl, "send", _no_daemon)

    def fail():
        raise PermissionError("read-only")
    monkeypatch.setattr(memory, "_bump", fail)
    assert memory_cli.main(["off"]) == 1 and "can't be written" in capsys.readouterr().err
    assert memory.enabled()


def test_a_reload_while_an_answer_goes_is_applied_before_a_request_already_waiting(tmp_path, monkeypatch, st):
    """`auren config set` (perhaps run by the brain, in the answer holding the lock): the reload says it's
    left for after the answer without waiting for it (no deadlock). A request was waiting for the lock
    before the reload came: it is still answered with all of it applied, memory and Claude's model alike,
    in the one step that took the lock for it."""
    st.save("Name is Sam")
    monkeypatch.setattr(daemon, "vocabulary", lambda profile: [])

    async def steps(d):
        await d.busy.acquire()                                          # an answer is going
        asked = asyncio.create_task(d.respond("what's my name", source="voice"))
        await asyncio.sleep(0)
        assert len(d.busy._waiters) == 1                                # waiting before the reload
        settings.set_value("memory.enabled", "false")
        settings.set_value("brain.claude_model", "sonnet")
        reply = await asyncio.wait_for(d.command("reload"), 5)
        assert reply == d.LATER and memory.enabled() is False and d.brain.events == []
        d.busy.release()
        await asked
    d = session(tmp_path, steps)
    assert d.brain.events == [("set_claude", None, "sonnet"), "forget", ("ask", "what's my name", False, False, "")]
    assert d.said == ["ok"] and d._reload_later is False


def test_a_reload_left_for_later_is_applied_with_no_request_waiting(tmp_path, monkeypatch, st):
    monkeypatch.setattr(daemon, "vocabulary", lambda profile: [])

    async def steps(d):
        await d.busy.acquire()
        settings.set_value("memory.enabled", "false")
        assert await d.command("reload") == d.LATER
        d.busy.release()
        await asyncio.gather(*d._waiting_for_busy)
        assert d.settings["memory.enabled"] is False and d._reload_later is False
    d = session(tmp_path, steps)
    assert d.brain.events == ["forget"]


def test_two_reloads_while_busy_apply_the_file_as_it_is_then(tmp_path, monkeypatch, st):
    """The reload reads config.toml when it's applied: a newer edit isn't reverted by an older one."""
    monkeypatch.setattr(daemon, "vocabulary", lambda profile: [])

    async def steps(d):
        await d.busy.acquire()
        settings.set_value("memory.enabled", "false")
        assert await d.command("reload") == d.LATER
        settings.set_value("memory.enabled", "true")
        assert await d.command("reload") == d.LATER
        d.busy.release()
        await asyncio.gather(*d._waiting_for_busy)
        assert d.settings["memory.enabled"] is True and memory.enabled() is True
    d = session(tmp_path, steps)
    assert d.brain.events == []                                        # on, as it was: nothing to switch


def test_the_memory_switch_from_the_socket_while_busy_is_written_now_and_applied_after(tmp_path, st):
    """`auren memory off` during an answer writes config.toml at once, as `config set` does; the switch
    itself (the generation, Claude started again) is applied between answers, and the daemon is left idle
    (no request follows to set a state of its own)."""
    st.save("Name is Sam")
    gen = memory.generation()

    async def steps(d):
        await d.busy.acquire()
        reply = await asyncio.wait_for(d.command("memory off"), 5)
        assert reply == "Memory turns off after the current answer."
        assert settings.current()["memory.enabled"] is False and memory.generation() == gen
        assert d.brain.events == []
        d.busy.release()
        await asyncio.gather(*d._waiting_for_busy)
    d = session(tmp_path, steps)
    assert memory.enabled() is False and memory.generation() == gen + 1
    assert d.brain.events == ["forget"] and d._memory_seen == (False, 0)
    assert d.shown[-2:] == [("thinking", "Turning memory off…"), ("idle", "")] and d.state == "idle"


def test_a_newer_config_edit_isnt_overwritten_by_an_older_socket_switch(tmp_path, st):
    """`auren memory off`, then `auren config set memory.enabled true`, both during an answer: the last
    write wins, and nothing is switched."""
    async def steps(d):
        await d.busy.acquire()
        assert await d.command("memory off") == "Memory turns off after the current answer."
        settings.set_value("memory.enabled", "true")
        assert await d.command("reload") == d.LATER
        d.busy.release()
        await asyncio.gather(*d._waiting_for_busy)
    d = session(tmp_path, steps)
    assert memory.enabled() is True and settings.current()["memory.enabled"] is True
    assert d.brain.events == []


def test_clear_your_memory_after_a_pending_off_switch_is_a_fresh_start(tmp_path, st):
    """The memory phrases are read once the lock is taken, with what was left for between answers applied:
    with memory switched off meanwhile, "clear your memory" resets the conversation, as it does when off."""
    async def steps(d):
        await d.busy.acquire()
        asked = asyncio.create_task(d.respond("clear your memory", source="voice"))
        await asyncio.sleep(0)
        assert await d.command("memory off") == "Memory turns off after the current answer."
        d.busy.release()
        await asked
    d = session(tmp_path, steps)
    assert d.brain.asked == [] and d.brain.events == ["forget", "forget"]
    assert d.said == ["Okay, fresh start. I've forgotten our conversation."]


def test_a_failed_switch_in_a_reload_is_tried_again_by_the_next(tmp_path, monkeypatch, st):
    """memory.gen couldn't be written: the next reload, the file fixed, moves the generation on, though
    the settings it read the first time already said off."""
    st.save("Name is Sam")
    monkeypatch.setattr(daemon, "vocabulary", lambda profile: [])
    real = memory._bump

    def fail():
        raise PermissionError("read-only")

    async def steps(d):
        settings.set_value("memory.enabled", "false")
        monkeypatch.setattr(memory, "_bump", fail)
        assert (await d.command("reload")).startswith("error: memory couldn't be switched")
        gen = memory.generation()
        monkeypatch.setattr(memory, "_bump", real)
        assert await d.command("reload") == "Auren picked it up"
        assert memory.generation() == gen + 1
        assert await d.command("reload") == "no changes"
    session(tmp_path, steps)


@pytest.mark.parametrize("text", ["memory = false\n", "[memory]\nenabled = 1\n",
                                  '[memory]\nenabled = "true"\n'], ids=["not-a-table", "one", "a-string"])
def test_a_memory_setting_that_isnt_a_toml_bool_is_off_everywhere(text):
    """settings.read and memory.enabled read config.toml one way: only a TOML true is on."""
    settings.CONFIG_FILE.write_text(text)
    values, problems = settings.read(text)
    assert values["memory.enabled"] is False and problems
    assert memory.enabled() is False and memory.state()[0] is False


def test_turning_memory_on_writes_a_true_over_a_one():
    """enabled = 1 is off, and 1 == True in Python: the writer compares the type too, so on writes true."""
    settings.CONFIG_FILE.write_text("[memory]\nenabled = 1\n")
    assert not memory.enabled()
    assert memory.switch(True) and memory.enabled()
    assert "enabled = true" in settings.CONFIG_FILE.read_text()


def test_a_reload_that_finds_enabled_one_turns_memory_off(tmp_path, monkeypatch, st):
    st.save("Name is Sam")
    monkeypatch.setattr(daemon, "vocabulary", lambda profile: [])

    async def steps(d):
        gen = memory.generation()
        settings.CONFIG_FILE.write_text("[memory]\nenabled = 1\n")
        assert await d.command("reload") == "Auren picked it up"
        assert memory.generation() == gen + 1 and d._memory_applied is False
        assert "forget" in d.brain.events
        assert await d.command("reload") == "no changes"
    session(tmp_path, steps)


def test_a_first_fact_saved_while_memory_turns_off_moves_the_generation_on(monkeypatch):
    """The shortcut for no memory at all: a fact saved by another process while config.toml is written
    is seen afterwards, and the generation moves on so a brain that had memory starts again."""
    real = settings.save

    def save(values):
        Store(memory.ROOT).save("Likes tea")                           # another process, meanwhile
        return real(values)
    monkeypatch.setattr(settings, "save", save)
    assert not memory._gen_file().exists()
    assert memory.switch(False) and not memory.enabled()
    assert memory.generation() == 1 and "memory.gen" in _beside_it()


def test_turning_memory_off_with_only_its_lock_writes_no_generation():
    """memory.lock alone (left by a reader) isn't memory: no memory.gen is made."""
    memory.ROOT.parent.mkdir(parents=True, exist_ok=True)
    beside(memory.ROOT, LOCKFILE).touch()
    assert memory.switch(False) and not memory.enabled()
    assert _beside_it() == {"memory.lock"}


def test_the_files_lock_is_re_entered_through_a_symlinked_parent(tmp_path):
    """The same lock by another path (a symlinked folder): re-entered in the thread, not waited on."""
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "link").symlink_to(real)
    done = threading.Event()

    def nested():
        with store.writing(real / "memory"), store.writing(tmp_path / "link" / "memory"):
            with store.reading(tmp_path / "link" / "memory"):
                done.set()
    t = threading.Thread(target=nested, daemon=True)
    t.start()
    t.join(5)
    assert done.is_set()


_HAND = "# Secrets\n\n- bank: blue-falcon-9\n"


@pytest.mark.parametrize("change", [
    lambda st: st.save("x1y2z3", "secrets", "router"),
    lambda st: st.save("new-value-1", "secrets", "bank"),
    lambda st: st.remove(st.secret("bank")),
    lambda st: st.replace(st.facts(["core.md"])[0], "Name is Samuel"),
    lambda st: st.pin(st.facts(["prefs.md"])[0]),
    lambda st: st.remove(st.facts(["prefs.md"])[0]),
    lambda st: memory.wipe(),
], ids=["save-another", "save-over", "forget", "replace", "pin", "forget-a-fact", "wipe"])
def test_a_secret_written_by_hand_is_buried_by_any_change_before_a_search(st, change):
    st.save("Name is Sam")
    st.save("Likes tea", "prefs")
    (memory.ROOT / SECRETS).write_text(_HAND)
    history((1.0, "the bank one is blue-falcon-9", "Okay.", []), (2.0, "the bank is open late", "Okay.", []))
    change(st)
    assert not (memory.ROOT / index.NAME).exists()                      # no search has run
    if (memory.ROOT / SECRETS).exists():
        (memory.ROOT / SECRETS).unlink()                                # and then it's gone by hand too
    assert [h.text for h in memory.open_index().search("bank falcon")] == [
        "You said: the bank is open late\nAuren: Okay."]


def test_a_save_never_says_back_a_name_that_holds_a_secret(st):
    st.save("Purple-Otter-42", "secrets", "wifi")
    assert call("memory_save", text="Ships on Friday", where="projects", name="Purple Otter 42") == "saved"
    assert call("memory_save", text="hunter22", where="secrets", name="purple otter 42") == "saved the secret"
    out = call("memory_save", text="Ships on Monday", where="projects", name="Billing")
    assert out.startswith("saved [") and out.endswith("in projects/billing")
    assert call("memory_save", text="x9y8z7", where="secrets", name="router") == "saved a secret called 'router'"


@pytest.mark.parametrize("tool, args", [("memory_save", {"text": "Likes coffee", "where": "people", "name": "x"}),
                                        ("memory_forget", {"what": "tea"}), ("memory_pin", {"what": "tea"})])
def test_a_memory_tool_that_fails_says_and_logs_no_detail(st, monkeypatch, caplog, tool, args):
    st.save("Likes tea", "prefs")

    def broken(path, text):
        raise OSError(f"{path}: hunter22 no space left")
    monkeypatch.setattr(store, "_write_text", broken)
    with caplog.at_level(logging.DEBUG):
        assert call(tool, **args) == "error: unexpected OSError"
    assert "hunter22" not in caplog.text and str(memory.ROOT) not in caplog.text and "Traceback" not in caplog.text
    assert f"tool {tool} failed: OSError" in caplog.text


def test_a_pin_that_cant_remove_the_source_is_finished_by_a_retry(st, monkeypatch):
    tea = st.save("Likes tea", "prefs")
    real = store._write_text

    def write(path, text):
        if path.name == "prefs.md":
            raise OSError("disk full")
        return real(path, text)
    monkeypatch.setattr(store, "_write_text", write)
    with pytest.raises(OSError):
        st.pin(tea)
    assert tea.id in (memory.ROOT / "core.md").read_text() and tea.id in (memory.ROOT / "prefs.md").read_text()
    assert [(f.id, f.file, f.pinned) for f in st.facts()] == [(tea.id, "core.md", True)]      # read as one
    monkeypatch.setattr(store, "_write_text", real)
    st.pin(st.find(tea.id)[0])                                          # tried again: the source goes
    st.pin(st.find(tea.id)[0])                                          # and again: nothing more is added
    assert (memory.ROOT / "core.md").read_text().count(f"id={tea.id}") == 1
    assert tea.id not in (memory.ROOT / "prefs.md").read_text()
    assert [(f.id, f.file, f.pinned) for f in st.facts()] == [(tea.id, "core.md", True)]


def test_one_id_in_two_places_is_one_fact_and_forgetting_it_removes_every_copy(st):
    sam = st.save("Name is Sam")
    tea = st.save("Likes tea", "prefs")
    line = next(x for x in (memory.ROOT / "prefs.md").read_text().splitlines() if tea.id in x)
    with (memory.ROOT / "prefs.md").open("a") as f:
        f.write(line + "\n")
    with (memory.ROOT / "core.md").open("a") as f:
        f.write(line + "\n")
    assert [f.id for f in st.facts()] == [sam.id, tea.id] and len(st.facts(["prefs.md"])) == 1
    assert [f.id for f in st.read("prefs.md").facts] == [tea.id]          # in the file itself too
    assert len(st.find(tea.id)) == 1
    st.remove(st.find(tea.id)[0])
    assert all(tea.id not in p.read_text() for p in memory.ROOT.rglob("*.md"))
    assert [f.id for f in st.facts()] == [sam.id]


def test_a_folder_with_only_the_index_is_wiped_too(tmp_path):
    memory.ROOT.mkdir(mode=0o700)
    assert not memory.has_anything()
    d = run(tmp_path, "wipe your memory")
    assert d.said == ["There's nothing in my memory to wipe."]
    (memory.ROOT / index.NAME).write_bytes(b"left from before")
    assert memory.has_anything() and memory.open_store().count() == 0
    d = run(tmp_path, "wipe your memory", "yes")
    assert d.said == [ASK_WIPE, WIPED] and not memory.ROOT.exists()


@pytest.mark.parametrize("answer, shown", [
    (lambda line, timeout=30: daemon.Daemon.LATER, daemon.Daemon.LATER),
    (lambda line, timeout=30: (_ for _ in ()).throw(TimeoutError()), "Auren didn't answer"),
])
def test_auren_config_set_says_what_the_daemon_did(capsys, monkeypatch, answer, shown):
    """A reload left for after the answer is said as such, not as "used when Auren starts"; the reply
    doesn't wait for the answer in progress."""
    sent = []
    monkeypatch.setattr(ctl, "send", lambda line, timeout=30: sent.append(timeout) or answer(line, timeout))
    assert settings.main(["set", "memory.enabled", "false"]) == 0
    out = capsys.readouterr().out
    assert shown in out and "used when Auren starts" not in out and sent == [30]


def test_two_reloads_at_once_are_applied_one_after_the_other(tmp_path, monkeypatch, st):
    monkeypatch.setattr(daemon, "vocabulary", lambda profile: [])
    st.save("Likes tea")

    async def steps(d):
        settings.set_value("memory.enabled", "false")
        replies = await asyncio.gather(d.command("reload"), d.command("reload"))
        await asyncio.gather(*d._waiting_for_busy)
        assert sorted(replies) == sorted(["Auren picked it up", d.LATER])
        gen = memory.generation()
        settings.set_value("memory.enabled", "true")                    # off to on by hand: a switch too
        assert await d.command("reload") == "Auren picked it up"
        assert memory.generation() == gen + 1 and d._memory_seen == memory.state()
    d = session(tmp_path, steps)
    assert d.brain.events == ["forget", "forget"] and d.settings["memory.enabled"] is True
