import unittest

import httpx

from tv2arr.sources import replay


def movie(sid=101, **changes):
    return {
        "id": sid, "mainCategory": {"id": 8279, "slug": "filmas"},
        "title": f"Filma {sid}. Drāma", "slug": f"filma-{sid}-drama",
        "webUrl": f"https://telpa.lsm.lv/filmas,8279/filma-{sid}-drama,{sid}",
        "type": "VOD", "contentKind": "VIDEO", "clip": False,
        "originalTitle": f"Original {sid}", "year": 2019,
        "images": {"3x4": [{"url": f"//r.dcs.redcdn.pl/scale/{sid}.jpg"}]},
    } | changes


def page(items, start=0, total=None):
    return {
        "meta": {"totalCount": len(items) if total is None else total, "firstResult": start, "maxResults": 50},
        "items": items,
    }


class ReplayTest(unittest.TestCase):
    def client(self, handler):
        client = httpx.Client(transport=httpx.MockTransport(handler))
        self.addCleanup(client.close)
        return client

    def test_pagination_reads_complete_film_category_with_metadata(self):
        items = [movie(sid) for sid in range(101, 152)]
        offsets = []

        def respond(request):
            self.assertEqual(str(request.url).split("?")[0], "https://telpa.lsm.lv/api/products/vods")
            self.assertEqual(request.headers["Referer"], "https://telpa.lsm.lv/filmas")
            self.assertEqual(request.url.params["platform"], "BROWSER")
            self.assertEqual(request.url.params["mainCategoryId[]"], "8279")
            self.assertEqual(request.url.params["maxResults"], "50")
            start = int(request.url.params["firstResult"])
            offsets.append(start)
            return httpx.Response(200, json=page(items[start:start+50], start, len(items)))

        catalogue = replay.listing(self.client(respond))
        self.assertEqual(offsets, [0, 50])
        self.assertEqual(len(catalogue.listings), 51)
        self.assertEqual(catalogue.listings[0], (
            "telpa:101", "Filma 101", "https://telpa.lsm.lv/filmas,8279/filma-101-drama,101",
        ))
        self.assertEqual(catalogue.details["telpa:151"], (
            "Original 151", 2019, "https://r.dcs.redcdn.pl/scale/151.jpg",
        ))

    def test_title_cleanup_preserves_title_segments_and_punctuation(self):
        for title, expected in (
            ("Dvēseļu putenis. Vēsturiska drāma", "Dvēseļu putenis"),
            ("Sapņu ceļojums. Kirasao. Romantiska filma", "Sapņu ceļojums. Kirasao"),
            ("Sveiciens no Marsa! Ģimenes filma", "Sveiciens no Marsa!"),
            ("Sirds pienākums. Laipni lūgti Rīgenē! Romantiska filma", "Sirds pienākums. Laipni lūgti Rīgenē!"),
            ("Frenks. Igaunijas mākslas filma", "Frenks"),
            ("Mans klasesbiedrs Lāšs", "Mans klasesbiedrs Lāšs"),
            ("Filma. Nezināms apakšvirsraksts", "Filma. Nezināms apakšvirsraksts"),
        ):
            with self.subTest(title=title):
                self.assertEqual(replay.parse_item(movie(title=title))[1], expected)

    def test_skips_clips_audio_and_episodes(self):
        items = [movie(), movie(102, type="EPISODE"), movie(103, contentKind="AUDIO"), movie(104, clip=True)]
        catalogue = replay.listing(self.client(lambda r: httpx.Response(200, json=page(items))))
        self.assertEqual(catalogue.listings, [replay.parse_item(movie())])
        self.assertEqual(set(catalogue.details), {"telpa:101"})

    def test_rejects_invalid_identities_and_wrong_category(self):
        for changes in ({"id": True}, {"id": 0}, {"id": "101"}, {"mainCategory": {"id": 123}},
                        {"mainCategory": None}, {"title": ""}, {"slug": "../other"}, {"slug": "different"},
                        {"type": None}, {"contentKind": None}, {"clip": "false"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replay.parse_item(movie(**changes))

    def test_rejects_untrusted_or_mismatched_movie_links(self):
        url = movie()["webUrl"]
        for bad in (url.replace("telpa.lsm.lv", "evil.test"), url.replace("https:", "http:"),
                    url + "?q=1", url + "#other", url.replace(",101", ",102"), None):
            with self.subTest(url=bad), self.assertRaises(ValueError):
                replay.parse_item(movie(webUrl=bad))

    def test_rejects_empty_incomplete_or_oversized_catalogues(self):
        for body in (None, [], {}, {"meta": []}, page([]), page([movie(clip=True)]),
                     page([movie()], total=True), page([movie()], total=2), page([movie()], total=5001),
                     page([movie()], start=1), page([movie()]) | {"items": {}}, page([{}]), page([None])):
            with self.subTest(body=body), self.assertRaises(ValueError):
                replay.listing(self.client(lambda r: httpx.Response(200, json=body)))

    def test_rejects_duplicate_movies_and_changing_totals_across_pages(self):
        first = page([movie(sid) for sid in range(101, 151)], total=51)
        for second in (page([movie()], 50, 51), page([movie(151), movie(152)], 50, 52),
                       page([], 50, 51), page([movie(151)], 0, 51)):
            with self.subTest(second=second):
                def respond(request):
                    body = first if request.url.params["firstResult"] == "0" else second
                    return httpx.Response(200, json=body)
                with self.assertRaises(ValueError):
                    replay.listing(self.client(respond))

    def test_http_errors_and_invalid_json_fail_without_fallback(self):
        for status, body, error in ((403, "denied", httpx.HTTPStatusError),
                                    (503, "unavailable", httpx.HTTPStatusError),
                                    (302, "", httpx.HTTPStatusError), (200, "<html>blocked</html>", ValueError)):
            with self.subTest(status=status):
                with self.assertRaises(error):
                    replay.listing(self.client(lambda r: httpx.Response(status, text=body)))

    def test_production_year_is_never_inferred_from_availability(self):
        for year in (None, 0, True, "unknown", "2026-11-17", 3000):
            with self.subTest(year=year):
                item = movie(originalTitle=None, year=year, since="2026-11-17T20:05:00Z")
                self.assertEqual(replay.metadata(item)[:2], ("", None))

    def test_poster_prefers_portrait_then_falls_back_to_landscape(self):
        images = movie()["images"]
        images["16x9"] = [{"url": "https://r.dcs.redcdn.pl/landscape.jpg"}]
        self.assertEqual(replay.poster_url(images), "https://r.dcs.redcdn.pl/scale/101.jpg")
        del images["3x4"]
        self.assertEqual(replay.poster_url(images), "https://r.dcs.redcdn.pl/landscape.jpg")

    def test_poster_urls_are_limited_to_telpa_image_origin(self):
        for poster in (None, 7, "javascript:alert(1)", "http://r.dcs.redcdn.pl/a.jpg", "//evil.test/a.jpg",
                       "https://r.dcs.redcdn.pl.evil.test/a.jpg", "https://r.dcs.redcdn.pl@evil.test/a.jpg"):
            with self.subTest(poster=poster):
                self.assertEqual(replay.poster_url({"3x4": [{"url": poster}]}), "")
