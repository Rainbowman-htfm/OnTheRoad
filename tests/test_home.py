"""The home page: the next shows, then just announced; /about/ and the links between the site's pages."""

import re
from datetime import datetime, time, timedelta

import pytest
from django.utils import timezone

from concerts import public
from concerts.models import Band, Concert, Genre, Venue

pytestmark = pytest.mark.django_db

MONDAY = datetime(2027, 1, 4, 12, tzinfo=timezone.get_default_timezone())
LONG_AGO = MONDAY - timedelta(days=60)  # not in "Just announced"


@pytest.fixture(autouse=True)
def site(settings, tmp_path, monkeypatch):
    settings.PUBLIC_DIR = tmp_path
    monkeypatch.setattr(timezone, "now", lambda: MONDAY)
    return tmp_path


@pytest.fixture
def venue():
    return Venue.objects.create(name="Le Plan", city="Ris-Orangis", country="FR")


def add_show(venue, number, days, announced_at=LONG_AGO):
    """A show of a band of its own, band-<number>, so its link tells the shows apart."""
    band, _ = Band.objects.get_or_create(name=f"Band {number}", slug=f"band-{number}")
    starts_at = datetime.combine(MONDAY.date() + timedelta(days=days), time(20), timezone.get_default_timezone())
    return Concert.objects.create(band=band, venue=venue, starts_at=starts_at, announced_at=announced_at)


def sections(site):
    """The home page cut at its headings: {"Coming up": its html, …}."""
    public.build_all()
    parts = re.split(r"<h2>(.*?)</h2>", (site / "index.html").read_text())
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def shown(html):
    return [int(number) for number in re.findall(r'<a href="band-(\d+)/">', html)]


def test_the_next_ten_shows(site, venue):
    for number in range(12):
        add_show(venue, number, days=number)
    home = sections(site)
    assert list(home) == ["Coming up"]  # nothing just announced: no section
    assert shown(home["Coming up"]) == list(range(10))


def test_six_announcements_but_the_feed_has_them_all(site, venue):
    for number in range(8):
        add_show(venue, number, days=20 + number, announced_at=MONDAY - timedelta(hours=number))
    add_show(venue, 0, days=50, announced_at=MONDAY - timedelta(hours=1))
    home = sections(site)
    assert list(home) == ["Coming up", "Just announced"]
    announced = home["Just announced"]
    assert shown(announced) == [0, 1, 2, 3, 4, 5]
    assert "2 new dates, from " in announced
    assert (site / "just-announced.xml").read_text().count("<item>") == 9


def test_no_script_and_the_number_of_bands(site, venue):
    add_show(venue, 1, days=5)
    Band.objects.create(name="Splenius", slug="splenius")  # no show: counted too
    assert '<a href="bands/">All 2 bands</a>' in sections(site)["Coming up"]
    assert "<script" not in (site / "index.html").read_text()


def test_empty_site(site):
    assert sections(site) == {}
    assert "No upcoming shows." in (site / "index.html").read_text()


def test_about_is_linked_and_kept_by_the_nightly_build(site):
    public.build_all()
    about = (site / "about" / "index.html").read_text()
    assert "Follow a band in one tap" in about and "Our principles" in about and 'href="../guide.html"' in about
    assert 'href="../just-announced.xml"' in about
    assert 'href="about/"' in (site / "index.html").read_text()


def test_every_page_but_the_widget_links_the_others(site, venue):
    show = add_show(venue, 1, days=5)
    show.band.genres.add(Genre.objects.create(name="Metal", slug="metal"))
    public.build_all()
    pages = {page for page in site.rglob("*.html") if page.parent.name != "widget"}
    assert len(pages) == 8  # home, data, guide, about, shows, bands, the genre, the band
    for page in pages:
        nav = re.search(r'<nav class="site[^>]*aria-label="Site">(.*?)</nav>', page.read_text())
        assert nav, page
        links = re.findall(r'href="(.*?)"', nav[1])
        assert len(links) == (3 if page.parent == site and page.name == "index.html" else 4)
        for link in links:
            target = (page.parent / link).resolve()
            assert target.is_file() or (target / "index.html").is_file(), (page, link)
    assert "<nav" not in (site / "band-1" / "widget" / "index.html").read_text()
