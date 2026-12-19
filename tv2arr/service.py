import json
import logging
from contextlib import nullcontext
from datetime import datetime, timedelta
from threading import Event, Lock, Thread

import httpx

from . import gotify
from .seerr import LANGUAGES, Seerr, SeerrError, existing_request, find_candidates, poster_url
from .sources import apollo, forumcinemas, kinobize, kinogalerija, replay, tv3
from .storage import RIGA, now_stamp
from .titles import movie_title

log = logging.getLogger(__name__)
MATCHING_REVISION = 3
MISSING_RETRY_SECONDS = 24 * 3600
DEFAULT_SOURCES = (tv3, apollo, replay, kinobize, forumcinemas, kinogalerija)


def source_error(error):
    # HTTPX exception strings can include URLs with sensitive query parameters.
    if isinstance(error, httpx.HTTPStatusError):
        return f"HTTP {error.response.status_code} {error.response.reason_phrase}"
    if isinstance(error, httpx.TimeoutException):
        return f"Request timed out ({type(error).__name__})."
    if isinstance(error, httpx.HTTPError):
        return f"Request failed ({type(error).__name__})."
    return str(error) or type(error).__name__


class Service:
    def __init__(self, db, sources=DEFAULT_SOURCES, seerr=Seerr, source_transport=None, gotify_transport=None):
        self.db = db
        self.sources = {source.SLUG: source for source in sources}
        self.seerr = seerr
        self.source_transport = source_transport
        self.gotify_transport = gotify_transport
        self.scan_lock = Lock()
        self.request_lock = Lock()
        self.wake = Event()

    def api(self, settings=None):
        settings = self.db.settings() if settings is None else settings
        return self.seerr(settings["url"], settings["api_key"])

    def source_requests(self, settings=None):
        settings = self.db.settings() if settings is None else settings
        saved = settings.get("source_requests", {})
        legacy_4k = bool(settings["is4k"])
        return {
            slug: saved.get(slug, {"hd": not legacy_4k, "4k": legacy_4k})
            for slug in self.sources
        }

    def request_qualities(self, source, settings=None):
        choices = self.source_requests(settings).get(source, {})
        return tuple(is4k for key, is4k in (("hd", False), ("4k", True)) if choices.get(key))

    def source_client(self):
        return httpx.Client(
            timeout=10, trust_env=False, transport=self.source_transport,
            headers={"User-Agent": "tv2arr/0.1 (public movie catalogue)"},
        )

    def gotify_client(self):
        return httpx.Client(timeout=5, trust_env=False, transport=self.gotify_transport)

    def notify_reviews(self, source):
        config = self.db.config("gotify")
        if not config:
            return
        pending = self.db.rows(
            """SELECT id FROM listings WHERE source=? AND id>? AND gotify_sent_at IS NULL
               AND present=1 AND ignored=0 AND match_state IN ('review','missing') ORDER BY id""",
            (source.SLUG, config["after_id"]),
        )
        if not pending:
            return
        with self.gotify_client() as client:
            for row in pending:
                # The administrator can disconnect or ignore a movie during a long scan.
                if self.db.config("gotify") != config:
                    return
                listing = self.db.movie(row["id"])
                if listing["ignored"] or listing["match_state"] not in {"review", "missing"}:
                    continue
                gotify.send_review(client, config, source, listing)
                self.db.write("UPDATE listings SET gotify_sent_at=? WHERE id=?", (now_stamp(), row["id"]))

    def scan_async(self):
        if not self.scan_lock.acquire(blocking=False):
            return False
        Thread(target=self._scan, name="catalogue-scan", daemon=True).start()
        return True

    def _scan(self):
        try:
            settings = self.db.settings()
            self.db.set_config("scan_started", now_stamp())
            if self.seerr_lookup_due(settings):
                matching_changed = self.db.config("scan_matching_revision", 0) != MATCHING_REVISION
                self.db.write(
                    """UPDATE listings SET match_state='new'
                       WHERE present=1 AND ignored=0 AND match_state IN ('review','missing') AND tmdb_id IS NULL
                       AND (candidates='[]' OR ?)""",
                    (matching_changed,),
                )
                self.db.set_config("scan_lookup_revision", settings["lookup_revision"])
                self.db.set_config("scan_matching_revision", MATCHING_REVISION)
            remaining = settings["limit"]
            for source in self.sources.values():
                try:
                    remaining -= self.scan_source(source, settings | {"limit": remaining})
                except (httpx.HTTPError, ValueError) as error:
                    message = str(error) if isinstance(error, ValueError) else "Could not load the listing."
                    self.db.event("Scan", f"{source.NAME}: {message}", False, source=source.SLUG,
                                  details=source_error(error) if isinstance(error, httpx.HTTPError) else None)
        except Exception as error:
            log.exception("Catalogue scan stopped unexpectedly")
            self.db.event("Scan", "Catalogue scan stopped unexpectedly.", False, details=type(error).__name__)
        finally:
            self.scan_lock.release()

    def scan_source(self, source, settings=None):
        settings = self.db.settings() if settings is None else settings
        configured = settings["url"] and settings["api_key"]
        failures = []
        with self.source_client() as web:
            catalogue = source.listing(web)
            listings = catalogue.listings
            new, baseline = self.db.observe(source.SLUG, listings, now_stamp())
            queue = self.db.rows(
                """SELECT * FROM listings WHERE source=? AND present=1 AND ignored=0
                   AND (enriched=0 OR match_state='new'
                        OR (match_state='missing' AND tmdb_id IS NULL
                            AND (match_checked_at IS NULL OR match_checked_at <= ?))
                        OR (tmdb_id IS NOT NULL AND matched_poster IS NULL)) ORDER BY id""",
                (source.SLUG, now_stamp() - MISSING_RETRY_SECONDS),
            )
            with self.api(settings) if configured else nullcontext() as api:
                for listing in queue:
                    try:
                        if api is None:
                            if not listing["enriched"]:
                                self.enrich(listing, source, web, catalogue)
                        elif listing["tmdb_id"]:
                            if not listing["enriched"]:
                                listing = self.enrich(listing, source, web, catalogue)
                            self.refresh_poster(listing, api)
                        else:
                            self.match(listing, source, web, api, catalogue)
                    except SeerrError as error:
                        message = f"{source.NAME} lookup for {movie_title(listing)}: {error}"
                        failures.append(message)
                        self.db.event("Scan", message, False, source=source.SLUG)
                        if error.status not in {400, 404, 422}:
                            break
                    except (httpx.HTTPError, ValueError) as error:
                        failures.append(f"{movie_title(listing)} (ID {listing['source_id']}): {source_error(error)}")

        auto_count = self.auto_request(source.SLUG, settings)
        notes = []
        if baseline:
            notes.append("First scan saved.")
        if not configured:
            notes.append("Connect Seerr in Settings to look up movies.")
        if failures:
            label = "lookup error" if len(failures) == 1 else "lookup errors"
            notes.append(f"{len(failures)} {label}. Unfinished lookups will retry on a later scan.")
        success = not failures
        try:
            self.notify_reviews(source)
        except gotify.GotifyError as error:
            notes.append(f"{error} Pending alerts will retry on the next scan.")
            success = False
        self.db.event(
            "Scan", " ".join(notes), success, source=source.SLUG, details="\n".join(failures) or None,
            listed_count=len(listings), new_count=new, requested_count=auto_count,
        )
        return auto_count

    def enrich(self, listing, source, web, catalogue):
        if listing["source_id"] in catalogue.details:
            original, year, poster = catalogue.details[listing["source_id"]]
        else:
            original, year, poster = source.details(web, listing)
        self.db.write(
            "UPDATE listings SET original_title=?, year=?, poster=?, enriched=1 WHERE id=?",
            (original, year, poster, listing["id"]),
        )
        return self.db.movie(listing["id"])

    def match(self, listing, source, web, api, catalogue):
        if not listing["enriched"]:
            listing = self.enrich(listing, source, web, catalogue)
        candidates, selected = find_candidates(api, listing)
        if selected:
            self.db.save_match(listing["id"], api.movie(selected), auto=True)
        else:
            self.db.write(
                """UPDATE listings SET match_state=?, tmdb_id=NULL, matched_title=NULL,
                   matched_original_title='', matched_poster=NULL, language=NULL, auto_match=0 WHERE id=?""",
                ("review" if candidates else "missing", listing["id"]),
            )
        self.db.write(
            "UPDATE listings SET candidates=?, match_checked_at=? WHERE id=?",
            (json.dumps(candidates), now_stamp(), listing["id"]),
        )

    def refresh_poster(self, listing, api):
        movie = api.movie(listing["tmdb_id"])
        # NULL means an older match still needs its poster checked; '' means no poster exists.
        self.db.write("UPDATE listings SET matched_poster=? WHERE id=? AND tmdb_id=?",
                      (poster_url(movie), listing["id"], listing["tmdb_id"]))

    def auto_request(self, source, settings):
        if settings["mode"] != "auto" or not settings["url"] or not settings["api_key"]:
            return 0

        listings = self.db.rows(
            """SELECT l.* FROM listings l WHERE l.source=? AND l.present=1 AND l.ignored=0
               AND l.match_state='ready' AND l.tmdb_id IS NOT NULL
               ORDER BY l.first_seen DESC, l.id""",
            (source,),
        )
        count = 0
        for listing in listings:
            for is4k in self.request_qualities(source, settings):
                if count >= settings["limit"]:
                    return count
                if self.db.rows("SELECT 1 FROM history WHERE tmdb_id=? AND is4k=?",
                                (listing["tmdb_id"], is4k)):
                    continue
                try:
                    outcome = self.request(listing["id"], automatic=True, is4k=is4k)
                    count += outcome == "Request sent to Seerr"
                except SeerrError as error:
                    self.db.event("Scan", f"Automatic request: {error}", False, source=source,
                                  details=f"{movie_title(listing)} ({'4K' if is4k else 'HD'})")
                    return count
        return count

    def request(self, listing_id, automatic=False, is4k=None):
        with self.request_lock:
            return self._request(listing_id, automatic, is4k)

    def _request(self, listing_id, automatic, is4k=None):
        settings = self.db.settings()
        listing = self.db.movie(listing_id)
        if listing and listing["ignored"]:
            raise SeerrError("Restore this movie before requesting it.")
        if settings["mode"] == "preview" or (automatic and settings["mode"] != "auto"):
            raise SeerrError("Request sending is disabled by the current mode.")
        if not listing or listing["match_state"] != "ready" or listing["language"] not in LANGUAGES:
            raise SeerrError("Choose a movie with verified Latvian or English original audio first.")
        if automatic and not listing["present"]:
            raise SeerrError("This movie is no longer listed on the source.")
        qualities = self.request_qualities(listing["source"], settings)
        if not qualities or (is4k is not None and is4k not in qualities):
            raise SeerrError("Requests are disabled for this source. Enable HD or 4K in Settings → Sources.")
        if is4k is not None:
            qualities = (is4k,)
        outcomes = [self._request_quality(listing, settings | {"is4k": quality}) for quality in qualities]
        return "Request sent to Seerr" if "Request sent to Seerr" in outcomes else outcomes[-1]

    def _request_quality(self, listing, settings):
        listing_id = listing["id"]
        tmdb_id = listing["tmdb_id"]
        is4k = settings["is4k"]
        previous = self.db.rows("SELECT outcome FROM history WHERE tmdb_id=? AND is4k=?", (tmdb_id, is4k))
        if previous and previous[0]["outcome"] != "Confirmation needed":
            return "Already in movie history"

        with self.api(settings) as api:
            movie = api.movie(tmdb_id)
            if movie.get("originalLanguage") not in LANGUAGES:
                self.db.save_match(listing_id, movie)
                raise SeerrError("Seerr must verify that the original language is Latvian or English.")
            if movie.get("originalTitle"):
                self.db.write("UPDATE listings SET matched_original_title=? WHERE id=?",
                              (movie["originalTitle"], listing_id))
                listing = self.db.movie(listing_id)
            existing, seerr_id = existing_request(movie, is4k)
            if existing:
                self.record(listing, existing, seerr_id, is4k=is4k)
                return existing
            if previous:
                raise SeerrError("The earlier submission is still unconfirmed. No duplicate was sent.")

            self.record(listing, "Confirmation needed", is4k=is4k)
            try:
                seerr_id = api.submit(tmdb_id, settings)
            except SeerrError as error:
                if not error.uncertain:
                    self.db.write("DELETE FROM history WHERE tmdb_id=? AND is4k=?", (tmdb_id, is4k))
                raise
            self.record(listing, "Request sent to Seerr", seerr_id, is4k=is4k)
            return "Request sent to Seerr"

    def record(self, listing, outcome, seerr_id=None, *, is4k=False):
        self.db.write(
            """INSERT INTO history VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(tmdb_id, is4k) DO UPDATE SET title=excluded.title,
                   outcome=excluded.outcome, seerr_id=excluded.seerr_id""",
            (listing["tmdb_id"], movie_title(listing), listing["source"], now_stamp(), outcome, seerr_id, is4k),
        )

    def maintenance_if_due(self, now):
        local = datetime.fromtimestamp(now, RIGA)
        scheduled = local.date()
        if local.hour < 4:
            scheduled -= timedelta(days=1)
        day = scheduled.isoformat()
        if self.db.config("maintenance", "") < day:
            with self.request_lock:
                self.db.maintain(now, day)

    def schedule_tick(self, now):
        self.maintenance_if_due(now)
        settings = self.db.settings()
        last = self.db.config("scan_started")
        scheduled = last is not None and now - last >= settings["interval"] * 3600
        if scheduled or self.seerr_lookup_due(settings):
            self.scan_async()

    def seerr_lookup_due(self, settings):
        return bool(
            settings["url"] and settings["api_key"]
            and (
                settings["lookup_revision"] != self.db.config("scan_lookup_revision", -1)
                or self.db.config("scan_matching_revision", 0) != MATCHING_REVISION
            )
        )

    def run_scheduler(self):
        while True:
            try:
                self.schedule_tick(now_stamp())
            except Exception as error:
                log.exception("Scheduled maintenance could not finish")
                try:
                    self.db.event("Maintenance", "Scheduled maintenance could not finish.", False,
                                  details=type(error).__name__)
                except Exception:
                    log.exception("Could not save maintenance error")
                self.wake.wait(300)
            else:
                self.wake.wait(30)
            self.wake.clear()
