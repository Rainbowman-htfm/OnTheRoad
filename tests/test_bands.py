"""/bands/: every band by name, those without an upcoming show folded at the end."""

import re
from datetime import timedelta

import pytest
from django.utils import timezone

from concerts import public
from concerts.models import Band, Concert, Genre, Venue

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def site(settings, tmp_path):
    settings.PUBLIC_DIR = tmp_path
    settings.CONTACT_EMAIL = "contact@example.org"
    return tmp_path


def add_band(name, slug, days=None, country="FR", **fields):
    band = Band.objects.create(name=name, slug=slug)
    if days is not None:
        venue = Venue.objects.create(name="Club", city="Berlin" if country == "DE" else "Lyon", country=country)
        Concert.objects.create(band=band, venue=venue, starts_at=timezone.now() + timedelta(days=days), **fields)
    return band


def built(site):
    public.build_all()
    return (site / "bands" / "index.html").read_text()


def names(html):
    return re.findall(r'<a class="name" href="../[\w-]+/">(.*?)</a>', html)


def test_by_name_without_accents_or_capitals_and_bands_without_shows_folded(site):
    add_band("Zebra", "zebra", days=1)
    add_band("Émeute", "emeute", days=9)
    add_band("dvm spero", "dvm-spero", days=5)
    add_band("Splenius", "splenius")  # no show
    add_band("Fauve", "fauve", days=-3)  # in the past
    add_band("Damantra", "damantra", days=3, status=Concert.Status.CANCELLED)
    playing, resting = built(site).split("<details")
    assert names(playing) == ["dvm spero", "Émeute", "Zebra"]
    assert "Bands with no upcoming shows (3)" in resting
    assert names(resting) == ["Damantra", "Fauve", "Splenius"]


def test_a_line_says_the_genres_and_the_next_show(site):
    band = add_band("Damantra", "damantra", days=3, country="DE")
    band.genres.set([Genre.objects.create(name=name, slug=name.lower()) for name in ("Metal", "Punk")])
    day = public.dateformat.format(timezone.localtime(timezone.now() + timedelta(days=3)), "D j M")
    assert f'Metal, Punk · <span class="sr">Next show: </span>{day}, Berlin (DE)</span>' in built(site)


def test_search_hidden_without_javascript_and_no_empty_block(site):
    add_band("Damantra", "damantra", days=3)
    html = built(site)
    assert '<p id="search-field" hidden>' in html
    assert "<details" not in html
    assert "Suggest%20a%20band" in html


def test_no_bands(site):
    html = built(site)
    assert "No bands yet." in html and "<script" not in html
