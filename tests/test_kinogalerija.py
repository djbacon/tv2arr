import unittest

from tv2arr.sources import kinogalerija


SCREENING = """
<div class="week_d">
  <a href="/index.php/lv/sodien-2/event/941">
    <img src="/images/rugtie.jpg">
    <div><div>19.00</div><div>Rūgtie svētki <br/>Amarga Navidad</div></div>
  </a>
</div>
"""
DETAIL = """
<base href="https://www.kinogalerija.lv/index.php/lv/sodien-2/event/941">
<div id="content">
  <div class="custom_mid"><h2>Rūgtie svētki <div class="cm_coment">Amarga Navidad</div></h2></div>
  <div class="evnt"><img src="/images/rugtie.jpg"><div>20.12. Svētdiena 19.00</div></div>
  <p>Valsts:&nbsp;<b>Spānija, 2026.</b></p>
  <p>Filma risinās 2004. gadā.</p>
</div>
"""
MOVIE = {"url": kinogalerija.URL + "/event/941", "title": "Rūgtie svētki"}


def schedule(*rows):
    return f"""
        <div id="content"><div class="m_week">{''.join(rows)}</div></div>
        <div id="right_col"><a href="/index.php/lv/sodien-2/event/945">Bezmaksas kino seansi</a></div>
        <div id="footer"></div>
    """


class KinoGalerijaTest(unittest.TestCase):
    def test_weekly_screenings_deduplicate_by_event_without_times_or_sidebar(self):
        repeat = SCREENING.replace("19.00", "20:30")
        local = SCREENING.replace("941", "942").replace("Rūgtie svētki <br/>Amarga Navidad", "Uļa")
        programme = SCREENING.replace("941", "943").replace("Rūgtie svētki", "Īsfilmu programma")
        self.assertEqual(kinogalerija.parse_listing(schedule(SCREENING, repeat, local, programme)), [
            ("941", "Rūgtie svētki", MOVIE["url"]),
            ("942", "Uļa", kinogalerija.URL + "/event/942"),
        ])

    def test_rejects_empty_incomplete_conflicting_and_foreign_listings(self):
        for html in (
            schedule(), schedule(SCREENING).split('id="footer"')[0],
            schedule(SCREENING, SCREENING.replace("Rūgtie svētki", "Different")),
            schedule(SCREENING.replace("Rūgtie svētki", "")),
            schedule(SCREENING.replace('href="/index', 'href="https://example.com/index')),
            schedule(SCREENING.replace("event/941", "event/abc")),
            schedule(SCREENING.replace("19.00", "Missing time")),
        ):
            with self.subTest(html=html), self.assertRaises(ValueError):
                kinogalerija.parse_listing(html)

    def test_uses_only_production_metadata_for_year(self):
        for line, year in (
            ("Valsts:&nbsp;<b>Spānija, 2026.</b>", 2026),
            ("<strong>2024.&nbsp; 1.26</strong>", 2024),
            ("2025. 1h 39", 2025),
            ("2024. gadā sākās filmēšana.", None),
            ("Valsts: Latvija, 2025.</p><p>2024. 1.26", None),
        ):
            with self.subTest(line=line):
                html = DETAIL.replace("Valsts:&nbsp;<b>Spānija, 2026.</b>", line)
                self.assertEqual(kinogalerija.parse_details(html, MOVIE), (
                    "Amarga Navidad", year, kinogalerija.ORIGIN + "/images/rugtie.jpg",
                ))

    def test_verifies_detail_page_and_restricts_poster_origin(self):
        for html in ("", DETAIL.replace("/event/941", "/event/943"), DETAIL.replace("Rūgtie", "Citi")):
            with self.subTest(html=html), self.assertRaises(ValueError):
                kinogalerija.parse_details(html, MOVIE)
        html = DETAIL.replace("/images/", "//example.com/images/")
        self.assertEqual(kinogalerija.parse_details(html, MOVIE)[2], "")
