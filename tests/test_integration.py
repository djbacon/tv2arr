import json
import re
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

import httpx
from bs4 import BeautifulSoup

from tv2arr.app import create_app
from tv2arr.seerr import Seerr, SeerrError
from tv2arr.service import MISSING_RETRY_SECONDS, Service
from tv2arr.sources import apollo, forumcinemas, kinobize, kinogalerija, replay, tv3
from tv2arr.storage import RIGA, Storage, now_stamp, retention_cutoff

PASSWORD = "temporary-test-password"
API_KEY = "temporary-test-key"
GOTIFY_TOKEN = "temporary-gotify-token"
GOTIFY_URL = "http://gotify:8080/push"


class IntegrationTest(unittest.TestCase):
    def setUp(self):
        data = tempfile.TemporaryDirectory()
        self.addCleanup(data.cleanup)
        self.posts = []
        self.notifications = []
        self.gotify_status = 200
        self.movie_language = "en"
        self.movie_original_title = ""
        self.movie_poster_path = None
        self.movie_lookups = []
        self.remote_has_request = False
        self.timed_out = False
        self.search_available = True
        self.search_queries = []
        self.rejected_title = ""
        self.reject_latvian_locale = False
        self.source_ids = [101]
        self.apollo_feed = []
        self.replay_items = []
        self.replay_failed_page = None
        self.source_calls = []
        self.config = {
            "TESTING": True, "DATA_DIR": data.name, "ADMIN_PASSWORD": PASSWORD,
            "LAN_IP": "192.168.2.5", "LAN_CIDR": "192.168.2.0/24",
        }
        self.app = create_app(self.config, start_scheduler=False, service_factory=self.service_factory)
        self.service = self.app.extensions["tv2arr"]
        self.db = self.service.db
        self.browser = self.app.test_client()

    def service_factory(self, db):
        return Service(
            db, sources=(tv3,), seerr=lambda url, key: Seerr(url, key, httpx.MockTransport(self.fake_seerr)),
            source_transport=httpx.MockTransport(self.fake_tv3),
            gotify_transport=httpx.MockTransport(self.fake_gotify),
        )

    def fake_gotify(self, request):
        self.assertEqual(request.method, "POST")
        self.assertEqual(str(request.url), GOTIFY_URL + "/message")
        self.assertEqual(request.headers["X-Gotify-Key"], GOTIFY_TOKEN)
        self.assertNotIn("X-Api-Key", request.headers)
        self.notifications.append(json.loads(request.content))
        if self.gotify_status == 0:
            raise httpx.ReadTimeout(GOTIFY_TOKEN)
        if self.gotify_status != 200:
            return httpx.Response(self.gotify_status, text=GOTIFY_TOKEN)
        return httpx.Response(200, json={"id": len(self.notifications)})

    def fake_tv3(self, request):
        self.source_calls.append(str(request.url))
        if str(request.url) == apollo.FEED_URL:
            return httpx.Response(200, json=self.apollo_feed)
        if request.url.host == "telpa.lsm.lv" and request.url.path == "/api/products/vods":
            start = int(request.url.params["firstResult"])
            limit = int(request.url.params["maxResults"])
            if start // limit + 1 == self.replay_failed_page:
                return httpx.Response(503)
            return httpx.Response(200, json={
                "meta": {"totalCount": len(self.replay_items), "firstResult": start, "maxResults": limit},
                "items": self.replay_items[start:start + limit],
            })
        if request.url.path == "/filmas/":
            cards = "".join(
                f'<h3 class="tv3-post-title"><a href="/filmas/filma-{sid}/">Filma {sid}</a></h3>'
                for sid in self.source_ids
            )
            return httpx.Response(200, text=f"""
                <div class="tv3-play-block"><h2>Jaunākās filmas</h2>{cards}</div>
                <div class="tv3-play-block"><h2>Citas filmas</h2>
                   <h3 class="tv3-post-title"><a href="/filmas/ignore-999/">Ignore</a></h3>
                </div>
            """)
        sid = re.search(r"(\d+)/$", request.url.path)[1]
        if request.url.path == "/filmas/filma-101/":
            return httpx.Response(301, headers={"Location": "/filmas/original-101/"})
        if request.url.path == "/filmas/original-101/":
            return httpx.Response(200, text="""
                <meta property="og:url" content="https://play.tv3.lv/filmas/original-101/">
                <meta property="og:image" content="https://tv3cdn.lv/frame-101.jpg">
                <div class="tv3-tvplay-video-single-post" data-video-id="101">
                    <div class="tv3-video-post-labels">
                        <span class="tv3-video-post-label">2024</span>
                        <span class="tv3-video-post-label">Original 101</span>
                    </div>
                </div>
            """)
        return httpx.Response(200, text=f"""
            <meta name="{tv3.PRODUCT_META}Id" content="{sid}">
            <meta name="{tv3.PRODUCT_META}Year" content="2024">
            <meta name="{tv3.PRODUCT_META}LabeloriginalTitle" content='{{"text":"Original {sid}"}}'>
            <meta name="{tv3.PRODUCT_META}Image3x4" content="https://tv3cdn.lv/frame-{sid}.jpg">
        """)

    def fake_seerr(self, request):
        self.assertEqual(request.headers["x-api-key"], API_KEY)
        path = request.url.path
        if path == "/seerr/api/v1/auth/me":
            return httpx.Response(200, json={"id": 1})
        if path == "/seerr/api/v1/search":
            self.assertEqual(request.url.params.get("page"), "1")
            self.search_queries.append(request.url.params["query"])
            if not self.search_available:
                return httpx.Response(200, json={"results": []})
            title = request.url.params["query"]
            if title == self.rejected_title:
                return httpx.Response(400, json={"message": f"Invalid search query. {API_KEY}"})
            if self.reject_latvian_locale and request.url.params.get("language") == "lv":
                return httpx.Response(400, json={"message": "Unsupported language parameter."})
            if title == "The Matrix":
                return httpx.Response(200, json={"results": [
                    {"id": 603, "title": title, "mediaType": "movie"},
                ]})
            sid = int(title.split()[-1])
            return httpx.Response(200, json={"results": [
                {
                    "id": sid, "title": title, "originalTitle": f"Original {sid}",
                    "originalLanguage": self.movie_language, "releaseDate": "2024-02-03", "mediaType": "movie",
                },
                {
                    "id": sid + 1000, "title": title, "originalTitle": title,
                    "releaseDate": "2024-02-03", "mediaType": "tv",
                },
            ]})
        if path.startswith("/seerr/api/v1/movie/"):
            sid = int(path.split("/")[-1])
            self.movie_lookups.append(sid)
            movie = {"id": sid, "title": f"Original {sid}", "originalLanguage": self.movie_language,
                     "posterPath": self.movie_poster_path}
            if self.movie_original_title:
                movie["originalTitle"] = self.movie_original_title
            if self.remote_has_request:
                movie["mediaInfo"] = {"status": 2, "requests": [{"id": 52, "status": 1}]}
            return httpx.Response(200, json=movie)
        if path == "/seerr/api/v1/request":
            self.posts.append(json.loads(request.content))
            if self.timed_out:
                raise httpx.ReadTimeout("simulated lost response")
            return httpx.Response(201, json={"id": 52})
        self.fail(f"Unexpected Seerr route {path}")

    def csrf(self, url):
        page = self.browser.get(url)
        self.assertEqual(page.status_code, 200)
        return re.search(r'name="csrf" value="([^"]+)"', page.get_data(as_text=True))[1]

    def submit_connection(self, mode="manual"):
        response = self.browser.post("/login", data={"csrf": self.csrf("/login"), "password": PASSWORD})
        self.assertEqual(response.status_code, 303)
        response = self.browser.post("/settings?tab=connections", data={
            "csrf": self.csrf("/settings"), "url": "http://seerr:5055/seerr/",
            "api_key": API_KEY, "action": "test",
        }, follow_redirects=True)
        if self.db.settings()["url"]:
            self.browser.post("/settings?tab=requests", data={
                "csrf": self.csrf("/settings?tab=requests"), "mode": mode, "interval": 6, "limit": 2,
            })
        return response

    def connect(self, mode="manual"):
        response = self.submit_connection(mode)
        self.assertIn("Seerr connection verified", response.get_data(as_text=True))
        self.assertNotIn(API_KEY, response.get_data(as_text=True))

    def scan(self):
        self.service.scan_source(tv3)

    def save_gotify(self, **fields):
        return self.browser.post("/settings?tab=gotify", data={
            "csrf": self.csrf("/settings?tab=gotify"), "gotify_url": GOTIFY_URL + "/",
            "gotify_token": GOTIFY_TOKEN, "action": "test", **fields,
        }, follow_redirects=True)

    def test_gotify_connection_is_independent_and_protects_the_token(self):
        self.browser.post("/login", data={"csrf": self.csrf("/login"), "password": PASSWORD})
        self.assertEqual(self.browser.post("/settings?tab=gotify").status_code, 403)
        initial = self.db.settings()
        page = self.save_gotify().get_data(as_text=True)
        self.assertIn("Gotify test sent", page)
        self.assertNotIn(GOTIFY_TOKEN, page)
        self.assertIn("http://localhost/movies?view=review", self.notifications[0]["message"])
        self.assertEqual(self.db.settings(), initial)
        saved = self.db.config("gotify")
        self.assertEqual(saved["url"], GOTIFY_URL)
        self.assertIn("Gotify test sent", self.save_gotify(gotify_token="").get_data(as_text=True))
        for fields in ({"gotify_url": "https://other", "gotify_token": ""},
                       {"gotify_url": "http://user:pass@gotify"}, {"gotify_url": "http://gotify?token=x"},
                       {"gotify_url": "http://gotify:65536"}, {"gotify_token": "bad\nheader"}):
            self.assertIn("Settings were not saved", self.save_gotify(**fields).get_data(as_text=True))
        self.assertEqual(len(self.notifications), 2)
        for status in (0, 302, 401, 204):
            self.gotify_status = status
            page = self.save_gotify().get_data(as_text=True)
            self.assertIn("Settings were not saved", page)
            self.assertNotIn(GOTIFY_TOKEN, page)
            self.assertEqual(self.db.config("gotify"), saved)
        self.save_gotify(action="disconnect")
        self.assertIsNone(self.db.config("gotify"))

    def test_gotify_skips_backlog_and_notifies_once_across_retries_and_restart(self):
        self.connect("preview")
        self.search_available = False
        self.scan()
        self.save_gotify()
        self.source_ids.extend([102, 103])
        self.scan()
        self.assertEqual(len(self.notifications), 3)
        for index, sid in ((1, 102), (2, 103)):
            alert = self.notifications[index]
            self.assertIn(f"Original {sid} (2024)", alert["title"])
            self.assertIn("TV3 Play", alert["message"])
            self.assertIn("no TMDb candidates", alert["message"])
            link = f"http://localhost/movies/{index + 1}"
            self.assertIn(link, alert["message"])
            self.assertEqual(alert["extras"]["client::notification"]["click"]["url"], link)
        self.service = self.service_factory(Storage(self.db.path))
        self.db.write("UPDATE listings SET match_checked_at=0")
        self.scan()
        self.assertEqual(len(self.notifications), 3)
        self.save_gotify(action="disconnect")
        self.source_ids.append(104)
        self.scan()
        self.save_gotify()
        self.scan()
        self.assertEqual(len(self.notifications), 4)  # Only the new connection test.

    def test_gotify_only_alerts_after_lookup_confirms_review(self):
        self.connect("auto")
        self.save_gotify()
        self.scan()
        self.assertEqual(len(self.posts), 1)
        self.source_ids.append(102)
        self.movie_language = "fr"
        self.scan()
        self.source_ids.append(103)
        self.movie_language = ""
        self.rejected_title = "Original 103"
        self.scan()
        self.assertEqual(self.db.movie(3)["match_state"], "new")
        self.assertEqual(len(self.notifications), 1)
        self.rejected_title = ""
        self.scan()
        self.assertIn("original language", self.notifications[-1]["message"])
        self.source_ids.append(104)
        with patch("tv2arr.service.find_candidates", return_value=([{"id": 104}], None)):
            self.scan()
        self.assertIn("Choose a match", self.notifications[-1]["message"])
        self.assertEqual(len(self.notifications), 3)

    def test_gotify_failure_retries_only_pending_visible_reviews(self):
        self.connect()
        self.save_gotify()
        self.search_available = False
        self.source_ids.extend([102, 103, 104])
        self.gotify_status = 503
        self.scan()
        event = self.db.rows("SELECT * FROM events ORDER BY id DESC LIMIT 1")[0]
        self.assertFalse(event["success"])
        self.assertIn("Gotify returned HTTP 503", event["message"])
        self.assertNotIn(GOTIFY_TOKEN, str(dict(event)))
        self.assertEqual(event["new_count"], 4)
        self.assertIsNone(self.db.movie(1)["gotify_sent_at"])
        self.db.write("UPDATE listings SET ignored=1 WHERE id=2")
        self.db.save_match(3, {"id": 103, "title": "Original 103", "originalLanguage": "en"})
        self.source_ids.remove(104)
        self.gotify_status = 200
        self.notifications.clear()
        self.scan()
        self.scan()
        self.assertEqual(len(self.notifications), 1)
        self.assertIn("Original 101", self.notifications[0]["title"])
        self.assertIsNotNone(self.db.movie(1)["gotify_sent_at"])

    def test_tv3_retries_unfinished_lookup_after_layout_change(self):
        self.connect()
        with patch.object(tv3, "parse_details", side_effect=ValueError("Unverified metadata")):
            self.scan()
        self.assertFalse(self.db.movie(1)["enriched"])
        self.scan()
        movie = self.db.movie(1)
        self.assertEqual((movie["original_title"], movie["year"], movie["tmdb_id"]), ("Original 101", 2024, 101))
        event = self.db.rows("SELECT * FROM events ORDER BY id DESC LIMIT 1")[0]
        self.assertEqual((event["success"], event["listed_count"], event["new_count"]), (1, 1, 0))
        self.assertEqual(self.posts, [])

    def test_scan_events_store_source_and_actual_new_request_counts(self):
        self.connect()
        self.scan()
        first = self.db.rows("SELECT * FROM events ORDER BY id DESC LIMIT 1")[0]
        self.assertEqual((first["source"], first["listed_count"], first["new_count"], first["requested_count"]),
                         ("tv3", 1, 1, 0))
        self.assertEqual(first["message"], "First scan saved.")
        self.db.set_config("settings", self.db.settings() | {"mode": "auto"})
        self.scan()
        requested = self.db.rows("SELECT * FROM events ORDER BY id DESC LIMIT 1")[0]
        self.assertEqual((requested["listed_count"], requested["new_count"], requested["requested_count"]), (1, 0, 1))
        self.assertEqual(requested["message"], "")
        self.scan()
        repeated = self.db.rows("SELECT * FROM events ORDER BY id DESC LIMIT 1")[0]
        self.assertEqual(repeated["requested_count"], 0)
        self.enable_apollo((101,))
        self.service.scan_source(apollo)
        duplicate = self.db.rows("SELECT * FROM events ORDER BY id DESC LIMIT 1")[0]
        self.assertEqual((duplicate["source"], duplicate["listed_count"], duplicate["new_count"], duplicate["requested_count"]),
                         ("apollo", 1, 1, 0))
        self.assertEqual(len(self.posts), 1)

    def test_activity_tables_show_legacy_counts_zeroes_and_error_notes(self):
        self.connect()
        self.db.event("Scan", "REplay.lv: 65 listed, 0 new. 1 requests sent.")
        self.db.event("Scan", "1 lookup errors. <retry later>", False, source="tv3",
                      listed_count=1, new_count=0, requested_count=0)
        self.db.event("Maintenance", "Removed 12 expired entries.")
        for url, headers in (("/", {}), ("/", {"X-TV2ARR-Refresh": "1"}),
                             ("/history?tab=maintenance", {})):
            with self.subTest(url=url, headers=headers):
                response = self.browser.get(url, headers=headers)
                self.assertEqual(response.status_code, 200)
                page = BeautifulSoup(response.data, "html.parser")
                self.assertEqual([h.get_text() for h in page.select(".scan-table thead th")],
                                 ["Time", "Activity", "Result", "Source", "Listed", "New", "Requested", "Notes"])
                rows = [[cell.get_text() for cell in row.select("td")] for row in page.select(".scan-table tbody tr")]
                self.assertEqual(rows[0][3:7], ["-", "-", "-", "-"])
                self.assertEqual(rows[1][3:7], ["TV3 Play", "1", "0", "0"])
                self.assertEqual(rows[1][7], "1 lookup errors. <retry later>")
                self.assertEqual(rows[2][3:], ["REplay.lv", "65", "0", "1", "-"])
                self.assertIsNone(page.find("retry"))
                buttons = page.select(".scan-table [data-activity-row] button[aria-haspopup=dialog]")
                self.assertEqual(len(buttons), 3)
                self.assertEqual(len(page.select("dialog#activity-dialog")), 0 if headers else 1)
                log = self.browser.get(buttons[2]["data-log-url"]).get_json()
                self.assertEqual(log["log"], "REplay.lv: 65 listed, 0 new. 1 requests sent.")
                self.assertEqual((log["listed"], log["new"], log["requested"]), (65, 0, 1))
                maintenance = self.browser.get(buttons[0]["data-log-url"]).get_json()
                self.assertEqual(maintenance["log"], "Removed 12 expired entries.")
                self.assertIsNone(maintenance["listed"])

    def test_dashboard_links_to_scan_history_even_after_live_refresh(self):
        self.connect()
        self.scan()
        for headers in ({}, {"X-TV2ARR-Refresh": "1"}):
            page = BeautifulSoup(self.browser.get("/", headers=headers).data, "html.parser")
            activity = page.select_one('[data-refresh="activity"]')
            self.assertEqual(activity.select_one(".section-heading a")["href"], "/history?tab=maintenance")
            self.assertEqual(len(page.select("a.metric")), 4)
            self.assertEqual(activity.select_one(".activity-source").get_text(), "TV3 Play")
            self.assertEqual(activity.select_one(".activity-result").get_text(), "Success")
            self.assertEqual(activity.select_one(".activity-result .icon")["aria-hidden"], "true")
            self.assertIsNotNone(activity.select_one("[data-has-source] .activity-open[data-log-url]"))

    def test_activity_details_require_login_and_return_the_entire_log_as_data(self):
        details = "First failure\n" + "<script>unsafe()</script>" * 100 + "\nLast failure"
        self.db.event("Scan", "Lookup failed.", False, source="tv3", details=details,
                      listed_count=24, new_count=1, requested_count=0)
        self.assertEqual(self.browser.get("/activity/1").location, "/login")
        self.connect()
        self.assertEqual(self.browser.get("/activity/999").status_code, 404)
        self.assertNotIn("First failure", self.browser.get("/").get_data(as_text=True))
        response = self.browser.get("/activity/1")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        entry = response.get_json()
        self.assertEqual(entry["source"], "TV3 Play")
        self.assertFalse(entry["success"])
        self.assertEqual(entry["log"], "Lookup failed.\n\n" + details)
        self.assertIsNone(BeautifulSoup(self.browser.get("/history").data, "html.parser").select_one("#activity-dialog"))

    def test_activity_details_include_every_failed_lookup_with_or_without_seerr(self):
        self.sign_in_on_lan()
        self.source_ids = [101, 102, 103]
        for configured in (False, True):
            with self.subTest(configured=configured):
                if configured:
                    self.db.set_config("settings", self.db.settings() | {"url": "http://seerr", "api_key": API_KEY})
                failures = [
                    ValueError("Movie metadata could not be verified."),
                    httpx.ReadTimeout("private connection details"),
                    httpx.HTTPStatusError("private URL", request=httpx.Request("GET", "https://example.org"),
                                          response=httpx.Response(503)),
                ]
                with patch.object(tv3, "details", side_effect=failures):
                    self.scan()
                row = self.db.rows("SELECT * FROM events ORDER BY id DESC LIMIT 1")[0]
                self.assertIn("3 lookup errors", row["message"])
                entry = self.browser.get(f"/activity/{row['id']}").get_json()
                self.assertIn("Filma 101 (ID 101): Movie metadata could not be verified.", entry["log"])
                self.assertIn("Filma 102 (ID 102): Request timed out", entry["log"])
                self.assertIn("Filma 103 (ID 103): HTTP 503", entry["log"])
                self.assertNotIn("private", entry["log"])
                self.assertNotIn(API_KEY, entry["log"])

    def test_event_schema_upgrade_keeps_saved_logs_and_request_history(self):
        self.connect()
        self.scan()
        self.service.request(1)
        self.db.event("Scan", "REplay.lv: 65 listed, 0 new. 1 requests sent.")
        before = [tuple(row) for row in self.db.rows("SELECT id,kind,at,message,success FROM events")]
        with self.db.connect() as db:
            for column in ("source", "listed_count", "new_count", "requested_count", "details"):
                db.execute(f"ALTER TABLE events DROP COLUMN {column}")
        migrated = Storage(self.db.path)
        self.assertEqual([tuple(row) for row in migrated.rows("SELECT id,kind,at,message,success FROM events")], before)
        self.assertEqual(len(migrated.rows("SELECT * FROM history")), 1)
        self.assertTrue(all(row["listed_count"] is None for row in migrated.rows("SELECT * FROM events")))
        self.assertIn("REplay.lv", self.browser.get("/").get_data(as_text=True))
        migrated.event("Scan", "", source="tv3", listed_count=1, new_count=0, requested_count=0, details="New log")
        latest = migrated.rows("SELECT * FROM events ORDER BY id DESC LIMIT 1")[0]
        self.assertEqual((latest["requested_count"], latest["details"]), (0, "New log"))

    def ignore(self, listing_id=1, ignored=True):
        return self.browser.post(f"/movies/{listing_id}/ignore", data={
            "csrf": self.csrf(f"/movies/{listing_id}"), "ignored": "1" if ignored else "0",
        })

    def test_ignored_movies_are_hidden_from_other_filters_and_live_views(self):
        self.source_ids = [101, 102]
        self.connect()
        self.scan()
        before = dict(self.db.movie(1))
        self.assertEqual(self.ignore().status_code, 303)
        self.assertEqual(self.ignore().status_code, 303)  # Repeated submissions are not toggles.
        self.assertEqual(dict(self.db.movie(1)), before | {"ignored": 1})
        for state in ("ready", "review", "missing", "excluded"):
            self.db.write("UPDATE listings SET match_state=? WHERE id=1", (state,))
            for headers in ({}, {"X-TV2ARR-Refresh": "1"}):
                for view in ("all", "ready", "review", "missing", "excluded", "ignored"):
                    with self.subTest(state=state, view=view, headers=headers):
                        page = BeautifulSoup(self.browser.get(f"/movies?view={view}", headers=headers).data, "html.parser")
                        titles = [h.get_text() for h in page.select(".movie-copy h2")]
                        self.assertEqual("Original 101" in titles, view == "ignored")
                        if view == "ignored":
                            self.assertEqual(titles, ["Original 101"])
                            self.assertEqual(page.select_one(".tag").get_text(), "Ignored")
        overview = BeautifulSoup(self.browser.get("/").data, "html.parser")
        self.assertEqual(overview.select_one('a.metric[href="/movies"] strong').get_text(), "1")
        self.assertEqual(overview.select_one('a.metric[href$="view=ready"] strong').get_text(), "1")
        self.assertEqual(overview.select_one('a.metric[href$="view=review"] strong').get_text(), "0")

    def test_ignore_and_restore_preserve_matches_and_profile_actions(self):
        self.connect()
        self.scan()
        before = dict(self.db.movie(1))
        self.ignore()
        for headers in ({}, {"X-TV2ARR-Refresh": "1"}):
            page = BeautifulSoup(self.browser.get("/movies/1", headers=headers).data, "html.parser")
            self.assertEqual(page.select_one('form[action$="/ignore"] button').get_text(), "Restore movie")
            self.assertEqual(page.select_one('form[action$="/ignore"] button')["value"], "0")
            self.assertIsNone(page.select_one('form[action$="/request"]'))
            self.assertEqual(page.find("a", string="View on TMDb")["href"], "https://www.themoviedb.org/movie/101")
            if not headers:
                self.assertEqual(page.select_one("a.back")["href"], "/movies?view=ignored")
        self.assertEqual(self.ignore(ignored=False).status_code, 303)
        self.assertEqual(dict(self.db.movie(1)), before)
        self.assertEqual(self.posts, [])
        page = BeautifulSoup(self.browser.get("/movies").data, "html.parser")
        self.assertEqual(page.select_one(".movie-copy h2").get_text(), "Original 101")

    def test_ignored_movies_skip_requests_and_restore_resumes_automatic_mode(self):
        self.source_ids = [101, 102]
        self.connect()
        self.scan()
        self.ignore()
        self.db.set_config("settings", self.db.settings() | {"mode": "auto"})
        self.scan()
        self.assertEqual([post["mediaId"] for post in self.posts], [102])
        lookups = len(self.movie_lookups)
        for automatic in (False, True):
            with self.assertRaisesRegex(SeerrError, "Restore this movie"):
                self.service.request(1, automatic=automatic)
        response = self.browser.post("/movies/1/request", data={"csrf": self.csrf("/movies/1")}, follow_redirects=True)
        self.assertIn("Restore this movie", response.get_data(as_text=True))
        self.assertEqual(len(self.movie_lookups), lookups)
        self.assertEqual(self.ignore(ignored=False).status_code, 303)
        with self.service.scan_lock:
            self.assertEqual([post["mediaId"] for post in self.posts], [102, 101])
            self.assertFalse(self.db.movie(1)["ignored"])

    def test_ignore_survives_rescans_absence_and_restart_and_skips_missing_retries(self):
        self.source_ids = [101, 102]
        self.connect()
        self.search_available = False
        self.scan()
        self.ignore()
        self.db.write("UPDATE listings SET match_checked_at=? WHERE id=1", (now_stamp() - MISSING_RETRY_SECONDS,))
        self.db.set_config("scan_matching_revision", 0)
        self.search_queries.clear()
        self.scan_all()
        self.assertTrue(self.db.movie(1)["ignored"])
        self.assertEqual(self.db.movie(1)["match_state"], "missing")
        self.assertNotIn("Original 101", self.search_queries)
        self.assertNotIn("Filma 101", self.search_queries)
        self.source_ids.remove(101)
        self.scan()
        self.assertFalse(self.db.movie(1)["present"])
        page = BeautifulSoup(self.browser.get("/movies?view=ignored").data, "html.parser")
        self.assertEqual(page.select_one(".movie-copy h2").get_text(), "Original 101")
        self.source_ids.append(101)
        self.scan()
        restarted = Storage(self.db.path)
        self.assertTrue(restarted.movie(1)["ignored"])
        self.assertTrue(restarted.movie(1)["present"])

    def test_manual_rematch_cannot_clear_ignore_or_start_automatic_requests(self):
        self.connect()
        self.search_available = False
        self.scan()
        self.ignore()
        self.db.set_config("settings", self.db.settings() | {"mode": "auto"})
        with patch.object(self.service, "scan_async") as start:
            response = self.browser.post("/movies/1/match", data={
                "csrf": self.csrf("/movies/1"), "tmdb_id": 101,
            })
        self.assertEqual(response.status_code, 303)
        self.assertTrue(self.db.movie(1)["ignored"])
        self.assertEqual(self.db.movie(1)["tmdb_id"], 101)
        self.assertEqual(self.db.movie(1)["match_state"], "ready")
        start.assert_not_called()
        self.assertEqual(self.posts, [])

    def test_ignored_preferences_migrate_without_losing_request_history(self):
        self.connect()
        self.scan()
        self.service.request(1)
        history = [dict(row) for row in self.db.rows("SELECT * FROM history")]
        with self.db.connect() as db:
            db.execute("ALTER TABLE listings DROP COLUMN ignored")
        migrated = Storage(self.db.path)
        self.assertFalse(migrated.movie(1)["ignored"])
        self.assertEqual(migrated.movie(1)["tmdb_id"], 101)
        self.ignore()
        self.assertTrue(Storage(self.db.path).movie(1)["ignored"])
        self.assertEqual([dict(row) for row in self.db.rows("SELECT * FROM history")], history)
        self.assertEqual(self.ignore(ignored=False).status_code, 303)
        self.assertEqual(self.service.request(1), "Already in movie history")
        self.assertEqual(len(self.posts), 1)

    def test_ignore_requires_csrf_and_an_explicit_valid_action(self):
        self.connect()
        self.scan()
        self.assertEqual(self.browser.get("/movies/1/ignore").status_code, 405)
        self.assertEqual(self.browser.post("/movies/1/ignore", data={"ignored": "1"}).status_code, 403)
        csrf = self.csrf("/movies/1")
        for value in (None, "true", "2"):
            data = {"csrf": csrf}
            if value is not None:
                data["ignored"] = value
            self.assertEqual(self.browser.post("/movies/1/ignore", data=data).status_code, 400)
        self.assertFalse(self.db.movie(1)["ignored"])
        self.assertEqual(self.browser.post("/movies/999/ignore", data={"csrf": csrf, "ignored": "1"}).status_code, 404)

    def test_ignored_filter_applies_before_pagination_and_keeps_absent_entries(self):
        self.source_ids = list(range(101, 127))
        self.connect()
        self.scan()
        self.db.write("UPDATE listings SET ignored=1 WHERE id<=25")
        self.db.write("UPDATE listings SET present=0 WHERE id=25")
        first = BeautifulSoup(self.browser.get("/movies?view=ignored").data, "html.parser")
        self.assertEqual(len(first.select(".movie-card")), 24)
        next_url = first.select_one("nav.pagination a")["href"]
        self.assertEqual(next_url, "/movies?view=ignored&page=2")
        second = BeautifulSoup(self.browser.get(next_url).data, "html.parser")
        self.assertEqual(second.select_one(".movie-copy h2").get_text(), "Original 125")
        active = BeautifulSoup(self.browser.get("/movies").data, "html.parser")
        self.assertEqual([h.get_text() for h in active.select(".movie-copy h2")], ["Original 126"])

    def enable_apollo(self, ids=(102,)):
        self.service.sources[apollo.SLUG] = apollo
        self.apollo_feed = [
            {
                "ID": sid, "Title": f"Apollo filma {sid}", "OriginalTitle": f"Original {sid}",
                "ProductionYear": 2024, "dtLocalRelease": "2099-01-01T00:00:00",
                "EventType": "Movie", "Genres": "Drāma",
                "EventURL": f"https://www.apollokino.lv/event/{sid}/filma-{sid}",
                "Images": {"EventLargeImagePortrait": f"{apollo.POSTER_ORIGIN}/1048/{sid}.jpg"},
            }
            for sid in ids
        ]

    def scan_all(self):
        self.service.scan_lock.acquire()
        self.service._scan()

    def test_default_sources(self):
        self.assertEqual(set(Service(self.db).sources), {
            "tv3", "apollo", "replay", "kinobize", "forumcinemas", "kinogalerija",
        })

    def test_kinogalerija_matches_once_and_preserves_films_on_schedule_error(self):
        self.service.sources = {kinogalerija.SLUG: kinogalerija}
        self.connect()
        self.search_queries.clear()
        url = kinogalerija.URL + "/event/123"
        schedule = f"""
            <div id="content"><div class="m_week"><div class="week_d">
              <a href="{url}"><div><div>18.00</div><div>Filma 105<br>Original 105</div></div></a>
            </div></div></div><div id="footer"></div>
        """
        detail = f"""
            <base href="{url}">
            <div id="content">
              <div class="custom_mid"><h2>Filma 105<div class="cm_coment">Original 105</div></h2></div>
              <div class="evnt"><img src="/images/poster.jpg"></div>
              <p>Valsts: Latvija, 2024.</p>
            </div>
        """
        calls = []

        def respond(request):
            calls.append(str(request.url))
            return httpx.Response(200, text=schedule if str(request.url) == kinogalerija.URL else detail)

        self.service.source_transport = httpx.MockTransport(respond)
        self.scan_all()
        self.scan_all()
        movie = self.db.movie(1)
        self.assertEqual((movie["source_id"], movie["year"], movie["tmdb_id"]), ("123", 2024, 105))
        self.assertEqual(calls, [kinogalerija.URL, url, kinogalerija.URL])
        self.assertEqual(self.search_queries, ["Original 105", "Filma 105"])
        response = self.browser.get("/movies/1")
        self.assertIn("View on Kino Galerija", response.get_data(as_text=True))
        self.assertIn(kinogalerija.ORIGIN, response.headers["Content-Security-Policy"])
        schedule = "<html>Maintenance</html>"
        self.scan_all()
        self.assertEqual(dict(self.db.movie(1)), dict(movie))
        event = self.db.rows("SELECT * FROM events ORDER BY id DESC LIMIT 1")[0]
        self.assertEqual((event["source"], event["success"]), ("kinogalerija", 0))

    def test_forumcinemas_single_feed_matches_and_deduplicates_across_sources(self):
        self.service.sources[forumcinemas.SLUG] = forumcinemas
        self.connect("auto")
        self.scan()
        feed = """
            <Events><Event>
              <ID>304696</ID><EventType>Movie</EventType><Genres>Drāma</Genres>
              <Title>Filma 101 (2024)</Title><OriginalTitle>Original 101 (2024)</OriginalTitle>
              <ProductionYear>2024</ProductionYear>
              <EventURL>http://www.forumcinemas.lv/event/304696/title/filma/</EventURL>
            </Event></Events>
        """
        calls = []

        def respond(request):
            calls.append(str(request.url))
            return httpx.Response(200, text=feed)

        self.service.source_transport = httpx.MockTransport(respond)
        self.service.scan_source(forumcinemas)
        self.assertEqual(calls, [forumcinemas.FEED_URL])
        movie = self.db.rows("SELECT * FROM listings WHERE source='forumcinemas'")[0]
        self.assertEqual((movie["source_id"], movie["tmdb_id"], movie["match_state"]), ("304696", 101, "ready"))
        self.assertEqual([p["mediaId"] for p in self.posts], [101])
        response = self.browser.get(f'/movies/{movie["id"]}')
        self.assertIn("View on Forum Cinemas", response.get_data(as_text=True))
        self.assertIn(forumcinemas.POSTER_ORIGIN, response.headers["Content-Security-Policy"])

        self.service.sources = {forumcinemas.SLUG: forumcinemas}
        feed = feed.split("</Events>")[0]
        self.scan_all()
        self.assertEqual(dict(self.db.movie(movie["id"])), dict(movie))
        event = self.db.rows("SELECT * FROM events ORDER BY id DESC LIMIT 1")[0]
        self.assertEqual((event["source"], event["success"]), ("forumcinemas", 0))

    def test_kinobize_retries_failed_details_then_matches_once_and_preserves_catalogue(self):
        self.service.sources = {kinobize.SLUG: kinobize}
        self.connect()
        self.search_queries.clear()  # Exclude Seerr's connection check.
        url = kinobize.ORIGIN + "/lv/repertuars/filmas/filma/78"
        schedule = f"""
            <div class="schedule grid repertoire"><ul><li>
              <a href="{url}"><p class="title">Filma 104</p></a>
            </li></ul></div>
        """
        detail = f"""
            <meta property="og:url" content="{url}">
            <div class="article movie">
              <div class="head"><h1>Filma 104</h1><div class="slogan">Original 104</div></div>
              <p class="key">Gads:</p><p class="value">2024</p>
            </div>
        """
        calls = []

        def respond(request):
            calls.append(str(request.url))
            if str(request.url) == kinobize.URL:
                return httpx.Response(200, text=schedule)
            self.assertEqual(str(request.url), url)
            return httpx.Response(503) if calls.count(url) == 1 else httpx.Response(200, text=detail)

        self.service.source_transport = httpx.MockTransport(respond)
        self.scan_all()
        self.assertFalse(self.db.movie(1)["enriched"])
        self.assertFalse(self.search_queries)
        self.scan_all()
        self.scan_all()
        movie = self.db.movie(1)
        self.assertEqual((movie["source_id"], movie["year"], movie["tmdb_id"]), ("78", 2024, 104))
        self.assertEqual(self.search_queries, ["Original 104", "Filma 104"])
        self.assertEqual(calls.count(url), 2)
        response = self.browser.get("/movies/1")
        self.assertIn("View on Kino Bize", response.get_data(as_text=True))
        self.assertIn(kinobize.ORIGIN, response.headers["Content-Security-Policy"])
        schedule = "<html>Maintenance</html>"
        self.scan_all()
        self.assertTrue(self.db.movie(1)["present"])
        event = self.db.rows("SELECT * FROM events ORDER BY id DESC LIMIT 1")[0]
        self.assertEqual((event["source"], event["success"]), ("kinobize", 0))

    def save_source_choices(self, **choices):
        return self.browser.post("/settings?tab=sources", data={
            "csrf": self.csrf("/settings?tab=sources"), **choices,
        }, follow_redirects=True)

    def test_source_settings_list_every_source_and_save_without_seerr(self):
        self.service.sources = Service(self.db).sources
        self.browser.post("/login", data={"csrf": self.csrf("/login"), "password": PASSWORD})
        page = BeautifulSoup(self.browser.get("/settings?tab=sources").data, "html.parser")
        self.assertEqual(page.select_one('.section-tabs [aria-current="page"]').get_text(), "Sources")
        self.assertEqual([legend.get_text() for legend in page.select("legend")],
                         [source.NAME for source in self.service.sources.values()])
        for slug in self.service.sources:
            self.assertTrue(page.select_one(f'input[name="{slug}_hd"]').has_attr("checked"))
            self.assertFalse(page.select_one(f'input[name="{slug}_4k"]').has_attr("checked"))
        self.assertEqual(self.browser.post("/settings?tab=sources").status_code, 403)
        response = self.save_source_choices(
            tv3_hd="on", apollo_4k="on", kinobize_hd="on", kinobize_4k="on", forumcinemas_4k="on",
            kinogalerija_4k="on",
        )
        self.assertIn("Source settings saved", response.get_data(as_text=True))
        self.assertFalse(self.db.settings()["url"])
        restarted = Service(Storage(self.db.path))
        self.assertEqual(restarted.request_qualities("tv3"), (False,))
        self.assertEqual(restarted.request_qualities("apollo"), (True,))
        self.assertEqual(restarted.request_qualities("replay"), ())
        self.assertEqual(restarted.request_qualities("kinobize"), (False, True))
        self.assertEqual(restarted.request_qualities("forumcinemas"), (True,))
        self.assertEqual(restarted.request_qualities("kinogalerija"), (True,))
        self.assertEqual(self.browser.get("/settings?tab=unknown").status_code, 404)

    def test_request_settings_keep_source_choices_and_secret(self):
        self.connect()
        self.save_source_choices(tv3_4k="on")
        response = self.browser.post("/settings?tab=requests", data={
            "csrf": self.csrf("/settings?tab=requests"), "mode": "manual", "interval": 12, "limit": 3,
        }, follow_redirects=True)
        self.assertIn("Settings saved", response.get_data(as_text=True))
        self.assertEqual(self.db.settings()["interval"], 12)
        self.assertEqual(self.db.settings()["api_key"], API_KEY)
        self.assertNotIn(API_KEY, response.get_data(as_text=True))
        self.assertEqual(self.service.request_qualities("tv3"), (True,))

    def test_settings_tabs_show_only_their_own_fields(self):
        self.connect()
        for tab, label, fields in (
            ("connections", "Connections", {"url", "api_key", "user_id"}),
            ("requests", "Scans & Requests", {"interval", "mode", "limit"}),
            ("sources", "Sources", {"tv3_hd", "tv3_4k"}),
            ("gotify", "Gotify", {"gotify_url", "gotify_token"}),
        ):
            with self.subTest(tab=tab):
                page = BeautifulSoup(self.browser.get(f"/settings?tab={tab}").data, "html.parser")
                navigation = page.select_one('.section-tabs')
                self.assertEqual([link.get_text() for link in navigation.select("a")],
                                 ["Connections", "Scans & Requests", "Sources", "Gotify"])
                self.assertEqual(navigation.select_one('[aria-current="page"]').get_text(), label)
                form = page.select_one("form.settings")
                self.assertEqual(form["action"], f"/settings?tab={tab}")
                self.assertEqual({field["name"] for field in form.select('input:not([type="hidden"])')}, fields)
                self.assertNotIn(API_KEY, str(page))
        for url in ("/settings", "/settings?tab=general"):
            page = BeautifulSoup(self.browser.get(url).data, "html.parser")
            self.assertEqual(page.select_one('.section-tabs [aria-current="page"]').get_text(), "Connections")

    def test_scans_can_be_saved_before_connecting_seerr(self):
        self.browser.post("/login", data={"csrf": self.csrf("/login"), "password": PASSWORD})
        response = self.browser.post("/settings?tab=requests", data={
            "csrf": self.csrf("/settings?tab=requests"), "mode": "preview", "interval": 12, "limit": 7,
        })
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.location, "/settings?tab=requests")
        current = self.db.settings()
        self.assertEqual((current["mode"], current["interval"], current["limit"]), ("preview", 12, 7))
        self.assertEqual((current["url"], current["api_key"]), ("", ""))

    def test_connection_saves_keep_scan_settings_and_saved_key(self):
        self.connect("auto")
        self.save_source_choices(tv3_4k="on")
        current = self.db.settings()
        response = self.browser.post("/settings?tab=connections", data={
            "csrf": self.csrf("/settings"), "url": current["url"], "api_key": "", "user_id": "12",
            "mode": "preview", "interval": "168", "limit": "50",
        })
        self.assertEqual(response.location, "/settings?tab=connections")
        saved = self.db.settings()
        self.assertEqual(saved, current | {"user_id": 12})
        response = self.browser.post("/settings?tab=connections", data={
            "csrf": self.csrf("/settings"), "url": "http://different-seerr:5055", "api_key": "",
        }, follow_redirects=True)
        self.assertIn("Enter the API key when changing", response.get_data(as_text=True))
        self.assertEqual(self.db.settings(), saved)

    def test_invalid_scan_options_stay_on_scan_tab_and_preserve_all_settings(self):
        self.connect()
        current = self.db.settings()
        for overrides in ({"interval": 0}, {"limit": 51}, {"mode": "unknown"}):
            with self.subTest(overrides=overrides):
                response = self.browser.post("/settings?tab=requests", data={
                    "csrf": self.csrf("/settings?tab=requests"), "mode": "manual", "interval": 6, "limit": 2,
                    "url": "http://different-seerr:5055", "api_key": "should-not-be-saved", **overrides,
                })
                self.assertEqual(response.location, "/settings?tab=requests")
                self.assertEqual(self.db.settings(), current)

    def test_both_qualities_are_independent_and_survive_restart(self):
        self.connect()
        self.scan()
        self.save_source_choices(tv3_hd="on", tv3_4k="on")
        self.assertEqual(self.service.request(1), "Request sent to Seerr")
        self.assertEqual([post["is4k"] for post in self.posts], [False, True])
        restarted = self.service_factory(Storage(self.db.path))
        self.assertEqual(restarted.request(1), "Already in movie history")
        self.assertEqual(len(self.posts), 2)
        for headers in ({}, {"X-TV2ARR-Refresh": "1"}):
            page = BeautifulSoup(self.browser.get("/movies", headers=headers).data, "html.parser")
            self.assertEqual(len(page.select(".movie-card")), 1)
            detail = BeautifulSoup(self.browser.get("/movies/1", headers=headers).data, "html.parser")
            self.assertIn("HD request", detail.get_text())
            self.assertIn("4K request", detail.get_text())
            self.assertIsNone(detail.select_one('form[action$="/request"]'))
        history = BeautifulSoup(self.browser.get("/history").data, "html.parser")
        self.assertEqual([row.select("td")[3].get_text() for row in history.select("tbody tr")], ["HD", "4K"])

    def test_enabling_second_quality_allows_manual_request_after_first(self):
        self.connect()
        self.scan()
        self.service.request(1)
        self.save_source_choices(tv3_hd="on", tv3_4k="on")
        detail = BeautifulSoup(self.browser.get("/movies/1").data, "html.parser")
        self.assertIsNotNone(detail.select_one('form[action$="/request"]'))
        self.browser.post("/movies/1/request", data={"csrf": self.csrf("/movies/1")})
        self.assertEqual([post["is4k"] for post in self.posts], [False, True])

    def test_per_source_requests_and_disabled_sources_still_scan(self):
        self.enable_apollo()
        self.enable_replay()
        self.connect("auto")
        self.save_source_choices(tv3_4k="on", apollo_hd="on")
        self.scan_all()
        self.assertEqual([(p["mediaId"], p["is4k"]) for p in self.posts], [(101, True), (102, False)])
        listing = self.db.rows("SELECT * FROM listings WHERE source='replay'")[0]
        self.assertEqual(listing["match_state"], "ready")
        with self.assertRaisesRegex(SeerrError, "Requests are disabled for this source"):
            self.service.request(listing["id"])
        detail = BeautifulSoup(self.browser.get(f'/movies/{listing["id"]}').data, "html.parser")
        self.assertIn("Requests are disabled for this source", detail.get_text())
        self.assertIsNone(detail.select_one('form[action$="/request"]'))

    def test_both_qualities_share_scan_cap_and_deduplicate_across_sources(self):
        self.enable_apollo((101, 102))
        self.enable_replay((101,))
        self.connect("auto")
        self.save_source_choices(tv3_hd="on", tv3_4k="on", apollo_hd="on", apollo_4k="on", replay_4k="on")
        self.db.set_config("settings", self.db.settings() | {"limit": 1})
        for expected in (((101, False),), ((101, False), (101, True)),
                         ((101, False), (101, True), (102, False)),
                         ((101, False), (101, True), (102, False), (102, True))):
            self.scan_all()
            self.assertEqual([(p["mediaId"], p["is4k"]) for p in self.posts], list(expected))
        self.scan_all()
        self.assertEqual(len(self.posts), 4)
        self.assertEqual(sum(row["requested_count"] for row in self.db.rows(
            "SELECT requested_count FROM events WHERE kind='Scan'")), 4)

    def test_saving_source_choices_in_auto_mode_schedules_existing_matches(self):
        self.connect("auto")
        self.scan_all()
        self.assertEqual([p["is4k"] for p in self.posts], [False])
        self.assertFalse(self.service.seerr_lookup_due(self.db.settings()))
        self.save_source_choices(tv3_hd="on", tv3_4k="on")
        self.assertTrue(self.service.seerr_lookup_due(self.db.settings()))
        self.service.schedule_tick(now_stamp())
        with self.service.scan_lock:
            self.assertEqual([p["is4k"] for p in self.posts], [False, True])

    def test_remote_request_in_one_quality_does_not_block_the_other(self):
        self.connect()
        self.scan()
        original_api = self.fake_seerr
        for remote_4k in (False, True):
            with self.subTest(remote_4k=remote_4k):
                self.db.write("DELETE FROM history")
                self.posts.clear()
                self.save_source_choices(tv3_hd="on", tv3_4k="on")

                def remote_request(request):
                    response = original_api(request)
                    if request.url.path.endswith("/movie/101"):
                        movie = response.json()
                        movie["mediaInfo"] = {
                            "status": 1 if remote_4k else 2, "status4k": 2 if remote_4k else 1,
                            "requests": [{"id": 51, "status": 1, "is4k": remote_4k}],
                        }
                        return httpx.Response(200, json=movie)
                    return response

                self.fake_seerr = remote_request
                self.service.request(1)
                self.assertEqual([p["is4k"] for p in self.posts], [not remote_4k])
                self.assertEqual(len(self.db.rows("SELECT * FROM history")), 2)

    def test_legacy_history_migration_preserves_configured_quality(self):
        self.connect()
        self.scan()
        for is4k in (False, True):
            with self.subTest(is4k=is4k):
                self.posts.clear()
                self.db.set_config("settings", self.db.settings() | {"is4k": is4k})
                with self.db.connect() as db:
                    db.execute("DROP TABLE history")
                    db.execute("""CREATE TABLE history (tmdb_id INTEGER PRIMARY KEY, title TEXT NOT NULL,
                        source TEXT NOT NULL, recorded_at INTEGER NOT NULL, outcome TEXT NOT NULL, seerr_id INTEGER)""")
                    db.execute("INSERT INTO history VALUES (101, 'Legacy movie', 'tv3', ?, 'Request sent to Seerr', 51)",
                               (now_stamp(),))
                migrated = Storage(self.db.path)
                record = dict(migrated.rows("SELECT * FROM history")[0])
                self.assertEqual(record["is4k"], is4k)
                self.assertEqual(record["title"], "Legacy movie")
                self.assertEqual(record["seerr_id"], 51)
                restarted = self.service_factory(migrated)
                self.assertEqual(restarted.request_qualities("tv3"), (is4k,))
                self.assertEqual(restarted.request(1), "Already in movie history")
                self.assertEqual(self.posts, [])
                self.assertEqual(len(Storage(self.db.path).rows("SELECT * FROM history")), 1)

    def test_uncertain_second_quality_keeps_first_and_reconciles_independently(self):
        self.connect()
        self.scan()
        self.save_source_choices(tv3_hd="on", tv3_4k="on")
        original_api = self.fake_seerr

        def lost_4k_response(request):
            response = original_api(request)
            if request.method == "POST" and json.loads(request.content)["is4k"]:
                raise httpx.ReadTimeout("simulated lost 4K response")
            return response

        self.fake_seerr = lost_4k_response
        with self.assertRaises(SeerrError):
            self.service.request(1)
        self.assertEqual([r["outcome"] for r in self.db.rows("SELECT * FROM history ORDER BY is4k")],
                         ["Request sent to Seerr", "Confirmation needed"])
        detail = BeautifulSoup(self.browser.get("/movies/1").data, "html.parser")
        self.assertEqual(detail.select_one('form[action$="/request"] button').get_text(), "Check Seerr again")
        with self.assertRaisesRegex(SeerrError, "unconfirmed"):
            self.service.request(1)
        self.assertEqual(len(self.posts), 2)

        def confirmed_4k(request):
            response = original_api(request)
            if request.url.path.endswith("/movie/101"):
                movie = response.json()
                movie["mediaInfo"] = {"status4k": 2, "requests": [{"id": 53, "status": 1, "is4k": True}]}
                return httpx.Response(200, json=movie)
            return response

        self.fake_seerr = confirmed_4k
        self.assertEqual(self.service.request(1), "Already requested in Seerr")
        self.assertEqual(len(self.posts), 2)
        self.assertEqual([r["outcome"] for r in self.db.rows("SELECT * FROM history ORDER BY is4k")],
                         ["Request sent to Seerr", "Already requested in Seerr"])

    def enable_replay(self, ids=(103,)):
        self.service.sources[replay.SLUG] = replay
        self.replay_items = [
            {
                "id": sid, "mainCategory": {"id": 8279}, "type": "VOD", "contentKind": "VIDEO", "clip": False,
                "title": f"Telpa filma {sid}. Drāma", "slug": f"filma-{sid}-drama",
                "webUrl": f"https://telpa.lsm.lv/filmas,8279/filma-{sid}-drama,{sid}",
                "originalTitle": f"Original {sid}", "year": 2024,
                "images": {"3x4": [{"url": f"//r.dcs.redcdn.pl/storage/{sid}.jpg"}]},
            }
            for sid in ids
        ]

    def test_replay_paginates_and_enriches_without_seerr(self):
        self.enable_replay(range(101, 152))
        self.service.scan_source(replay)
        movies = self.db.rows("SELECT * FROM listings ORDER BY id")
        self.assertEqual(len(movies), 51)
        self.assertTrue(all(m["source"] == "replay" and m["enriched"] for m in movies))
        self.assertEqual(movies[0]["title"], "Telpa filma 101")
        self.assertEqual(movies[0]["original_title"], "Original 101")
        self.assertEqual(movies[0]["year"], 2024)
        self.assertEqual(movies[0]["poster"], f"{replay.POSTER_ORIGIN}/storage/101.jpg")
        self.assertEqual(len(self.source_calls), 2)
        self.assertEqual(self.search_queries, [])
        self.assertEqual(self.posts, [])
        self.service.scan_source(replay)
        self.assertEqual(len(self.source_calls), 4)  # Only catalogue pages are fetched again.
        self.replay_items.pop()
        self.service.scan_source(replay)
        self.assertEqual(self.db.movie(51)["present"], 0)

    def test_all_three_sources_share_request_history_and_scan_cap(self):
        self.enable_apollo((101, 102))
        self.enable_replay((101, 102, 103))
        self.connect("auto")
        self.scan_all()
        self.assertEqual([p["mediaId"] for p in self.posts], [101, 102])
        self.assertEqual(self.db.rows("SELECT count(*) FROM listings WHERE match_state='ready'")[0][0], 6)
        self.scan_all()
        self.assertEqual([p["mediaId"] for p in self.posts], [101, 102, 103])
        self.assertEqual(self.db.rows("SELECT count(*) FROM history")[0][0], 3)

    def test_telpa_unaccented_title_matches_czech_movie_without_requesting_it(self):
        self.enable_replay()
        self.replay_items[0].update(title="Ziemassvētku zvaigzne", originalTitle="O vanocni hvezde", year=2020)
        self.connect("auto")
        self.movie_language = "cs"
        self.movie_original_title = "O vánoční hvězdě"
        movie = {
            "id": 103, "title": "The Christmas Star", "originalTitle": self.movie_original_title,
            "year": "2020", "language": "cs",
        }
        with patch.object(Seerr, "search", return_value=[movie]):
            self.service.scan_source(replay)
        listing = self.db.movie(1)
        self.assertEqual(listing["tmdb_id"], 103)
        self.assertEqual(listing["auto_match"], 1)
        self.assertEqual(listing["matched_original_title"], "O vánoční hvězdě")
        self.assertEqual(listing["match_state"], "excluded")
        self.assertEqual(self.posts, [])

    def test_replay_language_gate_and_preview_mode(self):
        self.enable_replay()
        self.replay_items[0]["year"] = 2023  # Seerr reports 2024.
        self.connect("auto")
        for language, state in (("en", "ready"), ("lv", "ready"), ("fr", "excluded"), ("", "review")):
            with self.subTest(language=language):
                self.db.write("DELETE FROM listings")
                self.db.write("DELETE FROM history")
                self.posts.clear()
                self.movie_language = language
                self.service.scan_source(replay)
                self.assertEqual(self.db.movie(1)["auto_match"], 1)
                self.assertEqual(self.db.movie(1)["match_state"], state)
                self.assertEqual(bool(self.posts), state == "ready")
        self.db.write("DELETE FROM listings")
        self.db.write("DELETE FROM history")
        self.posts.clear()
        self.movie_language = "en"
        self.db.set_config("settings", self.db.settings() | {"mode": "preview"})
        self.service.scan_source(replay)
        self.assertEqual(self.db.movie(1)["match_state"], "ready")
        self.assertEqual(self.posts, [])

    def test_replay_later_page_failure_preserves_catalogue_and_other_sources_continue(self):
        self.enable_replay(range(101, 152))
        self.service.scan_source(replay)
        before = [dict(m) for m in self.db.rows("SELECT * FROM listings WHERE source='replay'")]
        self.replay_items[0]["title"] = "Updated title 101. Drāma"
        self.replay_failed_page = 2
        self.source_ids.append(126)
        self.service.sources = {"replay": replay, "tv3": tv3}
        self.scan_all()
        self.assertEqual([dict(m) for m in self.db.rows("SELECT * FROM listings WHERE source='replay'")], before)
        self.assertTrue(self.db.rows("SELECT * FROM listings WHERE source='tv3' AND source_id='126'"))
        self.assertIn("LSM Telpa:", self.db.rows("SELECT * FROM events WHERE success=0")[-1]["message"])
        self.replay_failed_page = None
        self.scan_all()
        self.assertEqual(self.db.movie(1)["title"], "Updated title 101")

    def test_telpa_reuses_source_settings_without_reusing_legacy_movie_ids(self):
        self.enable_replay()
        self.db.observe("replay", [("103", "Legacy", "https://replay.lsm.lv/legacy")], 1)
        self.db.write("UPDATE listings SET ignored=1, tmdb_id=999, enriched=1 WHERE id=1")
        self.connect("auto")
        self.save_source_choices(replay_4k="on")
        self.service.scan_source(replay)
        self.assertEqual(self.db.movie(1)["present"], 0)
        self.assertTrue(self.db.movie(1)["ignored"])
        film = self.db.movie(2)
        self.assertEqual((film["source_id"], film["tmdb_id"]), ("telpa:103", 103))
        self.assertEqual([(post["mediaId"], post["is4k"]) for post in self.posts], [(103, True)])

    def test_replay_labels_links_posters_and_source_names(self):
        self.enable_apollo()
        self.enable_replay()
        self.connect()
        self.scan_all()
        listing = self.db.rows("SELECT * FROM listings WHERE source='replay'")[0]
        for headers in ({}, {"X-TV2ARR-Refresh": "1"}):
            with self.subTest(headers=headers):
                response = self.browser.get("/movies", headers=headers)
                page = BeautifulSoup(response.data, "html.parser")
                self.assertTrue(any("LSM Telpa" in c.get_text() for c in page.select(".movie-card")))
                response = self.browser.get(f'/movies/{listing["id"]}', headers=headers)
                detail = BeautifulSoup(response.data, "html.parser")
                self.assertEqual(detail.find("a", string="View on LSM Telpa")["href"], listing["url"])
                self.assertEqual(detail.select_one(".poster img")["src"], listing["poster"])
                self.assertIn("https://*.dcs.redcdn.pl", response.headers["Content-Security-Policy"])
                overview = self.browser.get("/", headers=headers).get_data(as_text=True)
                self.assertIn(replay.NAME, BeautifulSoup(overview, "html.parser").select_one(".hero p").get_text())
        for url in ("/", "/movies", "/settings?tab=requests"):
            self.assertIn("TV3 Play, Apollo Kino, LSM Telpa", self.browser.get(url).get_data(as_text=True))

    def test_apollo_catalogue_enriches_without_seerr_or_detail_requests(self):
        self.enable_apollo((102, 103))
        self.service.scan_source(apollo)
        movies = self.db.rows("SELECT * FROM listings ORDER BY id")
        self.assertEqual([m["source_id"] for m in movies], ["102", "103"])
        self.assertTrue(all(m["source"] == "apollo" and m["enriched"] for m in movies))
        self.assertEqual(movies[0]["original_title"], "Original 102")
        self.assertEqual(movies[0]["year"], 2024)
        self.assertEqual(movies[0]["poster"], f"{apollo.POSTER_ORIGIN}/1048/102.jpg")
        self.assertEqual(self.source_calls, [apollo.FEED_URL])
        self.assertEqual(self.search_queries, [])
        self.assertEqual(self.posts, [])
        self.apollo_feed.pop()
        self.service.scan_source(apollo)
        self.assertEqual(self.db.movie(2)["present"], 0)
        self.assertEqual(self.source_calls, [apollo.FEED_URL] * 2)

    def test_apollo_uses_shared_matching_language_gate_and_preview_mode(self):
        self.enable_apollo()
        self.connect("auto")
        for language, state in (("en", "ready"), ("fr", "excluded"), ("", "review")):
            with self.subTest(language=language):
                self.db.write("DELETE FROM listings")
                self.db.write("DELETE FROM history")
                self.posts.clear()
                self.movie_language = language
                self.service.scan_source(apollo)
                self.assertEqual(self.db.movie(1)["match_state"], state)
                self.assertEqual(bool(self.posts), state == "ready")
        self.db.write("DELETE FROM listings")
        self.db.write("DELETE FROM history")
        self.posts.clear()
        self.movie_language = "en"
        self.db.set_config("settings", self.db.settings() | {"mode": "preview"})
        self.service.scan_source(apollo)
        self.assertEqual(self.db.movie(1)["match_state"], "ready")
        self.assertEqual(self.posts, [])

    def test_apollo_and_tv3_share_request_history(self):
        self.enable_apollo((101, 102))
        self.connect("auto")
        self.scan_all()
        self.assertEqual([p["mediaId"] for p in self.posts], [101, 102])
        self.assertEqual(self.db.rows("SELECT count(*) FROM listings")[0][0], 3)
        self.assertEqual(self.db.rows("SELECT count(*) FROM history")[0][0], 2)
        self.scan_all()
        self.assertEqual(len(self.posts), 2)

    def test_request_cap_is_shared_across_sources(self):
        self.source_ids = [101, 102]
        self.enable_apollo((103, 104))
        self.connect("auto")
        self.scan_all()
        self.assertEqual([p["mediaId"] for p in self.posts], [101, 102])
        self.assertEqual(self.db.rows("SELECT count(*) FROM listings WHERE match_state='ready'")[0][0], 4)
        self.scan_all()
        self.assertEqual([p["mediaId"] for p in self.posts], [101, 102, 103, 104])

    def test_apollo_failure_preserves_catalogue_and_other_source_continues(self):
        self.enable_apollo()
        self.scan_all()
        saved = dict(self.db.rows("SELECT * FROM listings WHERE source='apollo'")[0])
        self.source_ids.append(103)
        good_feed = list(self.apollo_feed)
        for bad in ([], {}, good_feed + [{}]):
            with self.subTest(feed=bad):
                self.apollo_feed = bad
                # Apollo fails first; TV3 must still run afterward.
                self.service.sources = {"apollo": apollo, "tv3": tv3}
                self.scan_all()
                self.assertEqual(dict(self.db.movie(saved["id"])), saved)
                self.assertTrue(self.db.rows("SELECT * FROM listings WHERE source='tv3' AND source_id='103'"))
                self.assertIn("Apollo Kino:", self.db.rows("SELECT * FROM events WHERE success=0")[-1]["message"])
        self.apollo_feed = good_feed
        self.scan_all()
        self.assertTrue(self.db.movie(saved["id"])["present"])

    def test_apollo_source_labels_links_and_posters_in_full_and_live_views(self):
        self.enable_apollo()
        self.connect()
        self.scan_all()
        listing = self.db.rows("SELECT * FROM listings WHERE source='apollo'")[0]
        for headers in ({}, {"X-TV2ARR-Refresh": "1"}):
            with self.subTest(headers=headers):
                response = self.browser.get("/movies", headers=headers)
                page = BeautifulSoup(response.data, "html.parser")
                cards = page.select(".movie-card")
                self.assertTrue(any("Apollo Kino" in card.get_text() for card in cards))
                self.assertTrue(any("TV3 Play" in card.get_text() for card in cards))
                detail = BeautifulSoup(self.browser.get(f'/movies/{listing["id"]}', headers=headers).data, "html.parser")
                self.assertEqual(detail.find("a", string="View on Apollo Kino")["href"], listing["url"])
                self.assertEqual(detail.select_one(".poster img")["src"], listing["poster"])
                self.assertIn(apollo.POSTER_ORIGIN, response.headers["Content-Security-Policy"])
                self.assertNotIn("img-src *", response.headers["Content-Security-Policy"])
                overview = self.browser.get("/", headers=headers).get_data(as_text=True)
                self.assertIn(apollo.NAME, BeautifulSoup(overview, "html.parser").select_one(".hero p").get_text())

    def test_manual_request_and_history_survive_recreation(self):
        self.connect()
        self.scan()
        response = self.browser.get("/movies")
        self.assertIn("Original 101", response.get_data(as_text=True))
        self.assertNotIn("Ignore", [h.get_text() for h in BeautifulSoup(response.data, "html.parser").select(".movie-copy h2")])
        self.assertEqual(self.browser.post("/movies/1/request").status_code, 403)
        response = self.browser.post("/movies/1/request", data={
            "csrf": self.csrf("/movies/1"),
        }, follow_redirects=True)
        self.assertIn("Request sent to Seerr", response.get_data(as_text=True))
        self.assertEqual(self.posts, [{"mediaType": "movie", "mediaId": 101, "is4k": False}])
        app = create_app(self.config, start_scheduler=False, service_factory=self.service_factory)
        service = app.extensions["tv2arr"]
        self.assertEqual(service.request(1), "Already in movie history")
        self.assertEqual(len(self.posts), 1)

    def test_original_titles_in_headings_candidates_tabs_and_live_updates(self):
        self.connect()
        self.scan()
        for headers in ({}, {"X-TV2ARR-Refresh": "1"}):
            with self.subTest(headers=headers):
                movies = BeautifulSoup(self.browser.get("/movies", headers=headers).data, "html.parser")
                self.assertEqual(movies.select_one(".movie-copy h2").get_text(), "Original 101")
                self.assertEqual(movies.select_one(".movie-copy h2")["lang"], "en")
                detail = BeautifulSoup(self.browser.get("/movies/1", headers=headers).data, "html.parser")
                self.assertEqual(detail.select_one(".film-detail h1").get_text(), "Original 101")
                self.assertEqual(detail.select_one(".film-detail .muted span[lang=lv]").get_text(), "Filma 101")
                self.assertEqual(detail.select_one(".candidates strong").get_text(), "Original 101")
                if not headers:
                    self.assertEqual(detail.title.get_text(), "Original 101 · tv2arr")

        # Before enrichment, fall back to the title supplied by TV3.
        self.db.write("UPDATE listings SET original_title='', candidates='[]', tmdb_id=NULL WHERE id=1")
        detail = BeautifulSoup(self.browser.get("/movies/1").data, "html.parser")
        self.assertEqual(detail.h1.get_text(), "Filma 101")
        self.assertEqual(detail.h1["lang"], "lv")

    def test_verified_original_title_takes_priority_and_is_saved_in_history(self):
        self.movie_original_title = "Dzīvais ūdens"
        self.movie_language = "lv"
        self.connect("auto")
        self.scan()
        listing = self.db.movie(1)
        self.assertEqual(listing["original_title"], "Original 101")
        self.assertEqual(listing["matched_original_title"], "Dzīvais ūdens")
        detail = BeautifulSoup(self.browser.get("/movies/1").data, "html.parser")
        self.assertEqual(detail.h1.get_text(), "Dzīvais ūdens")
        self.assertEqual(detail.h1["lang"], "lv")
        self.assertEqual(self.db.rows("SELECT title FROM history")[0]["title"], "Dzīvais ūdens")
        history = BeautifulSoup(self.browser.get("/history").data, "html.parser")
        self.assertEqual(history.select_one(".history-title strong").get_text(), "Dzīvais ūdens")

    def test_existing_database_and_history_use_cached_original_titles(self):
        self.connect()
        self.scan()
        self.service.request(1)
        self.db.write("UPDATE history SET title='Latvian translation'")
        self.db.write("UPDATE listings SET original_title='Source English title'")
        # Simulate the schema from the previous release, preserving its data.
        with self.db.connect() as db:
            db.execute("ALTER TABLE listings DROP COLUMN matched_original_title")
            db.execute("ALTER TABLE listings DROP COLUMN matched_poster")
        migrated = Storage(self.db.path)
        self.assertEqual(migrated.movie(1)["matched_original_title"], "")
        self.assertIsNone(migrated.movie(1)["matched_poster"])
        self.assertEqual(migrated.movie(1)["poster"], "https://tv3cdn.lv/frame-101.jpg")
        self.assertEqual(migrated.movie(1)["tmdb_id"], 101)
        self.assertEqual(migrated.rows("SELECT count(*) FROM history")[0][0], 1)
        detail = BeautifulSoup(self.browser.get("/movies/1").data, "html.parser")
        self.assertEqual(detail.h1.get_text(), "Original 101")
        history = BeautifulSoup(self.browser.get("/history").data, "html.parser")
        self.assertEqual(history.select_one(".history-title strong").get_text(), "Original 101")
        self.assertEqual(len(self.posts), 1)

        # History remains readable even if its source listing has been removed.
        self.db.write("DELETE FROM listings")
        history = BeautifulSoup(self.browser.get("/history").data, "html.parser")
        self.assertEqual(history.select_one(".history-title strong").get_text(), "Latvian translation")

    def test_manual_match_updates_poster_and_rematch_without_poster_uses_source(self):
        self.connect()
        self.scan()
        self.movie_poster_path = "/chosen-poster.jpg"
        response = self.browser.post("/movies/1/match", data={
            "csrf": self.csrf("/movies/1"), "tmdb_id": 202,
        }, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        poster = "https://image.tmdb.org/t/p/w500/chosen-poster.jpg"
        self.assertEqual(self.db.movie(1)["matched_poster"], poster)
        self.assertEqual(self.db.movie(1)["poster"], "https://tv3cdn.lv/frame-101.jpg")
        for headers in ({}, {"X-TV2ARR-Refresh": "1"}):
            for url in ("/movies", "/movies/1"):
                with self.subTest(headers=headers, url=url):
                    response = self.browser.get(url, headers=headers)
                    page = BeautifulSoup(response.data, "html.parser")
                    self.assertEqual(page.select_one(".poster img")["src"], poster)
                    policy = response.headers["Content-Security-Policy"]
                    images = next(rule.split() for rule in policy.split(";") if rule.strip().startswith("img-src"))
                    self.assertIn("https://image.tmdb.org", images)
                    self.assertNotIn("*", images)
        self.assertEqual(Storage(self.db.path).movie(1)["matched_poster"], poster)

        self.movie_poster_path = None
        response = self.browser.post("/movies/1/match", data={
            "csrf": self.csrf("/movies/1"), "tmdb_id": 303,
        }, follow_redirects=True)
        page = BeautifulSoup(response.data, "html.parser")
        self.assertEqual(page.select_one(".poster img")["src"], "https://tv3cdn.lv/frame-101.jpg")
        self.assertEqual(self.db.movie(1)["matched_poster"], "")
        self.scan()
        self.assertEqual(self.db.movie(1)["tmdb_id"], 303)

    def test_scan_backfills_posters_without_replacing_existing_manual_match(self):
        self.connect()
        self.scan()
        self.db.save_match(1, {"id": 999, "title": "Manual selection", "originalLanguage": "lv"})
        self.db.write("UPDATE listings SET matched_poster=NULL WHERE id=1")
        self.movie_poster_path = "/existing-match.jpg"
        self.scan()
        listing = self.db.movie(1)
        self.assertEqual(listing["tmdb_id"], 999)
        self.assertEqual(listing["matched_title"], "Manual selection")
        self.assertEqual(listing["auto_match"], 0)
        self.assertEqual(listing["matched_poster"], "https://image.tmdb.org/t/p/w500/existing-match.jpg")
        self.assertEqual(self.movie_lookups[-1], 999)
        lookups = len(self.movie_lookups)
        self.scan()
        self.assertEqual(len(self.movie_lookups), lookups)
        self.assertEqual(self.posts, [])

    def test_missing_poster_is_not_rechecked_every_scan(self):
        self.connect()
        self.scan()
        self.db.write("UPDATE listings SET matched_poster=NULL WHERE id=1")
        self.scan()
        self.assertEqual(self.db.movie(1)["matched_poster"], "")
        lookups = len(self.movie_lookups)
        self.scan()
        self.assertEqual(len(self.movie_lookups), lookups)

    def test_poster_refresh_failure_retries_and_preserves_match(self):
        self.connect()
        self.scan()
        self.db.write("UPDATE listings SET matched_poster=NULL WHERE id=1")
        fake_seerr = self.fake_seerr

        def unavailable_details(request):
            if request.url.path == "/seerr/api/v1/movie/101":
                return httpx.Response(503)
            return fake_seerr(request)

        self.fake_seerr = unavailable_details
        self.scan()
        self.assertIsNone(self.db.movie(1)["matched_poster"])
        self.assertEqual(self.db.movie(1)["tmdb_id"], 101)
        self.fake_seerr = fake_seerr
        self.movie_poster_path = "/retried.jpg"
        self.scan()
        self.assertEqual(self.db.movie(1)["matched_poster"], "https://image.tmdb.org/t/p/w500/retried.jpg")

    def test_baseline_auto_request_and_language_gate(self):
        self.connect("auto")
        self.scan()
        self.assertEqual([item["mediaId"] for item in self.posts], [101])
        self.source_ids += [102]
        self.scan()
        self.assertEqual([item["mediaId"] for item in self.posts], [101, 102])
        self.movie_language = "fr"
        self.source_ids += [103]
        self.scan()
        self.assertEqual(self.db.movie(3)["match_state"], "excluded")
        with self.assertRaises(SeerrError):
            self.service.request(3)
        self.db.write("DELETE FROM history WHERE tmdb_id=101")  # Simulate expired local history.
        with self.assertRaises(SeerrError):
            self.service.request(1)  # changed upstream after initial match
        self.assertEqual(len(self.posts), 2)

    def test_auto_requests_existing_manual_matches_and_respects_cap(self):
        self.source_ids = [101, 102, 103]
        self.connect()
        self.scan()
        for listing in self.db.rows("SELECT * FROM listings"):
            self.db.save_match(listing["id"], {
                "id": int(listing["source_id"]), "title": listing["title"], "originalLanguage": "lv",
            })
        self.db.set_config("settings", self.db.settings() | {"mode": "auto"})
        self.scan()
        self.assertEqual([item["mediaId"] for item in self.posts], [101, 102])
        self.scan()
        self.assertEqual([item["mediaId"] for item in self.posts], [101, 102, 103])
        self.scan()
        self.assertEqual(len(self.posts), 3)

    def test_auto_skips_existing_seerr_requests_without_using_submission_cap(self):
        self.source_ids = [101, 102, 103]
        self.connect()
        self.scan()
        # One movie already exists in Seerr but has no local history yet.
        fake_seerr = self.fake_seerr

        def remote_request(request):
            if request.url.path == "/seerr/api/v1/movie/101":
                return httpx.Response(200, json={
                    "id": 101, "title": "Original 101", "originalLanguage": "en",
                    "mediaInfo": {"status": 2, "requests": [{"id": 51, "status": 1}]},
                })
            return fake_seerr(request)

        self.fake_seerr = remote_request
        self.db.set_config("settings", self.db.settings() | {"mode": "auto"})
        self.scan()
        self.assertEqual([item["mediaId"] for item in self.posts], [102, 103])
        self.assertEqual(self.db.rows("SELECT outcome FROM history WHERE tmdb_id=101")[0]["outcome"],
                         "Already requested in Seerr")

    def test_auto_ignores_absent_unmatched_and_unconfirmed_movies(self):
        self.source_ids = [101, 102, 103, 104, 105]
        self.connect()
        self.scan()
        self.source_ids.remove(101)
        self.db.write("UPDATE listings SET match_state='review', auto_match=0 WHERE id=2")
        self.db.write("UPDATE listings SET match_state='excluded', language='fr' WHERE id=3")
        self.db.write("INSERT INTO history VALUES (104, 'Original 104', 'tv3', ?, 'Confirmation needed', NULL, 0)",
                      (now_stamp(),))
        self.db.set_config("settings", self.db.settings() | {"mode": "auto"})
        self.scan()
        self.assertEqual([item["mediaId"] for item in self.posts], [105])
        with self.assertRaisesRegex(SeerrError, "no longer listed"):
            self.service.request(1, automatic=True)

    def test_saving_manual_match_in_auto_mode_requests_it(self):
        self.connect("auto")
        self.search_available = False
        self.scan()
        self.assertEqual(self.db.movie(1)["match_state"], "missing")
        response = self.browser.post("/movies/1/match", data={
            "csrf": self.csrf("/movies/1"), "tmdb_id": 101,
        })
        self.assertEqual(response.status_code, 303)
        with self.service.scan_lock:
            self.assertEqual(self.db.movie(1)["auto_match"], 0)
            self.assertEqual([item["mediaId"] for item in self.posts], [101])

    def test_missing_movies_are_visible_and_cannot_be_requested(self):
        self.connect("auto")
        self.search_available = False
        self.scan()
        listing = self.db.movie(1)
        self.assertEqual(listing["match_state"], "missing")
        self.assertEqual(listing["candidates"], "[]")
        self.assertIsNone(listing["tmdb_id"])
        self.assertIsNotNone(listing["match_checked_at"])
        self.assertEqual(self.posts, [])
        with self.assertRaises(SeerrError):
            self.service.request(1)
        for headers in ({}, {"X-TV2ARR-Refresh": "1"}):
            for url in ("/movies", "/movies?view=review", "/movies?view=missing"):
                with self.subTest(headers=headers, url=url):
                    response = self.browser.get(url, headers=headers)
                    self.assertEqual(response.status_code, 200)
                    page = BeautifulSoup(response.data, "html.parser")
                    self.assertEqual(page.select_one(".tag").get_text(), "Missing from TMDb")
            detail = BeautifulSoup(self.browser.get("/movies/1", headers=headers).data, "html.parser")
            self.assertIn("Missing from TMDb", detail.get_text())
            self.assertIn("once 24 hours have passed", detail.get_text())
            self.assertIsNone(detail.select_one('form[action$="/request"]'))
            overview = BeautifulSoup(self.browser.get("/", headers=headers).data, "html.parser")
            self.assertEqual(overview.select_one('a.metric[href$="view=review"] strong').get_text(), "1")
        page = BeautifulSoup(self.browser.get("/movies?view=missing").data, "html.parser")
        self.assertEqual(page.select_one('.filters [aria-current="page"]').get_text(), "Missing from TMDb")

    def test_missing_retry_waits_24_hours_and_survives_restart(self):
        self.connect()
        self.search_available = False
        checked = now_stamp()
        with patch("tv2arr.service.now_stamp", return_value=checked):
            self.scan()
        query_count = len(self.search_queries)
        self.service = self.service_factory(Storage(self.db.path))
        self.search_available = True
        with patch("tv2arr.service.now_stamp", return_value=checked + MISSING_RETRY_SECONDS - 1):
            self.scan()
        self.assertEqual(len(self.search_queries), query_count)
        self.assertEqual(self.db.movie(1)["match_state"], "missing")
        with patch("tv2arr.service.now_stamp", return_value=checked + MISSING_RETRY_SECONDS):
            self.scan()
        self.assertGreater(len(self.search_queries), query_count)
        self.assertEqual(self.db.movie(1)["match_state"], "ready")
        self.assertEqual(self.db.movie(1)["tmdb_id"], 101)
        self.assertEqual(self.posts, [])
        self.assertNotIn("Original 101", self.browser.get("/movies?view=missing").get_data(as_text=True))

    def test_missing_retry_recovers_with_automatic_requests_and_language_gate(self):
        self.connect("auto")
        for language, state, requested in (("en", "ready", True), ("fr", "excluded", False),
                                            ("", "review", False)):
            with self.subTest(language=language):
                self.db.write("DELETE FROM listings")
                self.db.write("DELETE FROM history")
                self.posts.clear()
                self.search_available = False
                self.scan()
                self.assertEqual(self.posts, [])
                self.search_available = True
                self.movie_language = language
                self.db.write("UPDATE listings SET match_checked_at=?", (now_stamp() - MISSING_RETRY_SECONDS,))
                self.scan()
                self.assertEqual(self.db.movie(1)["match_state"], state)
                self.assertEqual(bool(self.posts), requested)

    def test_missing_retries_skip_absent_movies_and_keep_manual_matches(self):
        self.source_ids = [101, 102, 103]
        self.connect()
        self.search_available = False
        self.scan()
        self.db.save_match(2, {"id": 999, "title": "Manual selection", "originalLanguage": "lv"})
        self.db.write("UPDATE listings SET match_checked_at=?", (now_stamp() - MISSING_RETRY_SECONDS,))
        self.source_ids.remove(101)
        query_count = len(self.search_queries)
        self.search_available = True
        self.scan()
        self.assertEqual(self.search_queries[query_count:], ["Original 103", "Filma 103"])
        self.assertEqual(self.db.movie(1)["match_state"], "missing")
        self.assertEqual(self.db.movie(1)["present"], 0)
        self.assertEqual(self.db.movie(2)["tmdb_id"], 999)
        self.assertEqual(self.db.movie(2)["auto_match"], 0)
        self.assertEqual(self.db.movie(3)["match_state"], "ready")

    def test_missing_retry_error_preserves_status_and_retries_next_scan(self):
        self.connect()
        self.search_available = False
        self.scan()
        checked = now_stamp() - MISSING_RETRY_SECONDS
        self.db.write("UPDATE listings SET match_checked_at=?", (checked,))
        self.search_available = True
        self.rejected_title = "Filma 101"  # Fail after the original-title search succeeded.
        self.scan()
        listing = self.db.movie(1)
        self.assertEqual(listing["match_state"], "missing")
        self.assertEqual(listing["match_checked_at"], checked)
        self.assertEqual(listing["candidates"], "[]")
        self.assertTrue(self.db.rows("SELECT * FROM events WHERE success=0"))
        self.rejected_title = ""
        self.scan()
        self.assertEqual(self.db.movie(1)["match_state"], "ready")

    def test_ambiguous_candidates_stay_in_review_without_daily_retry(self):
        self.connect()
        fake_seerr = self.fake_seerr

        def wrong_year(request):
            response = fake_seerr(request)
            if request.url.path == "/seerr/api/v1/search":
                data = response.json()
                for item in data["results"]:
                    item["releaseDate"] = "1990-01-01"
                return httpx.Response(200, json=data)
            return response

        self.fake_seerr = wrong_year
        self.scan()
        self.assertEqual(self.db.movie(1)["match_state"], "review")
        self.assertNotEqual(self.db.movie(1)["candidates"], "[]")
        query_count = len(self.search_queries)
        self.db.write("UPDATE listings SET match_checked_at=?", (now_stamp() - MISSING_RETRY_SECONDS,))
        self.scan()
        self.assertEqual(len(self.search_queries), query_count)
        self.assertNotIn("Original 101", self.browser.get("/movies?view=missing").get_data(as_text=True))

    def test_upgrade_rechecks_old_empty_searches_and_preserves_saved_matches(self):
        self.source_ids = [101, 102]
        self.connect()
        self.scan()
        self.service.request(2)
        self.db.write("""UPDATE listings SET match_state='review', candidates='[]', tmdb_id=NULL,
                         matched_title=NULL, language=NULL, auto_match=0 WHERE id=1""")
        with self.db.connect() as db:
            db.execute("ALTER TABLE listings DROP COLUMN match_checked_at")
        migrated = Storage(self.db.path)
        self.assertIsNone(migrated.movie(1)["match_checked_at"])
        self.db.set_config("scan_matching_revision", 1)
        self.db.set_config("scan_lookup_revision", self.db.settings()["lookup_revision"])
        self.search_available = False
        self.service.schedule_tick(now_stamp())
        with self.service.scan_lock:
            self.assertEqual(self.db.movie(1)["match_state"], "missing")
            self.assertIsNotNone(self.db.movie(1)["match_checked_at"])
            self.assertEqual(self.db.movie(2)["tmdb_id"], 102)
            self.assertEqual(self.db.rows("SELECT count(*) FROM history")[0][0], 1)
            self.assertFalse(self.service.seerr_lookup_due(self.db.settings()))

    def test_connection_retest_retries_missing_movies_before_daily_deadline(self):
        self.connect()
        self.assertTrue(self.service.scan_async())
        with self.service.scan_lock:
            self.db.write("UPDATE listings SET match_state='new', tmdb_id=NULL WHERE id=1")
        self.search_available = False
        self.scan()
        self.assertEqual(self.db.movie(1)["match_state"], "missing")
        self.search_available = True
        response = self.browser.post("/settings", data={
            "csrf": self.csrf("/settings"), "url": "http://seerr:5055/seerr/",
            "api_key": "", "mode": "manual", "interval": 6, "limit": 2, "action": "test",
        }, follow_redirects=True)
        self.assertIn("Seerr connection verified", response.get_data(as_text=True))
        self.service.schedule_tick(now_stamp())
        with self.service.scan_lock:
            self.assertEqual(self.db.movie(1)["match_state"], "ready")

    def test_enabling_auto_mode_wakes_scan_for_existing_matches(self):
        self.connect()
        self.assertTrue(self.service.scan_async())
        with self.service.scan_lock:
            self.assertFalse(self.service.seerr_lookup_due(self.db.settings()))
        response = self.browser.post("/settings?tab=requests", data={
            "csrf": self.csrf("/settings"), "url": "http://seerr:5055/seerr/",
            "api_key": "", "mode": "auto", "interval": 6, "limit": 2, "action": "save",
        })
        self.assertEqual(response.status_code, 303)
        self.service.schedule_tick(now_stamp())
        with self.service.scan_lock:
            self.assertEqual([item["mediaId"] for item in self.posts], [101])

    def test_preview_mode_does_not_auto_request_matches(self):
        self.connect("preview")
        self.scan()
        self.assertEqual(self.db.movie(1)["match_state"], "ready")
        self.assertEqual(self.posts, [])
        with self.assertRaisesRegex(SeerrError, "disabled"):
            self.service.request(1, automatic=True)

    def test_uncertain_request_and_nightly_expiry(self):
        self.connect()
        self.scan()
        self.timed_out = True
        with self.assertRaises(SeerrError):
            self.service.request(1)
        with self.assertRaisesRegex(SeerrError, "unconfirmed"):
            self.service.request(1)
        self.remote_has_request = True
        self.assertEqual(self.service.request(1), "Already requested in Seerr")

        now = int(datetime(2026, 11, 18, 4, tzinfo=RIGA).timestamp())
        self.db.write("UPDATE history SET recorded_at=?", (retention_cutoff(now) - 1,))
        self.db.write("INSERT INTO history VALUES (102, 'Recent', 'tv3', ?, 'Confirmation needed', NULL, 0)", (now,))
        self.service.maintenance_if_due(now)
        self.service.maintenance_if_due(now + int(timedelta(hours=1).total_seconds()))
        self.assertEqual([record["tmdb_id"] for record in self.db.rows("SELECT * FROM history")], [102])
        self.assertEqual(len(self.db.rows("SELECT * FROM events WHERE kind='Maintenance'")), 1)
        self.assertEqual(self.service.request(1), "Already requested in Seerr")
        self.assertEqual(len(self.posts), 1)

    def sign_in_on_lan(self):
        self.browser.environ_base["REMOTE_ADDR"] = "192.168.2.7"
        response = self.browser.post("/login", data={"csrf": self.csrf("/login"), "password": PASSWORD})
        self.assertEqual(response.status_code, 303)
        return response

    def test_brand_assets_load_before_sign_in_and_on_dashboard(self):
        login = BeautifulSoup(self.browser.get("/login").data, "html.parser")
        logo = login.select_one(".brand img")["src"]
        favicon = login.select_one('link[rel="icon"]')["href"]
        with self.browser.get(logo) as image:
            self.assertEqual(image.mimetype, "image/png")
        with self.browser.get(favicon) as icon, self.browser.get("/favicon.ico") as fallback:
            self.assertTrue(icon.data.startswith(b"\x00\x00\x01\x00"))
            self.assertEqual(fallback.data, icon.data)
        outside = self.browser.get("/favicon.ico", environ_overrides={"REMOTE_ADDR": "192.168.3.8"})
        self.assertEqual(outside.status_code, 403)

        self.sign_in_on_lan()
        dashboard = BeautifulSoup(self.browser.get("/").data, "html.parser")
        self.assertEqual(dashboard.select_one(".brand img")["src"], logo)
        self.assertEqual(dashboard.select_one('link[rel="icon"]')["href"], favicon)

    def test_login_persists_across_restarts_only_for_the_same_browser_and_peer(self):
        response = self.sign_in_on_lan()
        cookie_name = self.app.config["SESSION_COOKIE_NAME"]
        cookie = self.browser.get_cookie(cookie_name)
        self.assertIsNotNone(cookie.expires)
        self.assertTrue(cookie.http_only)
        self.assertEqual(cookie.same_site, "Strict")
        self.assertIn("Expires=", response.headers["Set-Cookie"])

        restarted = create_app(self.config, start_scheduler=False, service_factory=self.service_factory)
        browser = restarted.test_client()
        browser.environ_base["REMOTE_ADDR"] = "192.168.2.7"
        self.assertEqual(browser.get("/").location, "/login")
        browser.set_cookie(cookie_name, cookie.value)
        self.assertEqual(browser.get("/").status_code, 200)
        browser.environ_base["REMOTE_ADDR"] = "192.168.2.8"
        response = browser.get("/", headers={"X-Forwarded-For": "192.168.2.7"})
        self.assertEqual(response.location, "/login")
        self.assertIsNone(browser.get_cookie(cookie_name))
        browser.environ_base["REMOTE_ADDR"] = "192.168.2.7"
        self.assertEqual(browser.get("/").location, "/login")

    def test_remembered_login_renews_until_a_year_of_inactivity(self):
        start = time.time()
        self.sign_in_on_lan()
        for days in (300, 600):
            with patch("time.time", return_value=start + timedelta(days=days).total_seconds()):
                self.assertEqual(self.browser.get("/settings").status_code, 200)
        with patch("time.time", return_value=start + timedelta(days=966).total_seconds()):
            self.assertEqual(self.browser.get("/settings").location, "/login")

    def test_failed_password_does_not_create_persistent_login(self):
        self.browser.environ_base["REMOTE_ADDR"] = "192.168.2.7"
        response = self.browser.post("/login", data={"csrf": self.csrf("/login"), "password": "wrong"})
        self.assertEqual(response.status_code, 401)
        self.assertIsNone(self.browser.get_cookie(self.app.config["SESSION_COOKIE_NAME"]).expires)
        self.assertEqual(self.browser.get("/").location, "/login")

    def test_changed_ip_cannot_submit_form_with_previous_csrf_token(self):
        self.sign_in_on_lan()
        token = self.csrf("/settings?tab=requests")
        self.browser.environ_base["REMOTE_ADDR"] = "192.168.2.8"
        response = self.browser.post("/settings?tab=requests", data={
            "csrf": token, "interval": 12, "limit": 4, "mode": "auto",
        })
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.db.settings()["mode"], "manual")
        self.assertEqual(self.browser.get("/login").status_code, 200)

    def test_public_endpoints_cannot_renew_login_from_another_ip(self):
        for peer, status in (("192.168.2.8", 200), ("192.168.3.8", 403), ("invalid", 403)):
            with self.subTest(peer=peer):
                self.sign_in_on_lan()
                response = self.browser.get("/version", environ_overrides={"REMOTE_ADDR": peer})
                self.assertEqual(response.status_code, status)
                self.assertIsNone(self.browser.get_cookie(self.app.config["SESSION_COOKIE_NAME"]))
                self.assertEqual(self.browser.get("/").location, "/login")

    def test_logout_and_password_change_end_remembered_login(self):
        self.sign_in_on_lan()
        name = self.app.config["SESSION_COOKIE_NAME"]
        cookie = self.browser.get_cookie(name)
        self.browser.post("/logout", data={"csrf": self.csrf("/")})
        self.assertIsNone(self.browser.get_cookie(name))
        self.assertEqual(self.browser.get("/").location, "/login")

        changed = create_app(self.config | {"ADMIN_PASSWORD": PASSWORD + "-new"},
                             start_scheduler=False, service_factory=self.service_factory)
        browser = changed.test_client()
        browser.environ_base["REMOTE_ADDR"] = "192.168.2.7"
        browser.set_cookie(name, cookie.value)
        self.assertEqual(browser.get("/").location, "/login")

    def test_lan_allowlist_uses_peer_address(self):
        external = self.browser.get("/health", environ_overrides={"REMOTE_ADDR": "192.168.3.5"},
                                    headers={"X-Forwarded-For": "192.168.2.7"})
        self.assertEqual(external.status_code, 403)
        local = self.browser.get("/health", environ_overrides={"REMOTE_ADDR": "192.168.2.7"})
        self.assertEqual(local.status_code, 200)

    def test_connecting_seerr_looks_up_previous_scan_immediately(self):
        self.source_ids = [101, 102]
        self.assertTrue(self.service.scan_async())
        with self.service.scan_lock:
            self.assertEqual(self.db.movie(1)["match_state"], "new")
            self.db.write("UPDATE listings SET match_state='review' WHERE id=2")
        self.connect()
        self.service.schedule_tick(now_stamp())
        with self.service.scan_lock:
            self.assertEqual(self.db.movie(1)["match_state"], "ready")
            self.assertEqual(self.db.movie(2)["match_state"], "ready")
        self.assertFalse(self.service.seerr_lookup_due(self.db.settings()))
        self.assertEqual(self.posts, [])

    def test_connection_verifies_seerr_search_in_addition_to_authentication(self):
        self.search_available = False
        response = self.submit_connection()
        self.assertIn("movie search returned no results", response.get_data(as_text=True))
        self.assertFalse(self.db.settings()["url"])

    def test_matching_update_rechecks_cached_review_entries_once(self):
        self.source_ids = [101, 102, 103]
        self.connect()
        self.assertTrue(self.service.scan_async())
        with self.service.scan_lock:
            self.assertFalse(self.service.seerr_lookup_due(self.db.settings()))
            self.db.write(
                """UPDATE listings SET match_state='review', tmdb_id=NULL, year=2023,
                   matched_title=NULL, language=NULL, auto_match=0 WHERE id=1"""
            )
            self.assertNotEqual(self.db.movie(1)["candidates"], "[]")
            self.db.save_match(2, {"id": 999, "title": "Manual selection", "originalLanguage": "lv"})
            self.db.save_match(3, {"id": 103, "title": "Excluded", "originalLanguage": "fr"})
            self.db.set_config("scan_matching_revision", 3)

        self.service.schedule_tick(now_stamp())
        with self.service.scan_lock:
            listing = self.db.movie(1)
            self.assertEqual(listing["match_state"], "ready")
            self.assertEqual(listing["tmdb_id"], 101)
            self.assertEqual(listing["auto_match"], 1)
            self.assertEqual(self.db.movie(2)["tmdb_id"], 999)
            self.assertEqual(self.db.movie(2)["auto_match"], 0)
            self.assertEqual(self.db.movie(3)["match_state"], "excluded")
            self.assertFalse(self.service.seerr_lookup_due(self.db.settings()))
            self.assertEqual(self.posts, [])  # Manual mode only updates matches.
            self.db.write("UPDATE listings SET match_state='review', tmdb_id=NULL WHERE id=1")

        self.assertTrue(self.service.scan_async())
        with self.service.scan_lock:
            self.assertEqual(self.db.movie(1)["match_state"], "review")

    def test_invalid_lookup_is_diagnosed_without_blocking_other_movies(self):
        self.source_ids = [101, 102]
        self.rejected_title = "Original 101"
        self.connect()
        self.scan()
        self.assertEqual(self.db.movie(1)["match_state"], "new")
        self.assertEqual(self.db.movie(2)["match_state"], "ready")
        errors = " ".join(row["message"] for row in self.db.rows("SELECT * FROM events WHERE success=0"))
        self.assertIn("lookup for Filma 101", errors)
        self.assertIn("HTTP 400 for GET /api/v1/search. Invalid search query.", errors)
        self.assertNotIn(API_KEY, errors)
        summary = self.db.rows("SELECT * FROM events ORDER BY id DESC LIMIT 1")[0]
        self.assertIn("HTTP 400", summary["details"])
        self.assertNotIn(API_KEY, summary["details"])

    def test_search_retries_without_an_explicitly_rejected_language(self):
        self.reject_latvian_locale = True
        self.connect()
        self.scan()
        self.assertEqual(self.db.movie(1)["match_state"], "ready")

    def test_search_percent_encodes_spaces_and_reserved_characters(self):
        examples = {
            "Kā savaldzināt princi": b"K%C4%81%20savaldzin%C4%81t%20princi",
            "Uzzīmēt Ziemassvētkus": b"Uzz%C4%ABm%C4%93t%20Ziemassv%C4%93tkus",
            "Ziemassvētki Šveicē": b"Ziemassv%C4%93tki%20%C5%A0veic%C4%93",
            "Ocean's Eleven (2001) + A&B?": b"Ocean%27s%20Eleven%20%282001%29%20%2B%20A%26B%3F",
        }

        def validate_search(request):
            self.assertEqual(request.url.path, "/api/v1/search")
            title = request.url.params["query"]
            raw = dict(part.split(b"=", 1) for part in request.url.query.split(b"&"))
            self.assertEqual(raw[b"query"], examples[title])
            self.assertEqual(request.url.params["page"], "1")
            self.assertEqual(request.url.params["language"], "lv")
            return httpx.Response(200, json={"results": [{"id": 1, "mediaType": "movie", "title": title}]})

        with Seerr("http://seerr:5055", API_KEY, httpx.MockTransport(validate_search)) as api:
            for title in examples:
                with self.subTest(title=title):
                    self.assertEqual(api.search(title, "lv")[0]["title"], title)


if __name__ == "__main__":
    unittest.main()
