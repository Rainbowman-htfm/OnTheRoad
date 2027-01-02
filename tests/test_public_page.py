import gzip
import json
import re
from datetime import timedelta
from urllib.parse import urlencode

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from concerts import public
from concerts.models import Account, Band, Concert, Event, Genre, Venue

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def public_dir(settings, tmp_path):
    settings.PUBLIC_DIR = tmp_path
    return tmp_path


@pytest.fixture
def band():
    band = Band.objects.create(name="Damantra", slug="damantra", website="https://damantra.fr")
    band.links.create(url="https://www.instagram.com/damantra")
    return band


@pytest.fixture
def venue():
    return Venue.objects.create(
        name="Le Plan", city="Ris-Orangis", country="FR", latitude="48.651300", longitude="2.416500"
    )


def add_concert(band, venue, days, **fields):
    return Concert.objects.create(band=band, venue=venue, starts_at=timezone.now() + timedelta(days=days), **fields)


def page(band):
    concerts = list(public.upcoming_concerts(band))
    return public.band_page(band, concerts, [link.url for link in band.links.all()], False)


def json_ld_blocks(html):
    return [json.loads(block) for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html)]


def test_only_upcoming_concerts(band, venue):
    add_concert(band, venue, days=-2).other_bands.create(name="Past band")
    add_concert(band, venue, days=10).other_bands.create(name="Future band")
    upcoming, past = page(band).split('<details class="past">')
    assert "Future band" in upcoming and "Past band" not in upcoming
    assert "Past band" in past and "Future band" not in past


def test_statuses(band, venue):
    add_concert(band, venue, days=1, ticket_url="https://tickets.example/1")
    add_concert(band, venue, days=2, ticket_url="https://tickets.example/2", status=Concert.Status.SOLD_OUT)
    add_concert(band, venue, days=3, status=Concert.Status.CANCELLED)
    html = page(band)
    assert 'href="https://tickets.example/1"' in html
    assert 'href="https://tickets.example/2"' not in html  # sold out: no ticket button
    assert "Sold out" in html
    assert 'class="concert cancelled"' in html


def test_music_event_block(band, venue):
    add_concert(band, venue, days=1, ticket_url="https://tickets.example/1", status=Concert.Status.SOLD_OUT)
    add_concert(band, venue, days=2, status=Concert.Status.CANCELLED)
    sold_out, cancelled = json_ld_blocks(page(band))
    assert sold_out["@type"] == "MusicEvent"
    assert sold_out["location"]["address"]["addressLocality"] == "Ris-Orangis"
    assert sold_out["location"]["address"]["addressCountry"] == "FR"
    assert sold_out["location"]["geo"]["latitude"] == 48.6513
    assert sold_out["performer"] == {
        "@type": "MusicGroup",
        "name": "Damantra",
        "url": "https://damantra.fr",
        "sameAs": ["https://www.instagram.com/damantra"],
    }
    assert sold_out["offers"]["availability"] == "https://schema.org/SoldOut"
    assert cancelled["eventStatus"] == "https://schema.org/EventCancelled"
    assert "offers" not in cancelled


def test_music_event_genres(band, venue):
    band.genres.add(Genre.objects.create(name="Metal", slug="metal"), Genre.objects.create(name="Rock", slug="rock"))
    add_concert(band, venue, days=1)
    [event] = json_ld_blocks(page(band))
    assert sorted(event["performer"]["genre"]) == ["Metal", "Rock"]


def test_venue_name_links_to_its_website(band, venue, public_dir):
    other = Venue.objects.create(name="Le Gibus", city="Paris")
    venue.website = "https://leplan.com"
    venue.save()
    add_concert(band, venue, days=1)
    add_concert(band, other, days=2)
    html = page(band)
    assert '<a href="https://leplan.com" rel="noopener">Le Plan</a>' in html
    assert "Le Gibus</a>" not in html  # no website: plain text
    assert json_ld_blocks(html)[0]["location"]["url"] == "https://leplan.com"
    public.build_home()
    assert 'href="https://leplan.com"' in (public_dir / "index.html").read_text()


def test_query_count_does_not_grow_with_concerts(band, venue, django_assert_num_queries):
    for days in range(1, 6):
        add_concert(band, venue, days=days)
    # The upcoming concerts with their venues and their other bands, the band's links, whether it has members,
    # every concert for the calendar with their other bands, the past shows (none: their other bands not asked),
    # its genres
    with django_assert_num_queries(8):
        public.build_band(band)


def test_json_ld_cannot_close_script_tag(band):
    venue = Venue.objects.create(name="</script><script>alert(1)</script>", city="Paris")
    add_concert(band, venue, days=1)
    html = page(band)
    assert "<script>alert(1)" not in html
    assert json_ld_blocks(html)[0]["location"]["name"] == venue.name


def test_saving_a_concert_rewrites_the_page(band, venue, public_dir, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        add_concert(band, venue, days=5).other_bands.create(name="Novelists")
    assert "with Novelists" in (public_dir / "damantra" / "index.html").read_text()
    with django_capture_on_commit_callbacks(execute=True):
        venue.name = "Le Plan (Big Room)"
        venue.save()
    assert "Le Plan (Big Room)" in (public_dir / "damantra" / "index.html").read_text()
    with django_capture_on_commit_callbacks(execute=True):
        band.delete()
    assert not (public_dir / "damantra").exists()


def test_bands_page_follows_bands_added_and_deleted(band, public_dir, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        Band.objects.create(name="DVM Spero", slug="dvm-spero")
    page = (public_dir / "bands" / "index.html").read_text()
    assert '<a class="name" href="../damantra/">Damantra</a>' in page
    assert '<a class="name" href="../dvm-spero/">DVM Spero</a>' in page
    with django_capture_on_commit_callbacks(execute=True):
        Band.objects.get(slug="dvm-spero").delete()
    assert "DVM Spero" not in (public_dir / "bands" / "index.html").read_text()


def test_public_files_are_served(client, band, public_dir):
    public.build_all()
    assert client.get("/").status_code == 200  # the home page
    assert client.get("/damantra/").status_code == 200
    assert client.get("/damantra/events.json")["Access-Control-Allow-Origin"] == "*"
    compressed = client.get("/damantra/", headers={"Accept-Encoding": "gzip"})
    assert compressed["Content-Encoding"] == "gzip"
    assert gzip.decompress(b"".join(compressed.streaming_content)).startswith(b"<!doctype html>")
    assert "Content-Encoding" not in client.get("/damantra/")  # a client that did not ask for it
    assert "Content-Encoding" not in client.get("/admin/login/", headers={"Accept-Encoding": "gzip"})  # secrets


@pytest.mark.parametrize(
    "address, target",
    [
        ("/damantra", "/damantra/"),
        ("/damantra/widget?dates=3", "/damantra/widget/?dates=3"),
        ("/shows?genre=metal&city=saint-%C3%A9tienne", "/shows/?genre=metal&city=saint-%C3%A9tienne"),
        ("/genre/metal", "/genre/metal/"),
        ("/admin", "/admin/"),
        ("/login", "/login/"),
    ],
)
def test_page_without_its_final_slash_redirects(client, band, public_dir, address, target):
    band.genres.add(Genre.objects.create(name="Metal", slug="metal"))
    public.build_all()
    response = client.get(address)
    assert (response.status_code, response["Location"]) == (301, target)


@pytest.mark.parametrize("address", ["/nope", "/nope/", "/nope.html", "/genre", "/damantra/nope", "/guide.html/"])
def test_missing_page_is_a_404_with_or_without_final_slash(client, band, public_dir, address):
    public.build_all()
    assert client.get(address, follow=True).status_code == 404


def test_redirection_never_leaves_the_site(client, band, public_dir):
    public.build_all()
    # Not "//shows/", which browsers read as the address of another site called "shows"
    assert client.get("/", PATH_INFO="//shows")["Location"] == "/%2Fshows/"
    (public_dir.parent / "index.html").write_text("outside")
    assert client.get("/", PATH_INFO="/shows/../../").status_code in (400, 404)


def test_files_are_served_without_redirection(client, band, public_dir):
    public.build_all()
    for address in ["/guide.html", "/events.json", "/just-announced.xml", "/damantra/concerts.ics"]:
        assert client.get(address).status_code == 200


def test_build_all_removes_pages_of_renamed_bands(band, public_dir):
    (public_dir / "old-slug").mkdir()
    public.build_all()
    assert (public_dir / "damantra" / "index.html").exists()
    assert not (public_dir / "old-slug").exists()


def test_monogram_is_the_first_and_last_words_initials():
    assert public.monogram(Band(name="Faith In Agony", slug="faith-in-agony"))["initials"] == "FA"


def test_calendar_choices(band):
    links = public.calendar_links(public.page_url(band), band.name)
    feed = public.page_url(band) + "concerts.ics"
    assert links["feed"] == feed
    assert links["apple"] == "webcal://" + feed.split("://")[1]
    assert links["google"] == "https://calendar.google.com/calendar/r?" + urlencode({"cid": links["apple"]})
    assert links["outlook"] == "https://outlook.live.com/calendar/0/addfromweb?" + urlencode(
        {"url": feed, "name": "Damantra"}
    )
    html = page(band)
    assert all(f'href="{links[key]}"'.replace("&", "&amp;") in html for key in ("apple", "google", "outlook"))
    assert f'value="{feed}"' in html  # to copy into any other app
    assert 'Add to my calendar<span class="sr">: Damantra</span>' in html  # which band, for screen readers


def test_home_page_contact_only_when_configured(band, public_dir, settings):
    settings.CONTACT_EMAIL = ""
    public.build_home()
    assert "mailto:" not in (public_dir / "index.html").read_text()
    settings.CONTACT_EMAIL = "contact@example.org"
    public.build_home()
    assert (public_dir / "index.html").read_text().count('href="mailto:contact@example.org"') == 1


def test_home_page_links_the_accounts_only_when_configured(public_dir, settings):
    settings.MASTODON_PROFILE = settings.BLUESKY_PROFILE = ""
    public.build_home()
    assert "Mastodon" not in (public_dir / "index.html").read_text()
    settings.MASTODON_PROFILE = "https://mastodon.example/@dates"
    public.build_home()
    assert (
        '<a rel="me" href="https://mastodon.example/@dates">Mastodon</a></p>' in (public_dir / "index.html").read_text()
    )
    settings.BLUESKY_PROFILE = "https://bsky.app/profile/dates.example"
    public.build_home()
    page = (public_dir / "index.html").read_text()
    assert 'Mastodon</a> · <a href="https://bsky.app/profile/dates.example">Bluesky</a>' in page


def test_band_and_genre_pages_link_the_accounts_without_rel_me(band, public_dir, settings):
    settings.MASTODON_PROFILE = "https://mastodon.example/@dates"
    band.genres.add(Genre.objects.create(name="Metal", slug="metal"))
    public.build_all()
    for page in [public_dir / "damantra" / "index.html", public_dir / "genre" / "metal" / "index.html"]:
        html = page.read_text()
        assert 'On the Road posts new dates as they\'re announced: <a href="https://mastodon.example/@dates">' in html
        assert 'rel="me" href="https://mastodon.example' not in html  # the band's own links are rel="me" here


def test_your_data_page_is_linked_and_kept_by_the_nightly_build(band, public_dir):
    public.build_all()
    page = (public_dir / "data.html").read_text()
    assert "CC0" in page and "OpenStreetMap contributors" in page
    assert 'href="data.html"' in (public_dir / "index.html").read_text()
    assert 'href="../data.html"' in (public_dir / "damantra" / "index.html").read_text()


def test_source_code_linked_from_home_and_data_pages(public_dir, settings):
    settings.SOURCE_URL = "https://code.example.org/otr"
    public.build_home()
    for page in ["index.html", "data.html", "about/index.html"]:
        assert 'href="https://code.example.org/otr"' in (public_dir / page).read_text()


def test_guide_for_bands_is_built_and_linked(public_dir, client, settings):
    settings.CONTACT_EMAIL = "contact@example.org"
    public.build_home()
    guide = (public_dir / "guide.html").read_text()
    assert "Finding the venue" in guide and "30 minutes" in guide and "mailto:contact@example.org" in guide
    assert f'"New" for {public.NEW_DAYS} days' in guide
    assert "Want your band here?" in guide and 'href="login/"' in guide
    assert 'href="guide.html"' in (public_dir / "index.html").read_text()
    client.force_login(Account.objects.create_superuser("admin@example.org"))
    assert f'href="{public.site_url()}/guide.html"' in client.get("/admin/").content.decode()


def test_other_bands_on_the_site_link_to_their_page(band, venue, settings):
    settings.SITE_URL = "https://dates.example"
    splenius = Band.objects.create(name="Splenius", slug="splenius")
    concert = add_concert(band, venue, days=3)
    concert.other_bands.create(band=splenius)
    concert.other_bands.create(name="Novelists")
    assert 'with <a href="https://dates.example/splenius/">Splenius</a>, Novelists' in page(band)


def test_other_band_is_a_band_or_a_name(band, venue):
    concert = add_concert(band, venue, days=3)
    with pytest.raises(IntegrityError):
        concert.other_bands.create(band=band, name="Novelists")


def test_other_band_renamed_or_deleted_updates_the_page(band, venue, public_dir, django_capture_on_commit_callbacks):
    splenius = Band.objects.create(name="Splenius", slug="splenius")
    add_concert(band, venue, days=3).other_bands.create(band=splenius)
    with django_capture_on_commit_callbacks(execute=True):
        splenius.name = "Splenius (FR)"
        splenius.save()
    assert ">Splenius (FR)</a>" in (public_dir / "damantra" / "index.html").read_text()
    with django_capture_on_commit_callbacks(execute=True):
        splenius.delete()
    # It still played that night: its name stays, without a link to a page that is gone
    assert "with Splenius (FR)</span>" in (public_dir / "damantra" / "index.html").read_text()


def test_one_save_builds_each_page_once(band, venue, monkeypatch, django_capture_on_commit_callbacks):
    built: list[str] = []
    monkeypatch.setattr(public, "build_band", lambda band: built.append(band.slug))
    monkeypatch.setattr(public, "build_home", lambda: built.append("home"))
    with django_capture_on_commit_callbacks(execute=True), transaction.atomic():  # one save in the admin
        concert = add_concert(band, venue, days=3)
        for name in ("Novelists", "Splenius", "Landmvrks"):
            concert.other_bands.create(name=name)
    assert built == ["damantra", "home"]  # not once per signal: 4 of them


def test_past_shows_folded_latest_first_without_cancelled(band, venue):
    add_concert(band, venue, days=-400)
    latest = add_concert(band, Venue.objects.create(name="Le Ferrailleur", city="Nantes"), days=-30)
    latest.other_bands.create(name="Novelists")
    add_concert(band, venue, days=-10, status=Concert.Status.CANCELLED)
    html = page(band)
    past = html[html.index('<details class="past">') :]
    assert "<summary>Past shows (2)</summary>" in past
    assert past.index("Le Ferrailleur") < past.index("Le Plan")  # latest first
    assert "with Novelists" in past
    assert len(json_ld_blocks(html)) == 0  # past dates are not offered to search engines


def test_no_past_shows_no_section(band, venue):
    add_concert(band, venue, days=3)
    assert '<details class="past">' not in page(band)


def test_genre_page_lists_its_bands_concerts_with_their_feeds(
    band, venue, public_dir, django_capture_on_commit_callbacks
):
    metal = Genre.objects.create(name="Metal", slug="metal")
    add_concert(band, venue, days=3, ticket_url="https://tickets.example/1")
    add_concert(Band.objects.create(name="Splenius", slug="splenius"), venue, days=5)
    with django_capture_on_commit_callbacks(execute=True):
        band.genres.add(metal)  # ticked on its page: the pages are rebuilt
    folder = public_dir / "genre" / "metal"
    page = (folder / "index.html").read_text()
    assert '<a href="../../damantra/">Damantra</a>' in page and "Splenius" not in page
    assert 'Tickets<span class="sr">, Damantra, ' in page  # which band, for screen readers
    assert "listed by On the Road" in page  # Damantra does not manage its page
    assert "webcal://" in page and 'href="concerts.xml"' in page
    assert "Damantra at " in (folder / "concerts.ics").read_text()
    assert "<title>Metal – upcoming concerts</title>" in (folder / "concerts.xml").read_text()
    assert 'href="genre/metal/">Metal</a>' in (public_dir / "index.html").read_text()
    assert 'href="../genre/metal/">Metal</a>' in (public_dir / "damantra" / "index.html").read_text()
    public.build_all()
    assert (folder / "index.html").exists()  # not taken for the folder of a deleted band
    with django_capture_on_commit_callbacks(execute=True):
        metal.bands.clear()  # no band left: no page
    assert not folder.exists()
    assert "genre/metal" not in (public_dir / "damantra" / "index.html").read_text()
    with django_capture_on_commit_callbacks(execute=True):
        band.genres.add(metal)
    with django_capture_on_commit_callbacks(execute=True):
        metal.delete()
    assert not folder.exists()
    assert "genre/metal" not in (public_dir / "index.html").read_text()
    assert "genre/metal" not in (public_dir / "damantra" / "index.html").read_text()


def test_one_off_venue_needs_no_name_and_several_can_share_a_town():
    with pytest.raises(ValidationError):
        Venue(city="Clisson").full_clean()
    for _ in range(2):
        venue = Venue(city="Clisson", one_off=True, latitude="47.087722", longitude="-1.281742")
        venue.full_clean()
        venue.save()
    assert str(venue) == "One-off venue (Clisson)"


def test_one_off_venue_shows_its_event_or_its_city(band, public_dir):
    field = Venue.objects.create(city="Clisson", one_off=True)
    festival = Event.objects.create(name="Hellfest")
    add_concert(band, field, days=1, event=festival, ticket_url="https://tickets.example/1")
    add_concert(band, field, days=2, ticket_url="https://tickets.example/2")
    html = page(band)
    assert '<span class="at"></span>' not in html  # no empty venue name next to the event's
    assert 'Tickets<span class="sr">, Hellfest,' in html and 'Tickets<span class="sr">, Clisson,' in html
    at_festival, in_town = json_ld_blocks(html)
    assert at_festival["name"] == "Damantra at Hellfest" and at_festival["location"]["name"] == "Hellfest"
    assert in_town["name"] == "Damantra at Clisson" and in_town["location"]["name"] == "Clisson"
    public.build_band(band)
    ics = (public_dir / "damantra" / "concerts.ics").read_text()
    assert "SUMMARY:Damantra at Hellfest" in ics and "SUMMARY:Damantra at Clisson" in ics
    rss = (public_dir / "damantra" / "concerts.xml").read_text()
    assert "– Hellfest, Clisson" in rss and "– Clisson</title>" in rss  # the city once
