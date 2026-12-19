import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from . import Catalogue

NAME = "Kino Galerija"
SLUG = "kinogalerija"
ORIGIN = "https://www.kinogalerija.lv"
URL = ORIGIN + "/index.php/lv/sodien-2"
PROGRAMME = re.compile(r"\b(?:īsfilmu programma|filmu programma|kino seansi|teātra izrāde)\b", re.I)


def text(tag):
    return " ".join(tag.get_text(" ").split())


def parse_listing(html):
    page = BeautifulSoup(html, "html.parser")
    movies = {}
    # Only the weekly timetable lists screenings. The sidebar also contains promotions.
    for screening in page.select("#content .m_week .week_d"):
        link = screening.select_one("a[href]")
        fields = link.select(":scope > div > div") if link else []
        if len(fields) != 2 or not re.fullmatch(r"\d{1,2}[.:]\d{2}", text(fields[0])):
            raise ValueError("Kino Galerija's screening format could not be verified.")
        parts = urlsplit(urljoin(URL, link["href"]))
        match = re.fullmatch(r"/index\.php/lv/sodien-2/event/([1-9][0-9]*)/?", parts.path)
        if not match or parts.scheme != "https" or parts.netloc != "www.kinogalerija.lv":
            raise ValueError("Kino Galerija's film link could not be verified.")

        # A line break separates the Latvian title from the optional original title.
        title_field = fields[1]
        if title_field.br:
            for sibling in list(title_field.br.next_siblings):
                sibling.extract()
        title = text(title_field)
        if not title:
            raise ValueError("Kino Galerija's schedule contains an unnamed film.")
        if PROGRAMME.search(title):
            continue
        source_id = match[1]
        movie = (source_id, title, f"{URL}/event/{source_id}")
        if source_id in movies and movies[source_id] != movie:
            raise ValueError("Kino Galerija lists conflicting titles for the same event.")
        movies[source_id] = movie

    if not movies or not page.select_one("#footer"):
        raise ValueError("Kino Galerija's weekly schedule is empty or incomplete.")
    return list(movies.values())


def production_year(page):
    # Country and year are normally together. Some films use a year and runtime
    # on their own line instead. Ignore dates in showtimes and plot summaries.
    years = set()
    for paragraph in page.select("#content > p"):
        line = text(paragraph)
        match = re.fullmatch(r"Valsts:\s*[^\d]+,\s*([12]\d{3})\.?", line, re.I)
        if not match:
            match = re.fullmatch(r"([12]\d{3})\.\s+\d{1,2}(?:[.:]|h\s*)[0-5]\d", line)
        if match:
            years.add(int(match[1]))
    return years.pop() if len(years) == 1 else None


def parse_details(html, movie):
    page = BeautifulSoup(html, "html.parser")
    base = page.select_one("base[href]")
    heading = page.select_one("#content .custom_mid h2")
    if not base or base["href"].rstrip("/") != movie["url"] or not heading:
        raise ValueError("Kino Galerija's event page does not match the listing.")
    subtitle = heading.select_one(".cm_coment")
    original = text(subtitle.extract()) if subtitle else ""
    if text(heading) != movie["title"]:
        raise ValueError("Kino Galerija's film title does not match the schedule.")

    image = page.select_one("#content .evnt > img[src]")
    poster = ""
    if image:
        parts = urlsplit(urljoin(ORIGIN, image["src"]))
        if parts.scheme == "https" and parts.netloc == "www.kinogalerija.lv" and parts.path.startswith("/images/"):
            poster = ORIGIN + parts.path
    return original, production_year(page), poster


def listing(client):
    response = client.get(URL)
    response.raise_for_status()
    return Catalogue(parse_listing(response.text))


def details(client, movie):
    response = client.get(movie["url"])
    response.raise_for_status()
    return parse_details(response.text, movie)
