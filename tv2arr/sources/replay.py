import re

from . import Catalogue

NAME = "LSM Telpa"
# Keep existing source preferences and history across the REplay migration.
SLUG = "replay"
URL = "https://telpa.lsm.lv/filmas"
API_URL = "https://telpa.lsm.lv/api/products/vods"
POSTER_ORIGIN = "https://r.dcs.redcdn.pl"
# The image server redirects browsers to regional nodes under this domain.
POSTER_CSP = "https://*.dcs.redcdn.pl"
CATEGORY_ID = 8279  # Visas filmas
PAGE_SIZE = 50
MAX_PAGES = 100

# Only remove known descriptive suffixes; preserve dots within the movie title.
TITLE_SUFFIX = re.compile(
    r"(?:\.\s+|(?<=[!?])\s+)"
    r"(?:(?:Latvijas|Lietuvas|Igaunijas)\s+)?"
    r"(?:mākslas filma|ģimenes filma|romantiska filma|"
    r"(?:vēsturiska|psiholoģiska|biogrāfiska|pieaugšanas|komiska)\s+drāma|"
    r"krimināldrāma|drāma|kriminālkomēdija|komēdija|trilleris|mūzikls)\.?$",
    re.IGNORECASE,
)


def poster_url(images):
    if not isinstance(images, dict):
        return ""
    for aspect in ("3x4", "16x9"):
        variants = images.get(aspect)
        if not isinstance(variants, list):
            continue
        for image in variants:
            url = image.get("url") if isinstance(image, dict) else None
            if not isinstance(url, str):
                continue
            if url.startswith("//"):
                url = "https:" + url
            if url.startswith(POSTER_ORIGIN + "/"):
                return url
    return ""


def parse_item(item):
    if not isinstance(item, dict):
        raise ValueError("Telpa's catalogue contains an invalid entry.")
    product_id = item.get("id")
    category = item.get("mainCategory")
    if (
        type(product_id) is not int or product_id < 1
        or not isinstance(category, dict) or category.get("id") != CATEGORY_ID
        or not isinstance(item.get("type"), str) or not item["type"]
        or not isinstance(item.get("contentKind"), str) or not item["contentKind"]
        or type(item.get("clip")) is not bool
    ):
        raise ValueError("Telpa's movie identity or category could not be verified.")
    if item["type"] != "VOD" or item["contentKind"] != "VIDEO" or item["clip"]:
        return None

    title, slug = item.get("title"), item.get("slug")
    if not isinstance(title, str) or not isinstance(slug, str) or not re.fullmatch(r"[a-z0-9-]+", slug):
        raise ValueError("Telpa's movie title or slug is invalid.")
    title = TITLE_SUFFIX.sub("", title.strip()).strip()
    url = f"{URL},{CATEGORY_ID}/{slug},{product_id}"
    if not title or item.get("webUrl") != url:
        raise ValueError("Telpa's movie title or link could not be verified.")
    # Telpa's product IDs and the old REplay media IDs are independent.
    return f"telpa:{product_id}", title, url


def metadata(item):
    original = item.get("originalTitle")
    year = item.get("year")
    return (
        original.strip() if isinstance(original, str) else "",
        year if type(year) is int and 1000 <= year <= 2999 else None,
        poster_url(item.get("images")),
    )


def listing(client):
    catalogue = Catalogue([])
    seen = set()
    total = None
    for offset in range(0, MAX_PAGES * PAGE_SIZE, PAGE_SIZE):
        response = client.get(
            API_URL,
            params={"platform": "BROWSER", "mainCategoryId[]": CATEGORY_ID,
                    "firstResult": offset, "maxResults": PAGE_SIZE},
            headers={"Accept": "application/json", "Referer": URL},
        )
        response.raise_for_status()
        try:
            batch = response.json()
        except ValueError:
            raise ValueError("Telpa's movie catalogue did not return valid JSON.") from None
        if not isinstance(batch, dict) or not isinstance(batch.get("meta"), dict):
            raise ValueError("Telpa's movie catalogue is invalid.")
        meta, items = batch["meta"], batch.get("items")
        count = meta.get("totalCount")
        if (
            type(count) is not int or not 1 <= count <= MAX_PAGES * PAGE_SIZE
            or (total is not None and count != total)
            or meta.get("firstResult") != offset or meta.get("maxResults") != PAGE_SIZE
            or not isinstance(items, list) or len(items) != min(PAGE_SIZE, count - offset)
        ):
            raise ValueError("Telpa's movie catalogue is empty, incomplete or changed during pagination.")
        total = count
        for item in items:
            movie = parse_item(item)
            if item["id"] in seen:
                raise ValueError("Telpa repeated a movie while paging through the catalogue.")
            seen.add(item["id"])
            if movie:
                catalogue.listings.append(movie)
                catalogue.details[movie[0]] = metadata(item)
        if len(seen) == total:
            if not catalogue.listings:
                raise ValueError("Telpa's catalogue contains no movies.")
            return catalogue
    raise ValueError("Telpa's movie catalogue exceeded the pagination limit.")
