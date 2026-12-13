import pytest
from PIL import Image, ImageDraw

from auren.hands import spotify as sp

GREEN = (30, 215, 96)
WHICH = sp._which


@pytest.fixture(autouse=True)
def desktop_app(monkeypatch):
    """The desktop app's path, unless a test says otherwise (this machine may have the web app)."""
    monkeypatch.setattr(sp, "_which", lambda: "app")


def page(w=800, h=600, disc=(600, 120, 24), strip=True):
    img = Image.new("RGB", (w, h), (18, 18, 18))
    d = ImageDraw.Draw(img)
    cx, cy, r = disc
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=GREEN)
    d.polygon([(cx - 8, cy - 12), (cx - 8, cy + 12), (cx + 12, cy)], fill=(0, 0, 0))     # the play triangle
    d.rectangle([20, 200, 300, 212], fill=GREEN)                                         # green text: not round
    if strip:
        d.rectangle([0, h - 24, w, h], fill=GREEN)                                       # "Playing on …" strip
    return img


def test_green_button_found_by_colour_not_position():
    assert sp.find_green_button(page(disc=(600, 120, 24))) == pytest.approx((600, 120), abs=2)
    assert sp.find_green_button(page(disc=(300, 250, 30))) == pytest.approx((300, 250), abs=2)


def test_green_button_ignores_text_and_bottom_strip():
    assert sp.find_green_button(page(disc=(600, 450, 24))) is None         # lower half: the player bar's area
    assert sp.find_green_button(Image.new("RGB", (800, 600), (18, 18, 18))) is None


def fake_player(monkeypatch, tracks):
    """now_playing() walks through `tracks`; opened links and clicks are recorded."""
    log = {"uris": [], "clicks": 0}
    states = iter(tracks)
    last = {}

    def now():
        last.update(next(states, last))
        return dict(last)
    monkeypatch.setattr(sp, "ensure_running", lambda: None)
    monkeypatch.setattr(sp, "now_playing", now)
    monkeypatch.setattr(sp, "open_uri", lambda u: log["uris"].append(u))
    monkeypatch.setattr(sp, "_click_top_result", lambda: log.__setitem__("clicks", log["clicks"] + 1) or True)
    monkeypatch.setattr(sp.time, "sleep", lambda s: None)
    return log


def song(title, artist, status="Playing"):
    return {"status": status, "title": title, "artist": artist, "album": "", "track": f"/t/{title}"}


def test_play_searches_by_link_clicks_once_and_reports_the_new_track(monkeypatch):
    log = fake_player(monkeypatch, [song("Old", "A"), song("Old", "A"), song("Bogakoi Bogoli", "Zubeen Garg")])
    out = sp.act("play", "Zubeen Garg Bogakoi Bogoli")
    assert log["uris"] == ["spotify:search:Zubeen%20Garg%20Bogakoi%20Bogoli"]
    assert log["clicks"] == 1
    assert "Bogakoi Bogoli by Zubeen Garg" in out and not out.startswith("error")


def test_play_does_not_claim_success_when_nothing_changed(monkeypatch):
    fake_player(monkeypatch, [song("Old", "A")])
    out = sp.act("play", "Zubeen Garg")
    assert out.startswith("error") and "still" in out


def test_play_same_song_already_on_counts_when_it_matches_the_query(monkeypatch):
    fake_player(monkeypatch, [song("Dilruba Dilnasheen", "Rito Riba")])
    assert not sp.act("play", "dilruba dilnasheen").startswith("error")


def test_play_without_a_button_says_so(monkeypatch):
    fake_player(monkeypatch, [song("Old", "A")])
    monkeypatch.setattr(sp, "_click_top_result", lambda: False)
    t = iter(range(0, 100, 5))
    monkeypatch.setattr(sp.time, "time", lambda: next(t))
    assert "no Top result play button" in sp.act("play", "x")


def test_bad_input():
    with pytest.raises(sp.SpotifyError):
        sp.act("play", "")
    with pytest.raises(sp.SpotifyError):
        sp.open_uri("https://evil.example")
    with pytest.raises(sp.SpotifyError):
        sp.act("dance")


def test_now_playing_when_closed(monkeypatch):
    monkeypatch.setattr(sp, "running", lambda: False)
    assert sp.now_playing() == {}
    assert sp.act("now_playing") == "nothing is loaded in Spotify"


def test_play_says_so_when_something_else_started(monkeypatch):
    fake_player(monkeypatch, [song("Old", "A"), song("Old", "A"), song("Some Playlist Song", "Somebody")])
    out = sp.act("play", "Zubeen Garg Bogakoi Bogoli")
    assert "doesn't look like" in out and "Top result" not in out


def test_play_an_artist_counts_by_artist_name(monkeypatch):
    fake_player(monkeypatch, [song("Old", "A"), song("Old", "A"), song("Mayabini", "Zubeen Garg")])
    assert "Top result for 'Zubeen Garg'" in sp.act("play", "Zubeen Garg")


def test_search_link_escapes_slashes(monkeypatch):
    log = fake_player(monkeypatch, [song("Old", "A"), song("Old", "A"), song("Thunderstruck", "AC/DC")])
    sp.act("play", "AC/DC")
    assert log["uris"] == ["spotify:search:AC%2FDC"]
    assert sp._URI.match(log["uris"][0])


def test_spotify_play_is_hidden_without_mouse_control():
    from auren.integrations import INTEGRATIONS
    assert "spotify_play" in INTEGRATIONS["screen"].tools


# --- which Spotify ------------------------------------------------------------------------------------------

APP = {"name": "Spotify", "id": "spotify"}
WEBAPP = {"name": "Spotify", "id": "Spotify", "url": "https://open.spotify.com/", "wmclass": "chrome-open.spotify.com__-Default"}


def installed(monkeypatch, apps=(), webapps=(), running=False):
    from auren.hands import desktop
    profile = type("P", (), {"static": lambda self: {"apps": {"apps": list(apps), "webapps": list(webapps), "tuis": []}}})
    monkeypatch.setattr(desktop, "Profile", profile)
    monkeypatch.setattr(sp, "running", lambda: running)
    monkeypatch.setattr(sp, "_which", WHICH)          # the real one, not the fixture's


@pytest.mark.parametrize("apps, webapps, running, want", [
    ([APP], [WEBAPP], False, "app"),        # both: the app does more (links, MPRIS)
    ([], [WEBAPP], False, "web"),
    ([], [WEBAPP], True, "app"),            # the app is running after all (installed some other way)
    ([APP], [], False, "app"),
])
def test_the_app_is_used_when_there_is_one_else_the_web_player(monkeypatch, apps, webapps, running, want):
    installed(monkeypatch, apps, webapps, running)
    assert sp._which() == want


def test_without_either_it_says_spotify_is_not_installed(monkeypatch):
    other = {"name": "YT Music", "id": "YT Music", "url": "https://music.youtube.com/"}
    installed(monkeypatch, [], [other])
    with pytest.raises(sp.SpotifyError, match="isn't installed"):
        sp._which()


def test_the_app_itself_is_started_not_the_web_app_of_the_same_name(monkeypatch):
    from auren.hands import desktop
    installed(monkeypatch, [APP], [WEBAPP])
    started = []
    monkeypatch.setattr(desktop, "spawn", started.append)
    monkeypatch.setattr(desktop, "hide_scratchpad", lambda: started.append("scratchpad hidden"))
    sp._start_app()
    assert started == ["scratchpad hidden", ["uwsm-app", "--", "spotify.desktop"]]


def test_on_macos_it_is_always_the_app_started_the_mac_way(monkeypatch):
    from auren.hands import desktop
    monkeypatch.setattr(sp.sys, "platform", "darwin")
    monkeypatch.setattr(sp, "_which", WHICH)
    monkeypatch.setattr(sp, "running", lambda: False)
    monkeypatch.setattr(desktop, "Profile", lambda: pytest.fail("the Linux app list isn't read on a Mac"))
    launched = []
    monkeypatch.setattr(desktop, "launch_app", launched.append)
    assert sp._which() == "app"
    sp._start_app()
    assert launched == ["Spotify"]


# --- the web player -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("title, want", [
    ("Fan Season • Unmade Bed", ("Fan Season", "Unmade Bed")),
    ("Bohemian Rhapsody - Remastered 2011 • Queen", ("Bohemian Rhapsody - Remastered 2011", "Queen")),
    ("PARTY - Club Beats - playlist by maxba | Spotify", None),
    ("Song - Spotify Singles • Artist", ("Song - Spotify Singles", "Artist")),
    ("Spotify - Web Player: Listen to Music, Podcasts, and Audiobooks Online", None),
    ("", None),
])
def test_the_window_title_says_what_plays(title, want):
    assert sp._playing(title) == want


class WebPlayer:
    """The web app's window: its title follows the keys sent to it. Shift+Enter plays `plays` once the quick search
    has had `ready` presses (the first ones come before the matches are in)."""

    def __init__(self, monkeypatch, title="Spotify - Web Player: Listen to Music", plays="Song • Artist", ready=1):
        from auren.hands import screen
        self.title, self.plays, self.ready = title, plays, ready
        self.log = []
        monkeypatch.setattr(sp, "_which", lambda: "web")
        monkeypatch.setattr(sp, "_web_window", lambda: {"address": "0xw", "title": self.title, "at": (10, 20),
                                                        "size": (1000, 500), "workspace": {"id": 5}})
        monkeypatch.setattr(screen, "focus", lambda a: self.log.append(("focus", a)))
        monkeypatch.setattr(screen, "hover", lambda x, y: self.log.append(("hover", x, y)))
        monkeypatch.setattr(screen, "keys_ready", lambda: self.log.append("keys_ready"))
        monkeypatch.setattr(screen, "paste_after", lambda combo, text: self.log.append((combo, text)))
        monkeypatch.setattr(screen, "press_code", self.press)
        monkeypatch.setattr(sp.time, "sleep", lambda s: None)

    def press(self, combo):
        self.log.append(combo)
        if combo == "shift+enter":
            self.ready -= 1
            if self.ready <= 0 and self.plays:
                self.title = self.plays

    @property
    def presses(self):
        return self.log.count("shift+enter")


def test_the_web_player_plays_the_first_match_of_its_quick_search(monkeypatch):
    p = WebPlayer(monkeypatch, plays="Thunderstruck • AC/DC")
    out = sp.act("play", "  thunderstruck   ACDC ")
    assert p.log == [("focus", "0xw"), ("hover", 18, 270), "keys_ready", ("ctrl+k", "thunderstruck ACDC"),
                     "shift+enter", "escape"]          # pressed once: it is checked before pressing again
    assert out == "now playing in Spotify's web player: Thunderstruck by AC/DC, the first match for 'thunderstruck ACDC'"


def test_shift_enter_is_pressed_again_until_the_matches_are_in(monkeypatch):
    p = WebPlayer(monkeypatch, plays="Fan Season • Unmade Bed", ready=2)
    out = sp.act("play", "lofi beats")
    assert p.presses == 2 and p.log[-1] == "escape"
    assert "Fan Season by Unmade Bed" in out and "playlist or album" in out      # a playlist's first song


def test_nothing_playing_after_it_all_is_an_error_and_the_box_is_closed(monkeypatch):
    p = WebPlayer(monkeypatch, plays="")
    out = sp.act("play", "zzqx")
    assert out.startswith("error: Spotify's web player didn't start anything for 'zzqx'") and "log in" in out
    assert p.presses == 4 and p.log[-1] == "escape"
    assert p.log.count(("ctrl+k", "zzqx")) == 2 and p.log.count("escape") == 2      # closed, typed again


def test_words_lost_on_the_way_get_a_second_go(monkeypatch):
    p = WebPlayer(monkeypatch, plays="Hells Bells • AC/DC", ready=3)     # the first two presses found no box
    assert sp.act("play", "hells bells").startswith("now playing in Spotify's web player: Hells Bells by AC/DC")
    assert p.log.count(("ctrl+k", "hells bells")) == 2 and p.presses == 3


def test_what_already_plays_and_matches_is_not_started_over(monkeypatch):
    p = WebPlayer(monkeypatch, title="Thunderstruck • AC/DC", plays="Thunderstruck • AC/DC")
    out = sp.act("play", "thunderstruck")
    assert p.presses == 0 and out == "Spotify's web player is already playing Thunderstruck by AC/DC"


def test_one_shared_word_is_not_what_was_asked_for(monkeypatch):
    p = WebPlayer(monkeypatch, title="Love Story • Taylor Swift", plays="Love Me Do • The Beatles")
    assert sp.act("play", "Love Me Do Beatles").startswith("now playing in Spotify's web player: Love Me Do by The Beatles")
    assert p.presses == 1


def test_a_song_ending_before_the_press_is_not_the_match(monkeypatch):
    p = WebPlayer(monkeypatch, title="Fan Season • Unmade Bed", plays="")       # the search finds nothing
    monkeypatch.setattr(sp.screen, "paste_after", lambda combo, text: setattr(p, "title", "Next Song • Unmade Bed"))
    out = sp.act("play", "zzqx")                        # the playlist moved on while the matches loaded
    assert out.startswith("error: Spotify's web player is still playing Next Song by Unmade Bed")


def test_a_song_still_playing_is_not_called_the_match(monkeypatch):
    p = WebPlayer(monkeypatch, title="Fan Season • Unmade Bed", plays="Fan Season • Unmade Bed")
    out = sp.act("play", "lofi beats")          # the same playlist again, or no match: it can't tell which
    assert out.startswith("error: Spotify's web player is still playing Fan Season by Unmade Bed: either that is")
    assert p.presses == 4


def test_while_something_plays_it_switches_to_the_new_song(monkeypatch):
    WebPlayer(monkeypatch, title="Fan Season • Unmade Bed", plays="Thunderstruck • AC/DC")
    assert sp.act("play", "thunderstruck").startswith("now playing in Spotify's web player: Thunderstruck by AC/DC")


def test_search_shows_the_matches_without_playing(monkeypatch):
    p = WebPlayer(monkeypatch)
    assert sp.act("search", "party").endswith("showing the matches for 'party' (none of them was started)")
    assert p.presses == 0 and ("ctrl+k", "party") in p.log


def test_now_playing_and_links_in_the_web_player(monkeypatch):
    p = WebPlayer(monkeypatch, title="Thunderstruck • AC/DC")
    assert sp.act("now_playing") == "playing: Thunderstruck by AC/DC"
    p.title = "PARTY - Club Beats - playlist by maxba | Spotify"
    assert sp.act("now_playing") == "nothing is playing in Spotify's web player"
    with pytest.raises(sp.SpotifyError, match="can't open spotify: links"):
        sp.act("open", "spotify:track:abc")


def test_the_web_player_is_started_when_it_is_not_open(monkeypatch):
    from auren.hands import desktop, screen
    installed(monkeypatch, [], [dict(WEBAPP, flags=["--profile-directory=Default"])])
    wins = [{"address": "0xb", "class": "chrome", "title": "Spotify - Web Player"}]
    started, log = [], []

    def spawn(cmd):
        started.append(cmd)
        wins.append({"address": "0xn", "class": "chrome-open.spotify.com__-Default", "title": "Spotify - Web Player",
                     "workspace": {"id": 1}, "at": (0, 0), "size": (800, 600)})
    monkeypatch.setattr(desktop, "spawn", spawn)
    monkeypatch.setattr(desktop, "windows", lambda: list(wins))
    monkeypatch.setattr(desktop, "hide_scratchpad", lambda: False)
    monkeypatch.setattr(screen, "focus", log.append)
    monkeypatch.setattr(screen, "hover", lambda x, y: None)
    monkeypatch.setattr(sp.time, "sleep", lambda s: None)
    assert sp._web_open()["address"] == "0xn"
    assert started == [["omarchy-launch-webapp", "https://open.spotify.com/", "--profile-directory=Default"]] and log == ["0xn"]


def test_a_web_player_in_the_scratchpad_is_not_typed_into(monkeypatch):
    WebPlayer(monkeypatch)
    monkeypatch.setattr(sp, "_web_window", lambda: {"address": "0xw", "title": "t", "at": (0, 0), "size": (9, 9),
                                                    "workspace": {"address": "special:scratchpad",
                                                                  "type": "special", "name": "special:scratchpad"}})
    with pytest.raises(sp.SpotifyError, match="scratchpad"):
        sp.act("play", "x")
