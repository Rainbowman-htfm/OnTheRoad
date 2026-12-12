"""The weekend's concerts for Instagram, in French: cards to post as a carousel, the caption, each card's
alternative text, and the bands' accounts to tag. Posted by hand from a phone: no Instagram API. Like the bot, it
only reads the site's public /events.json, and announces the same concerts as the bot's weekend posts.

Run it on Thursday, on any computer:  python -m integrations.instagram
The files land in the instagram/ folder next to manage.py, emptied at each run: 1.jpg, 2.jpg… (one card per
day, more when a day does not fit), legende.txt, alt.txt (to paste in "Accessibility" of each card) and
identifier.txt. Needs Pillow (pip install -e ".[dev]"). BOT_SITE_URL, from the environment or the .env file, is
the site to read; the demo site by default.
"""

import os
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from PIL import Image, ImageDraw, ImageFont

from integrations.bot import ROOT, Entry, hashtag, place, read_env_file, this_friday, weekend_concerts

OUT = ROOT / "instagram"
FONT = Path(__file__).parent / "fonts" / "AtkinsonHyperlegibleNext[wght].ttf"  # SIL Open Font License
DAYS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MONTHS = [
    "janvier",
    "février",
    "mars",
    "avril",
    "mai",
    "juin",
    "juillet",
    "août",
    "septembre",
    "octobre",
    "novembre",
    "décembre",
]
# Instagram: 4:5 portrait, the tallest a post may be; at most 10 cards here, 5 hashtags and 2,200 characters
WIDTH, HEIGHT, MARGIN = 1080, 1350, 90
MAX_CARDS, MAX_HASHTAGS, MAX_CAPTION = 10, 5, 2200
# The site's dark theme, which stands out in a feed: #eee on #161616, and #aaa for the details, 7.8:1, above
# WCAG AA's 4.5:1
BACKGROUND, TEXT, MUTED = "#161616", "#eee", "#aaa"
# Fixed sizes, never shrunk to fit: a long day goes on to another card
SIZES = {"top": 36, "day": 72, "band": 58, "place": 44, "details": 40, "cover": 140, "dates": 56}
GAP = 44  # between two concerts
# Whose concerts these are: the bands on the site, not every concert of the weekend
FOLLOWED = "des groupes suivis par On the Road"

Group = list[Entry]  # the bands of the site playing the same place on the same day: a festival, or one night
Card = tuple[str, list[Group]]  # the day's title, its concerts on this card


def day_name(day: date) -> str:
    """ "Vendredi 12 décembre", "Dimanche 1er février"."""
    number = "1er" if day.day == 1 else day.day
    return f"{DAYS[day.weekday()].capitalize()} {number} {MONTHS[day.month - 1]}"


def weekend_dates(entries: list[Entry]) -> str:
    """ "Du vendredi 11 au dimanche 13 décembre", the month once when it is the same."""
    friday = this_friday(date.fromisoformat(entries[0]["event"]["startDate"][:10]))
    start, end = day_name(friday).lower(), day_name(friday + timedelta(days=2)).lower()
    if friday.month == (friday + timedelta(days=2)).month:
        start = start.rsplit(" ", 1)[0]
    return f"Du {start} au {end}"


def groups(entries: list[Entry]) -> list[Group]:
    """The concerts at the same place on the same day together, in the order of the first one."""
    found: dict[tuple[str, str], Group] = {}
    for entry in entries:
        found.setdefault((entry["event"]["startDate"][:10], place(entry)), []).append(entry)
    return list(found.values())


def day_of(group: Group) -> str:
    return day_name(date.fromisoformat(group[0]["event"]["startDate"][:10]))


def shared_details(group: Group) -> list[str]:
    """What every band of the group shares: the time when they all start together, "complet", "gratuit"."""
    return [found for found in details(group[0]) if all(found in details(entry) for entry in group[1:])]


def details(entry: Entry) -> list[str]:
    """ "20h30", "complet", "gratuit": what a fan wants to know besides the place."""
    event = entry["event"]
    start = event["startDate"]
    found = []
    if "T" in start:  # a date alone: the time is not announced
        moment = datetime.fromisoformat(start)
        found.append(f"{moment.hour}h{moment.minute:02}" if moment.minute else f"{moment.hour}h")
    if event.get("offers", {}).get("availability", "").endswith("SoldOut"):
        found.append("complet")
    if event.get("isAccessibleForFree"):
        found.append("gratuit")
    return found


def instagram_handle(entry: Entry) -> str:
    """The band's Instagram account from its website or its links on the site, as many bands' website is their
    Instagram: "https://www.instagram.com/dvmspero/?hl=fr" → "dvmspero". A link to a post or a reel is not an
    account."""
    performer = entry["event"]["performer"]
    for url in [performer.get("url", ""), *performer.get("sameAs", [])]:
        parts = urlsplit(url)
        host = (parts.hostname or "").removeprefix("www.").removeprefix("m.")
        name = parts.path.strip("/")
        if host == "instagram.com" and re.fullmatch(r"[A-Za-z0-9._]+", name):
            return name
    return ""


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    loaded = ImageFont.truetype(FONT, size)
    loaded.set_variation_by_name("Bold" if bold else "Regular")
    return loaded


def wrap(text: str, used: ImageFont.FreeTypeFont, width: int = WIDTH - 2 * MARGIN) -> list[str]:
    """The text in lines no wider than the card, cut between words."""
    lines: list[str] = []
    for word in text.split():
        if lines and used.getlength(f"{lines[-1]} {word}") <= width:
            lines[-1] += f" {word}"
        else:
            lines.append(word)
    return lines


def blocks(group: Group) -> list[tuple[str, ImageFont.FreeTypeFont, str]]:
    """A concert's lines on a card, each with its font and colour: the bands, the place once, the details."""
    names = " · ".join(entry["band"]["name"].upper() for entry in group)
    parts = [(names, font(SIZES["band"], bold=True), TEXT), (place(group[0]), font(SIZES["place"]), TEXT)]
    if found := shared_details(group):
        parts.append((" · ".join(found), font(SIZES["details"]), MUTED))
    return [(line, used, colour) for text, used, colour in parts for line in wrap(text, used)]


def line_height(used: ImageFont.FreeTypeFont) -> int:
    return round(used.size * 1.25)


def concert_height(group: Group) -> int:
    return sum(line_height(used) for _, used, _ in blocks(group))


# The room for concerts: below the top line and the day's title
TOP = MARGIN + line_height(font(SIZES["top"])) + line_height(font(SIZES["day"], bold=True)) + GAP
BOTTOM = HEIGHT - MARGIN


def cards(entries: list[Entry]) -> list[Card]:
    """One card per day, and another for the rest of a day that does not fit."""
    found: list[Card] = []
    for group in groups(entries):
        title = day_of(group)
        if found and found[-1][0] == title:
            shown = found[-1][1]
            room = BOTTOM - TOP - sum(concert_height(other) + GAP for other in shown)
            if concert_height(group) <= room:
                shown.append(group)
                continue
        found.append((title, [group]))
    return found


def draw_cover(entries: list[Entry]) -> Image.Image:
    """The first card, what the feed shows: the weekend's dates and how many concerts."""
    image = Image.new("RGB", (WIDTH, HEIGHT), BACKGROUND)
    pen = ImageDraw.Draw(image)
    y = 380
    for text, used, colour in [
        ("CE WEEK-END", font(SIZES["cover"], bold=True), TEXT),
        (weekend_dates(entries), font(SIZES["dates"]), TEXT),
        (f"{count(entries)} {FOLLOWED}", font(SIZES["dates"]), MUTED),
    ]:
        for line in wrap(text, used):
            pen.text((MARGIN, y), line, font=used, fill=colour)
            y += line_height(used)
        y += GAP
    return image


def draw(card: Card, number: int, total: int) -> Image.Image:
    title, entries = card
    image = Image.new("RGB", (WIDTH, HEIGHT), BACKGROUND)
    pen = ImageDraw.Draw(image)
    small = font(SIZES["top"])
    top = f"CE WEEK-END  ·  {number}/{total}"
    pen.text((MARGIN, MARGIN), top, font=small, fill=MUTED)
    y = MARGIN + line_height(small)
    pen.text((MARGIN, y), title, font=font(SIZES["day"], bold=True), fill=TEXT)
    y = TOP
    for group in entries:
        for text, used, colour in blocks(group):
            pen.text((MARGIN, y), text, font=used, fill=colour)
            y += line_height(used)
        y += GAP
    return image


def count(entries: list[Entry]) -> str:
    """ "8 concerts": a festival's day, or a night with two bands of the site, counts once."""
    found = len(groups(entries))
    return f"{found} concert{'s' if found > 1 else ''}"


def concert_text(group: Group, mention: bool = False) -> str:
    """ "DVM Spero (@dvmspero), Encounters — Supersonic, Paris, 20h30, complet"."""
    names = []
    for entry in group:
        handle = instagram_handle(entry) if mention else ""
        names.append(entry["band"]["name"] + (f" (@{handle})" if handle else ""))
    return ", ".join([f"{', '.join(names)} — {place(group[0])}", *shared_details(group)])


def alt_text(card: Card, number: int, total: int) -> str:
    title, shown = card
    concerts = " ; ".join(concert_text(group).replace(" — ", ", ") for group in shown)
    return f"Image {number} sur {total}. Concerts du week-end, {title.lower()} : {concerts}."


def caption(entries: list[Entry]) -> str:
    """The post's text: the concerts by day, the bands' accounts mentioned, then up to MAX_HASHTAGS hashtags."""
    days: dict[str, list[str]] = {}
    for group in groups(entries):
        days.setdefault(day_of(group), []).append(f"• {concert_text(group, mention=True)}")
    genres = [genre for entry in entries for genre in entry["band"].get("genres", [])]
    cities = [entry["event"]["location"]["address"]["addressLocality"] for entry in entries]
    tags = [tag for tag in dict.fromkeys(["#concert", *(hashtag(name) for name in [*genres, *cities])]) if tag]
    # The tickets are sold by the venues or the bands: the site links to them, it sells nothing
    end = [
        "Billets et infos : lien en bio.",
        "",
        " ".join(tags[:MAX_HASHTAGS]),
    ]
    text = ""
    every = [line for lines in days.values() for line in lines]
    for shown in range(len(every), 0, -1):  # fewer concerts until it fits, the rest on the site
        listed = every[:shown]
        body = []
        for title, lines in days.items():
            kept = [line for line in lines if line in listed]
            if kept:
                body += ["", title, *kept]
        more = ["", "Et d'autres concerts sur le site."] if shown < len(every) else []
        text = "\n".join([f"Ce week-end, les concerts {FOLLOWED}", *body, *more, "", *end])
        if len(text) <= MAX_CAPTION:
            break
    return text


def tags_to_add(entries: list[Entry]) -> str:
    """The accounts to tag on the cards, and the bands whose account the site does not know yet."""
    lines = []
    for name, handle in dict.fromkeys((entry["band"]["name"], instagram_handle(entry)) for entry in entries):
        lines.append(f"@{handle}" if handle else f"{name} : pas de compte Instagram dans ses liens")
    return "\n".join(lines)


def write(entries: list[Entry], folder: Path = OUT) -> list[Path]:
    """The files for this weekend in folder, last week's removed first so none is posted by mistake."""
    folder.mkdir(exist_ok=True)
    for old in [*folder.glob("*.jpg"), *folder.glob("*.txt")]:
        old.unlink()
    if not entries:
        return []
    # The cover first; the concerts of the cards left out are still in the caption
    found = cards(entries)[: MAX_CARDS - 1]
    total = len(found) + 1
    images = [draw_cover(entries), *(draw(card, n, total) for n, card in enumerate(found, 2))]
    written = []
    for number, image in enumerate(images, 1):
        path = folder / f"{number}.jpg"
        image.save(path, quality=90)
        written.append(path)
    cover = f"Image 1 sur {total}. Ce week-end, {weekend_dates(entries).lower()} : {count(entries)} {FOLLOWED}."
    alt = "\n\n".join([cover, *(alt_text(card, n, total) for n, card in enumerate(found, 2))])
    for name, text in [
        ("legende.txt", caption(entries)),
        ("alt.txt", alt),
        ("identifier.txt", tags_to_add(entries)),
    ]:
        (folder / name).write_text(text + "\n")
        written.append(folder / name)
    return written


def main(transport: httpx.BaseTransport | None = None, today: date | None = None) -> list[Path]:
    read_env_file()
    site = os.environ.get("BOT_SITE_URL", "https://ontheroad.alwaysdata.net").rstrip("/")
    headers = {"User-Agent": f"OTR-instagram/0.1 (+{site})"}
    with httpx.Client(headers=headers, transport=transport, timeout=30) as client:
        response = client.get(f"{site}/events.json")
        response.raise_for_status()
    entries = weekend_concerts(response.json(), today or date.today())
    written = write(entries)
    if len(cards(entries)) > MAX_CARDS - 1:
        print("Too many concerts for one carousel: the last ones are only in the caption.", file=sys.stderr)
    print(f"{count(entries)}, {len(written)} files in {OUT}" if entries else "No concert this weekend.")
    return written


if __name__ == "__main__":
    main()
