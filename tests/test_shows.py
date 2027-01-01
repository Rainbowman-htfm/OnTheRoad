"""/shows/: every upcoming show of every band, on one page."""

import re
from datetime import datetime, time, timedelta

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from concerts import public
from concerts.models import Band, Concert, Genre, Venue

pytestmark = pytest.mark.django_db

MONDAY = datetime(2027, 1, 4, 12, tzinfo=timezone.get_default_timezone())


@pytest.fixture(autouse=True)
def site(settings, tmp_path, monkeypatch):
    settings.PUBLIC_DIR = tmp_path
    settings.SITE_URL = "https://dates.example"
    monkeypatch.setattr(timezone, "now", lambda: MONDAY)
    return tmp_path


@pytest.fixture
def venue():
    return Venue.objects.create(name="Le Plan", city="Ris-Orangis", country="FR", latitude="48.65", longitude="2.41")


def band(name, *genres):
    band = Band.objects.create(name=name, slug=name.lower())
    band.genres.set([Genre.objects.get_or_create(name=genre, slug=genre.lower())[0] for genre in genres])
    return band


def add_concert(band, venue, days, hour=20, **fields):
    day = MONDAY.date() + timedelta(days=days)
    starts_at = datetime.combine(day, time(hour), timezone.get_default_timezone())
    return Concert.objects.create(band=band, venue=venue, starts_at=starts_at, **fields)


def built(site):
    public.build_all()
    return (site / "shows" / "index.html").read_text()


def test_every_upcoming_show_once_in_order(site, venue):
    damantra, splenius = band("Damantra"), band("Splenius")
    add_concert(damantra, venue, days=30)
    add_concert(splenius, venue, days=2)
    add_concert(damantra, venue, days=12)
    add_concert(splenius, venue, days=-1)
    add_concert(splenius, venue, days=3, status=Concert.Status.CANCELLED)
    html = built(site)  # by build_all: the nightly cleanup keeps shows/
    assert re.findall(r'<strong class="venue"><a href="../(\w+)/">', html) == ["splenius", "damantra", "damantra"]
    assert re.findall(r'datetime="(\d{4}-\d\d-\d\d)', html) == ["2027-01-06", "2027-01-16", "2027-02-03"]
    assert 'href="shows/"' in (site / "index.html").read_text()


def test_shows_under_this_week_this_weekend_then_their_month(site, venue):
    for days in (0, 3, 4, 6, 7, 40):  # Monday, Thursday, Friday, Sunday, the Monday after, in February
        add_concert(Band.objects.create(name=f"Band {days}", slug=f"band-{days}"), venue, days=days)
    periods = public.shows_by_period(public.site_shows())
    assert [(name, len(shows)) for name, shows in periods] == [
        ("This week", 2),
        ("This weekend", 2),
        ("January 2027", 1),
        ("February 2027", 1),
    ]


def test_on_a_sunday_the_weekend_is_today_and_the_next_day_is_not_this_week(site, venue, monkeypatch):
    monkeypatch.setattr(timezone, "now", lambda: MONDAY + timedelta(days=6))
    add_concert(band("Damantra"), venue, days=6)
    add_concert(band("Splenius"), venue, days=7)
    assert [name for name, _ in public.shows_by_period(public.site_shows())] == ["This weekend", "January 2027"]


def test_a_night_two_bands_play_together_is_one_show_found_under_both_genres(site, venue):
    damantra, splenius = band("Damantra", "Metal"), band("Splenius", "Punk", "Metal")
    together = add_concert(damantra, venue, days=5, ticket_url="https://tickets.example/1")
    together.other_bands.create(band=splenius)
    together.other_bands.create(name="Novelists")
    add_concert(splenius, venue, days=5, hour=21).other_bands.create(band=damantra)
    html = built(site)
    assert html.count('<li class="concert"') == 1
    assert 'data-genres="metal punk"' in html
    # Both in front, and not again after "with"
    assert '<a href="../damantra/">Damantra</a>, <a href="../splenius/">Splenius</a> · ' in html
    assert "with Novelists</span>" in html
    assert 'Tickets<span class="sr">, Damantra, Splenius, Le Plan' in html


def test_the_entry_kept_for_a_shared_night_is_the_one_saying_the_most(site, venue):
    damantra, splenius = band("Damantra"), band("Splenius")
    add_concert(damantra, venue, days=5, hour=0, time_tba=True).other_bands.create(band=splenius)
    full = add_concert(splenius, venue, days=5, ticket_url="https://tickets.example/1")
    full.other_bands.create(band=damantra)
    assert public.site_shows() == [full]


def test_two_shows_the_same_day_at_the_same_venue_both_stay(site, venue):
    damantra, splenius = band("Damantra"), band("Splenius")
    together = add_concert(damantra, venue, days=5, hour=15)
    together.other_bands.create(band=splenius)
    add_concert(splenius, venue, days=5, hour=15).other_bands.create(band=damantra)
    alone = add_concert(splenius, venue, days=5, hour=21)
    assert public.site_shows() == [together, alone]


def test_same_night_stays_two_shows_when_only_one_names_the_other_band(site, venue):
    damantra, splenius = band("Damantra"), band("Splenius")
    add_concert(damantra, venue, days=5)
    add_concert(splenius, venue, days=5, hour=21).other_bands.create(band=damantra)
    assert len(public.site_shows()) == 2  # otherwise Splenius would be nowhere


def test_filters_hidden_without_javascript_and_only_genres_with_a_show(site, venue):
    add_concert(band("Damantra", "Metal"), venue, days=5)
    band("Splenius", "Punk")  # no show
    html = built(site)
    assert re.search(r'<form [^>]*id="filters"[^>]* hidden>', html)
    assert '<option value="metal">' in html and '<option value="punk">' not in html
    assert not re.search(r'<li class="concert"[^>]*hidden', html)


def test_country_only_abroad(site, venue):
    berlin = Venue.objects.create(name="Cassiopeia", city="Berlin", country="DE")
    damantra = band("Damantra")
    add_concert(damantra, venue, days=5)
    add_concert(damantra, berlin, days=6)
    html = built(site)
    assert "<span>Berlin (DE)</span>" in html and "<span>Ris-Orangis</span>" in html


def test_no_shows(site):
    html = built(site)
    assert "No upcoming shows." in html and "<script" not in html


def test_scripts_stay_light(site, venue):
    add_concert(band("Damantra"), venue, days=5)
    assert sum(len(script) for script in re.findall(r"<script>.*?</script>", built(site), re.DOTALL)) < 10_000


@pytest.mark.parametrize("slug", ["shows", "bands", "about"])
def test_the_sites_own_addresses_are_not_for_bands(slug):
    with pytest.raises(ValidationError):
        Band(name="X", slug=slug).full_clean()


def test_a_genre_page_is_the_same_list_with_only_its_shows(site, venue):
    damantra, splenius, fatima = band("Damantra", "Metal"), band("Splenius", "Punk"), band("Fatima", "Metal")
    add_concert(damantra, venue, days=5).other_bands.create(band=fatima)
    add_concert(fatima, venue, days=5).other_bands.create(band=damantra)
    add_concert(splenius, venue, days=6)
    add_concert(fatima, venue, days=8, status=Concert.Status.CANCELLED)
    public.build_all()
    folder = site / "genre" / "metal"
    html = (folder / "index.html").read_text()
    assert re.findall(r'<strong class="venue"><a href="../../(\w+)/">', html) == ["damantra"]
    assert "<h2>This weekend</h2>" in html and 'id="near"' in html
    assert 'id="genre"' not in html  # one genre already
    # The feeds still have every entry, the cancelled one too
    assert (folder / "concerts.ics").read_text().count("BEGIN:VEVENT") == 3
    assert (folder / "concerts.xml").read_text().count("<item>") == 3


def test_a_genre_without_shows_has_a_page(site):
    band("Damantra", "Metal")
    public.build_all()
    html = (site / "genre" / "metal" / "index.html").read_text()
    assert "No upcoming shows." in html and 'href="concerts.xml">RSS' in html and "<script" not in html
