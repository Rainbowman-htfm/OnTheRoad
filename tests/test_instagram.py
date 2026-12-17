"""The weekend for Instagram: the same concerts as the bot's weekend posts, cards and caption in French."""

from datetime import date

import httpx
from PIL import Image

from integrations import bot, instagram

THURSDAY = date(2026, 12, 10)


def concert(day: str, band: str = "DVM Spero", **event: object) -> dict:
    return {
        "band": {"name": band, "genres": ["Metal"]},
        "event": {
            "startDate": day,
            "eventStatus": "https://schema.org/EventScheduled",
            "location": {"name": "Supersonic", "address": {"addressLocality": "Paris"}},
            "performer": {"name": band},
            **event,
        },
    }


EVENTS = [
    concert("2026-12-11T20:30:00+01:00", performer={"sameAs": ["https://www.instagram.com/dvmspero/?hl=fr"]}),
    concert("2026-12-12", "Damantra", isAccessibleForFree=True),
    concert("2026-12-13T19:00:00+01:00", "Encounters", offers={"availability": "https://schema.org/SoldOut"}),
    concert("2026-12-12T20:00:00+01:00", "Gone", eventStatus="https://schema.org/EventCancelled"),
    concert("2026-12-18T20:00:00+01:00", "Next week"),
]


def test_same_concerts_as_the_bots_weekend_posts():
    entries = bot.period_concerts(EVENTS, THURSDAY, "weekend")
    assert [entry["band"]["name"] for entry in entries] == ["DVM Spero", "Damantra", "Encounters"]


def test_caption_by_day_with_details_mentions_and_hashtags():
    text = instagram.caption(bot.period_concerts(EVENTS, THURSDAY, "weekend"))
    assert text.startswith("Ce week-end, les concerts des groupes suivis par On the Road\n\nVendredi 11 décembre")
    assert "Vendredi 11 décembre\n• DVM Spero @dvmspero — Supersonic, Paris, 20h30" in text
    assert "Samedi 12 décembre\n• Damantra — Supersonic, Paris, gratuit" in text  # no time announced
    assert "• Encounters — Supersonic, Paris, 19h, complet" in text
    assert text.endswith("lien en bio.\n\n#Metal #Paris")


def test_long_caption_cut_and_hashtags_capped():
    many = [
        concert(
            "2026-12-11T20:00:00+01:00", f"Band {n} " + "x" * 80, location={"address": {"addressLocality": f"City{n}"}}
        )
        for n in range(40)
    ]
    for entry in many:
        entry["event"]["location"]["name"] = "Venue"
    text = instagram.caption(many)
    assert len(text) <= instagram.MAX_CAPTION and "Et d'autres concerts sur le site." in text
    assert len(text.splitlines()[-1].split()) == instagram.MAX_HASHTAGS


def test_at_most_20_accounts_mentioned():
    week = [
        concert("2026-12-11T20:00:00+01:00", f"Band {n}", performer={"url": f"https://www.instagram.com/band{n}/"})
        for n in range(25)
    ]
    text = instagram.caption(week)
    assert "Band 19 @band19, Band 20, Band 21" in text  # the next ones by name only


def test_instagram_handle_from_the_bands_links():
    def handle(*urls: str) -> str:
        return instagram.instagram_handle({"event": {"performer": {"sameAs": list(urls)}}})

    assert handle("https://www.instagram.com/dvmspero/?hl=fr") == "dvmspero"
    assert handle("https://instagram.com/dvm.spero_") == "dvm.spero_"
    assert (
        handle("https://www.instagram.com/p/C0ffee/", "https://bandcamp.com/dvmspero") == ""
    )  # a post, not an account
    assert handle() == ""
    website = {"event": {"performer": {"url": "https://www.instagram.com/griseville_band/"}}}
    assert instagram.instagram_handle(website) == "griseville_band"  # the band's website is its Instagram


def test_a_card_per_day_and_another_when_a_day_does_not_fit():
    friday = [
        concert(
            "2026-12-11T20:00:00+01:00",
            f"Band {n}",
            location={"name": f"Venue {n}", "address": {"addressLocality": "Paris"}},
        )
        for n in range(6)
    ]
    found = instagram.cards([*friday, concert("2026-12-12T20:00:00+01:00")])
    assert [(title, len(entries)) for title, entries in found] == [
        ("Vendredi 11 décembre", 4),
        ("Vendredi 11 décembre", 2),
        ("Samedi 12 décembre", 1),
    ]


def test_files_written_and_last_weeks_removed(tmp_path):
    (tmp_path / "3.jpg").write_text("last week")
    written = instagram.write(bot.period_concerts(EVENTS, THURSDAY, "weekend"), THURSDAY, folder=tmp_path)
    assert sorted(path.name for path in written) == [
        "1.jpg",
        "2.jpg",
        "3.jpg",
        "4.jpg",
        "alt.txt",
        "identifier.txt",
        "legende-sans-mentions.txt",
        "legende.txt",
    ]
    assert "• DVM Spero — Supersonic" in (tmp_path / "legende-sans-mentions.txt").read_text()
    assert Image.open(tmp_path / "1.jpg").size == (1080, 1350)
    assert (tmp_path / "identifier.txt").read_text() == (
        "@dvmspero\nDamantra : pas de compte Instagram dans ses liens\n"
        "Encounters : pas de compte Instagram dans ses liens\n"
    )
    assert (
        (tmp_path / "alt.txt")
        .read_text()
        .startswith(
            "Image 1 sur 4. Ce week-end, du vendredi 11 au dimanche 13 décembre : 3 concerts des groupes suivis par On "
            "the Road.\n\n"
            "Image 2 sur 4. Concerts du week-end, vendredi 11 décembre : DVM Spero, Supersonic, Paris, 20h30."
        )
    )
    assert instagram.write([], THURSDAY, folder=tmp_path) == [] and not list(tmp_path.iterdir())


def test_main_reads_the_sites_events(monkeypatch, tmp_path):
    monkeypatch.setattr(instagram, "OUT", tmp_path)
    monkeypatch.setattr(instagram, "read_env_file", lambda: None)
    monkeypatch.setenv("BOT_SITE_URL", "https://otr.example")
    seen = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json=EVENTS)

    written = instagram.main(httpx.MockTransport(answer), THURSDAY)
    assert seen == ["https://otr.example/events.json"] and len(written) == 8


def test_period_dates_on_the_cover():
    assert instagram.period_dates(bot.period_days(THURSDAY, "weekend")) == "Du vendredi 11 au dimanche 13 décembre"
    january = bot.period_days(date(2026, 1, 29), "weekend")
    assert instagram.period_dates(january) == "Du vendredi 30 janvier au dimanche 1er février"
    saturday = date(2026, 12, 12)
    assert instagram.period_dates(bot.period_days(saturday, "week")) == "Du lundi 14 au dimanche 20 décembre"


def test_next_week_on_saturday(monkeypatch, tmp_path):
    monkeypatch.setattr(instagram, "OUT", tmp_path)
    monkeypatch.setattr(instagram, "read_env_file", lambda: None)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=EVENTS))
    written = instagram.main(transport, date(2026, 12, 12), "week")
    assert len(written) == 6  # the cover, one card, and the four texts
    assert (
        (tmp_path / "legende.txt")
        .read_text()
        .startswith(
            "La semaine prochaine, les concerts des groupes suivis par On the Road\n\nVendredi 18 décembre\n• Next week"
        )
    )
    assert (
        (tmp_path / "alt.txt")
        .read_text()
        .startswith(
            "Image 1 sur 2. La semaine prochaine, du lundi 14 au dimanche 20 décembre : 1 concert des groupes suivis"
        )
    )


def test_bands_at_the_same_place_on_the_same_day_together():
    festival = {
        "superEvent": {"name": "Hellfest"},
        "location": {"name": "Val de Moine", "address": {"addressLocality": "Clisson"}},
    }
    entries = [
        concert("2026-12-12T15:00:00+01:00", "Damantra", **festival, isAccessibleForFree=True),
        concert("2026-12-12T18:00:00+01:00", "Encounters", **festival, isAccessibleForFree=True),
        concert("2026-12-12T20:30:00+01:00", performer={"sameAs": ["https://www.instagram.com/dvmspero/"]}),
    ]
    found = instagram.cards(entries)
    assert [len(group) for group in found[0][1]] == [2, 1]
    assert instagram.blocks(found[0][1][0])[0][0] == "DAMANTRA · ENCOUNTERS"
    text = instagram.caption(entries)
    assert "• Damantra, Encounters — Hellfest, Clisson, gratuit\n" in text  # times differ: none shown
    assert "• DVM Spero @dvmspero — Supersonic, Paris, 20h30" in text
    assert instagram.count(entries) == "2 concerts"
