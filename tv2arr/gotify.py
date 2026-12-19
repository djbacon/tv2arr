import re

import httpx

from .titles import movie_title


class GotifyError(Exception):
    pass


def connection(url, token, current):
    url = url.strip().rstrip("/")
    try:
        parsed = httpx.URL(url)
    except httpx.InvalidURL:
        raise ValueError("Enter a valid Gotify URL.") from None
    if (
        len(url) > 512 or parsed.scheme not in {"http", "https"} or not parsed.host
        or parsed.userinfo or (parsed.port is not None and not 1 <= parsed.port <= 65535)
        or re.search(r"[\s\\?#]", url)
    ):
        raise ValueError("Enter a Gotify server URL without credentials, query or fragment.")
    token = token.strip()
    if not token and url == current.get("url"):
        token = current["token"]
    if not re.fullmatch(r"[!-~]{1,512}", token):
        raise ValueError("Enter a Gotify application token for this URL.")
    return {"url": url, "token": token}


def send(client, config, title, message, link):
    try:
        response = client.post(
            config["url"] + "/message",
            headers={"X-Gotify-Key": config["token"]},
            json={
                "title": title, "message": f"{message}\n{link}", "priority": 5,
                "extras": {"client::notification": {"click": {"url": link}}},
            },
        )
    except (httpx.HTTPError, httpx.InvalidURL):
        raise GotifyError("Could not reach Gotify.") from None
    if not response.is_success:
        raise GotifyError(f"Gotify returned HTTP {response.status_code}.")
    try:
        result = response.json()
    except ValueError:
        result = None
    if not isinstance(result, dict) or type(result.get("id")) is not int or result["id"] < 1:
        raise GotifyError("Gotify did not return a message ID.")


def send_review(client, config, source, listing):
    title = movie_title(listing)
    if listing["year"]:
        title += f" ({listing['year']})"
    if listing["match_state"] == "missing":
        reason = "Seerr found no TMDb candidates."
    elif listing["tmdb_id"]:
        reason = "Seerr could not verify the original language."
    else:
        reason = "Choose a match in tv2arr."
    send(client, config, f"Review needed: {title}", f"{source.NAME} · {reason}",
         f"{config['movies_url']}/{listing['id']}")
