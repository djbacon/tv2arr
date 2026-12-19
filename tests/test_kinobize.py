import unittest

from tv2arr.sources import kinobize


def grid(*cards):
    return '<div class="schedule grid repertoire"><ul>' + "".join(cards) + "</ul></div>"


def card(section="filmas", sid="807", title="Uļa"):
    return f"""
        <li><a href="/lv/repertuars/{section}/ula/{sid}?ref=calendar#sessions">
            <span class="pin">Pirmizrāde</span>
            <p class="title"> {title} </p><p class="translate">Ulya</p></a>
            <div><a class="ticket" href="#" data-session-id="123" data-movie-id="{sid}">Biļetes</a></div>
            <div><a class="ticket" href="#" data-session-id="124" data-movie-id="{sid}">Biļetes</a></div>
        </li>
    """


MOVIE = {"source_id": "807", "title": "Uļa", "url": kinobize.ORIGIN + "/lv/repertuars/filmas/ula/807"}
DETAIL = f"""
    <meta property="og:url" content="{MOVIE['url']}">
    <meta property="og:image" content="http://www.kinobize.lv/upload/repertoire/807/large/film still.jpg">
    <div class="article asideright movie">
        <div class="head"><h1>Uļa </h1><div class="slogan"><p>Ulya</p></div></div>
        <p>1999</p><p class="key">Gads:</p><p class="value">2026</p>
        <p class="key">Valoda:</p><p class="value">LV, RU</p>
    </div>
"""


class KinoBizeTest(unittest.TestCase):
    def test_only_one_listing_per_film_without_badges_or_ticket_text(self):
        html = grid(
            card(), card(), card("berniem", "11", "Bērnu filma"),
            card("klasikas-kino-vakari", "12", "Klasika"), card("60-gadiem", "13", "Filma"),
            card("teatra-izrades", "14"), card("notikums", "15"), card("kino-skola", "16"),
            card("berniem", "17", "Ziemas īsfilmas"),
        )
        movies = kinobize.parse_listing(html)
        self.assertEqual(movies[0], ("807", "Uļa", MOVIE["url"]))
        self.assertEqual([m[0] for m in movies], ["807", "11", "12", "13"])

    def test_rejects_empty_partial_or_inconsistent_programmes(self):
        for html in (
            "", grid(), grid(card(), card(sid="12", title=" ")), grid(card(), card(title="Other")),
            grid(card().replace('href="/lv', 'href="https://invalid.example/lv')),
            grid(card().replace('data-movie-id="807"', 'data-movie-id="123"')),
            '<div class="schedule list"><a data-movie-id="88"></a></div>' + grid(card()),
        ):
            with self.subTest(html=html), self.assertRaises(ValueError):
                kinobize.parse_listing(html)

    def test_reads_labeled_year_and_upgrades_only_the_films_own_image(self):
        self.assertEqual(kinobize.parse_details(DETAIL, MOVIE), (
            "Ulya", 2026, kinobize.ORIGIN + "/upload/repertoire/807/large/film still.jpg",
        ))
        for bad in ("http://other.example/upload/repertoire/807", "http://www.kinobize.lv/upload/repertoire/1"):
            html = DETAIL.replace("http://www.kinobize.lv/upload/repertoire/807", bad)
            self.assertEqual(kinobize.parse_details(html, MOVIE)[2], "")
        self.assertIsNone(kinobize.parse_details(DETAIL.replace("2026", "Dažādi"), MOVIE)[1])

    def test_rejects_wrong_film(self):
        for html in ("", DETAIL.replace("/ula/807", "/ula/808"), DETAIL.replace("Uļa", "Another film")):
            with self.subTest(html=html), self.assertRaises(ValueError):
                kinobize.parse_details(html, MOVIE)
