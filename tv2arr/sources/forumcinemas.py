import re
from urllib.parse import urlsplit
from xml.etree import ElementTree

from . import Catalogue

NAME = "Forum Cinemas"
SLUG = "forumcinemas"
ORIGIN = "https://www.forumcinemas.lv"
URL = ORIGIN + "/filmas/sobrid-kinoteatri"
FEED_URL = ORIGIN + "/xml/Events/"
POSTER_ORIGIN = "https://forumcinemaslv.blob.core.windows.net"

# Some performances and unannounced screenings are classified as Movie.
EXCLUDED_GENRES = {
    "balets", "koncerts", "opera", "teātris", "izstāde", "slepens",
    "ballet", "concert", "theatre", "exhibition", "secret",
}


def clean_title(title):
    # Only strip known programme labels. Colons and parentheses can belong to a film.
    title = title.strip().removeprefix("Lācis, lauva un zars:").strip()
    title = re.sub(r"\s+\([12][0-9]{3}\)$", "", title)
    return re.sub(r": (?:Paplašinātā versija|Extended version)$", "", title, flags=re.I)


def parse_catalogue(xml):
    if "<!DOCTYPE" in xml:
        raise ValueError("Unexpected document type in Forum Cinemas' feed.")
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError:
        raise ValueError("Forum Cinemas did not return valid XML.") from None
    if root.tag != "Events" or not len(root):
        raise ValueError("Forum Cinemas' event feed is empty or invalid.")

    listings, metadata, seen = [], {}, set()
    for event in root:
        source_id = event.findtext("ID", "").strip()
        event_type = event.findtext("EventType", "").strip().casefold()
        genres = event.findtext("Genres")
        if (
            event.tag != "Event" or not re.fullmatch(r"[1-9][0-9]*", source_id)
            or source_id in seen or not event_type or genres is None
        ):
            raise ValueError("Forum Cinemas' feed contains an invalid or duplicate event.")
        seen.add(source_id)
        if event_type != "movie" or EXCLUDED_GENRES.intersection(
            genre.strip().casefold() for genre in re.split(r"[,;]", genres)
        ):
            continue

        title = clean_title(event.findtext("Title", ""))
        original = clean_title(event.findtext("OriginalTitle", ""))
        if not title:
            raise ValueError("Forum Cinemas' feed contains an unnamed film.")
        if title.casefold() == "slepenā pirmizrāde" or re.search(r"\b\d+ sērijās\b", title, re.I):
            continue

        # The feed uses HTTP for both links, but both hosts support HTTPS.
        link = urlsplit(event.findtext("EventURL", "").strip())
        if (
            link.scheme not in {"http", "https"} or link.netloc != "www.forumcinemas.lv"
            or not re.fullmatch(rf"/event/{source_id}/title/[^/]+/?", link.path)
        ):
            raise ValueError("Forum Cinemas' film link could not be verified.")
        image = urlsplit(event.findtext("Images/EventLargeImagePortrait", "").strip())
        poster = ""
        if image.scheme in {"http", "https"} and image.netloc == "forumcinemaslv.blob.core.windows.net":
            poster = POSTER_ORIGIN + image.path
        year = event.findtext("ProductionYear", "").strip()
        listings.append((source_id, title, ORIGIN + link.path))
        metadata[source_id] = (original, int(year) if re.fullmatch(r"[12][0-9]{3}", year) else None, poster)

    if not listings:
        raise ValueError("Forum Cinemas' feed contains no identifiable films.")
    return Catalogue(listings, metadata)


def listing(client):
    response = client.get(FEED_URL, headers={"Accept": "text/xml"})
    response.raise_for_status()
    return parse_catalogue(response.text)
