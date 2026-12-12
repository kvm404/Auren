import time
from pathlib import Path

from auren.profile import Profile


def profile(**static) -> Profile:
    p = Profile(cache=Path("/nonexistent/profile-static.json"))
    p._static, p._checked = static, time.monotonic()
    return p


def cmd(route, args="", summary="x"):
    return {"route": route, "args": args, "summary": summary, "sudo": False}


COMMANDS = [cmd("omarchy agent look app", "[--keys Down] [--theme <name|dir>]", "Screenshot a program"),
            cmd("omarchy dev theme preview", "[theme-name]", "Preview a palette"),
            cmd("omarchy restart btop", "", "Reload btop, used by the theme switching"),
            cmd("omarchy theme list", "[--folders]", "List available themes"),
            cmd("omarchy theme set", "<theme-name>", "Apply an Omarchy theme"),
            cmd("omarchy theme bg next", "", "Cycle to the next background"),
            cmd("omarchy font set", "<font-name>", "Set the system monospace font"),
            cmd("omarchy audio source switch", "[next|previous]", "Cycle to the next media source")]


def routes(text: str) -> list[str]:
    return [line.split("  # ")[0] for line in text.splitlines()]


def test_a_command_whose_name_has_the_word_comes_before_one_that_only_mentions_it():
    out = Profile.lookup(profile(omarchy_commands=COMMANDS), "commands", "theme")
    assert routes(out) == ["omarchy theme list [--folders]", "omarchy theme set <theme-name>", "omarchy theme bg next",
                           "omarchy dev theme preview [theme-name]", "omarchy agent look app [--keys Down] [--theme <name|dir>]",
                           "omarchy restart btop"]
    assert routes(profile(omarchy_commands=COMMANDS).lookup("commands", "set theme"))[0] == "omarchy theme set <theme-name>"


def test_the_order_of_other_rows_stays_as_it_was():
    p = profile(keybindings=[{"keys": "SUPER + B", "action": "Browser"}, {"keys": "SUPER + A", "action": "Browser tab"}],
                shell={"aliases": [{"name": "zz", "value": "git status"}, {"name": "aa", "value": "git diff"}],
                       "functions": ["zeta", "alpha"]},
                packages=["zsh", "bash", "fish"])
    assert p.lookup("keys", "browser") == "SUPER + B → Browser\nSUPER + A → Browser tab"
    assert p.lookup("aliases", "git") == "zz = git status\naa = git diff"
    assert p.lookup("functions", "") == "zeta\nalpha"
    assert p.lookup("packages", "sh") == "zsh\nbash\nfish"
    assert profile(omarchy_commands=COMMANDS).lookup("commands", "").splitlines()[0].startswith("omarchy agent look app")


def test_the_limit_and_the_count_of_the_rest_still_apply():
    p = profile(packages=[f"pkg{i}" for i in range(25)])
    assert p.lookup("packages", "pkg").endswith("pkg19\n… 5 more")
    assert profile(omarchy_commands=COMMANDS).lookup("commands", "theme", limit=2).endswith("\n… 4 more")


def test_with_no_row_having_every_word_the_closest_rows_are_shown():
    p = profile(apps={"apps": [{"id": "code", "name": "Visual Studio Code"}, {"id": "as", "name": "Android Studio"},
                               {"id": "spotify", "name": "Spotify"}], "webapps": [], "tuis": []})
    out = p.lookup("apps", "vizual studio")
    assert out == ("No apps match all of 'vizual studio'. Closest:\n"
                   "Visual Studio Code (id code)\nAndroid Studio (id as)")


def test_only_the_rows_with_the_most_words_are_the_closest():
    p = profile(packages=["alpha-beta", "alpha", "beta-tools", "gamma"])
    assert p.lookup("packages", "alpha beta gamma-x") == "No packages match all of 'alpha beta gamma-x'. Closest:\nalpha-beta"
    assert p.lookup("packages", "alpha gamma-x") == "No packages match all of 'alpha gamma-x'. Closest:\nalpha-beta\nalpha"


def test_the_closest_rows_respect_the_limit():
    p = profile(packages=[f"tool{i}" for i in range(25)])
    out = p.lookup("packages", "tool nothing")
    assert out.startswith("No packages match all of 'tool nothing'. Closest:\ntool0\n") and out.endswith("tool19\n… 5 more")


def test_words_that_say_nothing_never_pull_rows_in():
    p = profile(omarchy_commands=[cmd("omarchy font set", "<font-name>", "Set the system monospace font"),
                                  cmd("omarchy launch browser", "", "Open the browser for you"),
                                  cmd("omarchy toggle nightlight", "", "Switch the night light")])
    # "change", "the", "please" and "start" are generic; "to" and "me" are too short: nothing left to match on
    assert p.lookup("commands", "change") == "No commands match 'change'."
    assert p.lookup("commands", "change the") == "No commands match 'change the'."
    assert p.lookup("commands", "please start to me") == "No commands match 'please start to me'."
    # a generic word beside a real one doesn't count towards the closest rows
    assert p.lookup("commands", "change wallpaper") == "No commands match 'change wallpaper'."
    assert p.lookup("commands", "launch wallpaper") == "No commands match 'launch wallpaper'."
    assert p.lookup("commands", "zzz") == "No commands match 'zzz'."


def test_a_query_that_matches_all_its_words_is_not_widened():
    p = profile(omarchy_commands=COMMANDS)
    assert routes(p.lookup("commands", "font set")) == ["omarchy font set <font-name>"]
    assert "Closest" not in p.lookup("commands", "theme")


def test_secrets_are_masked_in_the_closest_rows_too():
    p = profile(shell={"aliases": [{"name": "deploy", "value": "API_KEY=hunter2hunter2 run"}], "functions": []})
    exact = p.lookup("aliases", "deploy")
    near = p.lookup("aliases", "deploy zzzz")
    assert "hunter2" not in exact and "hunter2" not in near
    assert near == "No aliases match all of 'deploy zzzz'. Closest:\ndeploy = API_KEY=[redacted] run"


def test_a_secret_in_the_query_never_comes_back_in_any_message():
    p = profile(shell={"aliases": [{"name": "deploy", "value": "run"}], "functions": []},
                omarchy_commands=COMMANDS, packages=["alpha"])
    for topic, query in (("aliases", "deploy API_KEY=hunter2hunter2"),         # the closest rows' header
                         ("packages", "zzzz API_KEY=hunter2hunter2"),          # the no-match message
                         ("aliases", "run --token hunter2hunter2"),            # a flag shape
                         ("commands", "https://me:hunter2hunter2@example.com")):
        out = p.lookup(topic, query)
        assert "hunter2" not in out and "[redacted]" in out, (topic, out)
    assert p.lookup("aliases", "deploy API_KEY=hunter2hunter2").startswith(
        "No aliases match all of 'deploy API_KEY=[redacted]")
    assert p.lookup("packages", "zzzz API_KEY=hunter2hunter2").startswith("No packages match 'zzzz API_KEY=[redacted]")
    assert "hunter2" not in p.lookup("nothing API_KEY=hunter2hunter2")                  # an unknown topic is echoed too
    assert "hunter2" not in profile(packages={"error": "failed with PASSWORD=hunter2hunter2"}).lookup("packages")


def test_only_the_name_of_a_command_counts_not_its_arguments():
    """`agent look app` has --theme among its arguments: it isn't a theme command."""
    p = profile(omarchy_commands=COMMANDS)
    assert routes(p.lookup("commands", "theme", limit=1))[0] == "omarchy theme list [--folders]"
    assert routes(p.lookup("commands", "theme"))[-2:] == ["omarchy agent look app [--keys Down] [--theme <name|dir>]",
                                                          "omarchy restart btop"]
    assert routes(p.lookup("commands", "theme --folders")) == ["omarchy theme list [--folders]"]    # all words, arguments too
    far = profile(omarchy_commands=[cmd("omarchy look", "[--theme <name|dir>]", "Look at a program"),
                                    cmd("omarchy some long group theme set", "<name>", "Apply a theme")])
    assert routes(far.lookup("commands", "theme", limit=1))[0] == "omarchy some long group theme set <name>"


def test_the_closest_rows_put_the_ones_with_the_word_in_their_name_first():
    p = profile(omarchy_commands=COMMANDS)
    closest = p.lookup("commands", "theme typo", limit=1)
    assert closest.startswith("No commands match all of 'theme typo'. Closest:\nomarchy theme list [--folders]  # ")
    rest = routes(p.lookup("commands", "theme typo").split("\n", 1)[1])
    assert rest[:3] == ["omarchy theme list [--folders]", "omarchy theme set <theme-name>", "omarchy theme bg next"]
    assert rest[-2:] == ["omarchy agent look app [--keys Down] [--theme <name|dir>]", "omarchy restart btop"]
    # best score first (the rows with both words), then the name
    two = profile(omarchy_commands=[cmd("omarchy dev reload", "", "Reload the font and theme"),
                                    cmd("omarchy theme set", "<theme-name>", "Apply a theme"),
                                    cmd("omarchy font set", "<font-name>", "Set the font"),
                                    cmd("omarchy font theme sync", "", "Match the font to the theme")])
    assert routes(two.lookup("commands", "theme font typo").split("\n", 1)[1]) == [
        "omarchy font theme sync", "omarchy dev reload"]


def test_a_word_said_again_doesnt_count_again():
    p = profile(packages=["alpha", "beta-gamma"])
    # "alpha" three times is still one word: the row with two different words is the closest
    assert p.lookup("packages", "alpha alpha alpha beta gamma typo") == (
        "No packages match all of 'alpha alpha alpha beta gamma typo'. Closest:\nbeta-gamma")
