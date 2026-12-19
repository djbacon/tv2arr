import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from . import Catalogue

NAME = "Kino Bize"
SLUG = "kinobize"
ORIGIN = "https://www.kinobize.lv"
URL = ORIGIN + "/lv/repertuars/viss-repertuars"
FILM_SECTIONS = {"filmas", "berniem", "60-gadiem", "klasikas-kino-vakari"}
PROGRAMME = re.compile(r"\b(?:īsfilmas|īsfilmu|filmu programma|short films|short film programme)\b", re.I)


def text(tag):
    return " ".join(tag.get_text(" ").split()) if tag else ""


def parse_listing(html):
    page = BeautifulSoup(html, "html.parser")
    movies = {}
    card_ids = set()
    # The grid has one card per title. Ticket links identify individual sessions.
    for card in page.select(".schedule.grid.repertoire > ul > li"):
        link = card.find("a", recursive=False)
        if not link or not link.get("href"):
            raise ValueError("Kino Bize's programme is missing a film link.")
        parts = urlsplit(urljoin(URL, link["href"]))
        match = re.fullmatch(r"/lv/repertuars/([\w-]+)/[\w-]+/([1-9][0-9]*)/?", parts.path)
        if not match or parts.scheme != "https" or parts.netloc != "www.kinobize.lv":
            raise ValueError("Kino Bize's programme contains an invalid link.")
        section, source_id = match.groups()
        card_ids.add(source_id)
        if section not in FILM_SECTIONS:
            continue
        title = text(link.select_one(".title"))
        if not title or any(ticket["data-movie-id"] != source_id for ticket in card.select("[data-movie-id]")):
            raise ValueError("Kino Bize's film title or ID could not be verified.")
        if PROGRAMME.search(title) or PROGRAMME.search(text(link.select_one(".translate"))):
            continue
        movie = (source_id, title, parts._replace(query="", fragment="").geturl())
        if source_id in movies and movies[source_id] != movie:
            raise ValueError("Kino Bize lists conflicting films for the same ID.")
        movies[source_id] = movie

    # A truncated grid can look valid. Check it against the earlier timetable.
    if any(ticket["data-movie-id"] not in card_ids for ticket in page.select(".schedule.list [data-movie-id]")):
        raise ValueError("Kino Bize's programme is incomplete.")
    if not movies:
        raise ValueError("Kino Bize's programme contains no identifiable films.")
    return list(movies.values())


def parse_details(html, movie):
    page = BeautifulSoup(html, "html.parser")
    canonical = page.find("meta", property="og:url")
    heading = page.select_one(".article.movie .head h1")
    if (
        not canonical or canonical.get("content", "").rstrip("/") != movie["url"].rstrip("/")
        or text(heading) != movie["title"]
    ):
        raise ValueError("Kino Bize's film page does not match the listing.")

    international = text(page.select_one(".article.movie .head .slogan"))
    years = [
        text(value) for value in page.select(".article.movie .key + .value")
        if text(value.find_previous_sibling()).rstrip(":") == "Gads"
    ]
    year = int(years[0]) if len(years) == 1 and re.fullmatch(r"[12][0-9]{3}", years[0]) else None
    if not international and year is None:
        raise ValueError("Kino Bize's film metadata could not be found.")

    image = page.find("meta", property="og:image")
    poster = ""
    if image:
        # Kino Bize publishes HTTP image links even on HTTPS pages.
        parts = urlsplit(image.get("content", ""))
        if (
            parts.scheme in {"http", "https"} and parts.netloc == "www.kinobize.lv"
            and parts.path.startswith(f"/upload/repertoire/{movie['source_id']}/")
        ):
            poster = ORIGIN + parts.path
    return international, year, poster


def listing(client):
    response = client.get(URL)
    response.raise_for_status()
    return Catalogue(parse_listing(response.text))


def details(client, movie):
    response = client.get(movie["url"])
    response.raise_for_status()
    return parse_details(response.text, movie)
