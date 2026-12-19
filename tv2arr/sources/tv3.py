import json
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from . import Catalogue

NAME = "TV3 Play"
SLUG = "tv3"
URL = "https://play.tv3.lv/filmas/"
PRODUCT_META = "cXenseParse:zfv-playProduct"
YEAR = re.compile(r"[12]\d{3}")


def movie_link(href):
    parts = urlsplit(urljoin(URL, href))
    product = re.fullmatch(r"/filmas/[^/]+-(\d+)/?", parts.path)
    if product and parts.scheme == "https" and parts.netloc == "play.tv3.lv":
        return product[1], parts._replace(query="", fragment="").geturl()
    return None


def parse_listing(html):
    page = BeautifulSoup(html, "html.parser")
    heading = next(
        (h for h in page.select(".tv3-play-block h2") if h.get_text(" ", strip=True) == "Jaunākās filmas"),
        None,
    )
    if heading is None:
        raise ValueError("TV3's latest movies section could not be found.")

    movies = {}
    for link in heading.find_parent(class_="tv3-play-block").select("h3.tv3-post-title a[href]"):
        product = movie_link(link["href"])
        title = link.get_text(" ", strip=True)
        if product and title:
            source_id, url = product
            movies[source_id] = (source_id, title, url)

    if not movies:
        raise ValueError("No movie cards found in TV3's latest movies section.")
    return list(movies.values())


def video_details(page, source_id):
    posts = page.select(".tv3-tvplay-video-single-post[data-video-id]")
    if len(posts) != 1 or posts[0]["data-video-id"] != source_id:
        raise ValueError("TV3 movie metadata could not be verified.")

    def og(name):
        tag = page.find("meta", property="og:" + name)
        return tag.get("content", "").strip() if tag else ""

    url = og("url")
    link = movie_link(url) if url else None
    if og("type") not in {"", "video.movie"} or (url and (not link or link[0] != source_id)):
        raise ValueError("TV3 movie metadata could not be verified.")

    # TV3 marks ratings and availability badges as special. The release
    # date in the page head is the broadcast date, not the production year.
    labels = [
        tag.get_text(" ", strip=True) for tag in posts[0].select(
            ".tv3-video-post-labels .tv3-video-post-label:not(.tvplay-video-label__special)"
        )
    ]
    years = [text for text in labels if YEAR.fullmatch(text)]
    titles = [text for text in labels if text and not YEAR.fullmatch(text)]
    if not years and not titles:
        raise ValueError("TV3 movie details could not be found.")
    return titles[0] if len(titles) == 1 else "", years[0] if len(years) == 1 else "", og("image")


def parse_details(html, source_id):
    page = BeautifulSoup(html, "html.parser")

    def meta(suffix):
        tag = page.find("meta", attrs={"name": PRODUCT_META + suffix})
        return tag.get("content", "").strip() if tag else ""

    product_id = meta("Id")
    if product_id:
        if product_id != source_id:
            raise ValueError("TV3 movie metadata could not be verified.")
        try:
            label = json.loads(meta("LabeloriginalTitle") or "{}")
            original = label.get("text") if isinstance(label, dict) else None
        except ValueError:
            original = None
        year, poster = meta("Year"), meta("Image3x4")
    else:
        original, year, poster = video_details(page, source_id)

    parts = urlsplit(poster)
    return (
        original.strip() if isinstance(original, str) else "",
        int(year) if YEAR.fullmatch(year) else None,
        poster if parts.scheme == "https" and parts.netloc == "tv3cdn.lv" else "",
    )


def listing(client):
    response = client.get(URL)
    response.raise_for_status()
    return Catalogue(parse_listing(response.text))


def details(client, movie):
    url = movie["url"]
    source_id = movie["source_id"]
    for _ in range(4):
        response = client.get(url)
        if not response.has_redirect_location:
            response.raise_for_status()
            return parse_details(response.text, source_id)
        redirect = movie_link(urljoin(url, response.headers["location"]))
        if not redirect or redirect[0] != source_id:
            raise ValueError("TV3 redirected the movie to an unexpected page.")
        url = redirect[1]
    raise ValueError("TV3 sent too many redirects for the movie.")
