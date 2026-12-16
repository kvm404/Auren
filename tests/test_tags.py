"""How tags are written and how Discord's message box shows them (hands/tags.py)."""

import pytest

from auren.hands import tags


def said(text):
    return [t.said for t in tags.parse(text)[1::2]]


@pytest.mark.parametrize(("text", "who"), [
    ("@[Mira] can you check", ["Mira"]),
    ("can you check @[Mira]", ["Mira"]),
    ("hey @[Ann Roy] and @sam, look", ["Ann Roy", "sam"]),
    ("thanks @mira. See you", ["mira"]),
    ("(@sam_99) joins", ["sam_99"]),
    ("@everyone standup now", ["everyone"]),
    ("\\@everyone still pings, so it is a tag", ["everyone"]),
    ("ping @[@sam] not the other @[&Sam]", ["sam", "Sam"]),
])
def test_what_counts_as_a_tag(text, who):
    assert said(text) == who


@pytest.mark.parametrize("text", [
    "mail sam@example.com about it",
    "run `@pytest.fixture` first",
    "```\n@Override\n```",
    "see https://example.com/@sam/post",
    "install @types/node",
    "meet @ 5pm",
    "it's \\@sam's file",
])
def test_an_at_sign_that_tags_nobody_stays_as_written(text):
    assert said(text) == []
    assert tags.shown(tags.parse(text)) == text.replace("\\@", "@")


def test_a_name_in_brackets_keeps_the_text_around_it():
    parts = tags.parse("hi @[Ann Roy], it's @sam.")
    assert [parts[0], parts[2], parts[4]] == ["hi ", ", it's ", "."]
    assert tags.shown(parts) == "hi @Ann Roy, it's @sam."


def test_a_box_holds_the_message_only_with_every_tag_picked():
    parts = tags.parse("@[sam] and @[mods] look")
    parts[1].name, parts[1].username = "Sam", "sam123"
    parts[3].name = "Mods"
    done = "\ufeff@Sam\nsam123\n\ufeff\n and @Mods\n\ufeff\n look"
    assert tags.reads(done, parts)
    assert tags.picked(done) == [("Sam", "sam123"), ("Mods", "")]
    assert not tags.reads("@Sam and @Mods look", parts)                      # typed, not picked: no tag
    assert not tags.reads(done.replace("sam123", "sam999"), parts)           # another Sam
    assert not tags.reads(done + " now", parts)
    assert tags.reads(done.replace("@Sam\n", "@Sam \n:video_game:\n"), parts)    # their name drawn otherwise: still them


@pytest.mark.parametrize(("label", "who"), [
    ("Ann Roy annroy", ("Ann Roy", "annroy")),
    ("Sam sam_99", ("Sam", "sam_99")),
    ("Helper Bot#1234", ("Helper", "Bot#1234")),
    ("@Mods Notify users with this role who have permission to view this channel.", ("Mods", "")),
    ("@everyone Notify everyone who has permission to view this channel.", ("everyone", "")),
    ("@time Refer to a time or date", None),
])
def test_an_entry_of_discords_list(label, who):
    assert tags.option(label) == who


@pytest.mark.parametrize(("text", "presses"), [
    ("hello", 5),
    ("a\nb", 3),
    ("👍🏽", 1),                 # a skin tone
    ("👨‍👩‍👧", 1),             # joined into one family
    ("🇮🇳🇯🇵", 2),              # two flags
    ("❤️", 1),
    ("नमस्ते", 3),               # न म स्ते
])
def test_one_press_of_an_arrow_for_each_character_a_reader_sees(text, presses):
    assert tags.steps(text) == presses
