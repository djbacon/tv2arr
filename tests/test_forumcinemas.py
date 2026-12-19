import unittest

from tv2arr.sources import forumcinemas


FILM = """
<Event>
  <ID>302853</ID>
  <Title>Bāka (2019)</Title>
  <OriginalTitle>The Lighthouse (2019)</OriginalTitle>
  <ProductionYear>2019</ProductionYear>
  <dtLocalRelease>2026-12-25T00:00:00</dtLocalRelease>
  <EventType>Movie</EventType>
  <Genres>Drāma, Šausmu</Genres>
  <EventURL>http://www.forumcinemas.lv/event/302853/title/b%C4%81ka_2019/?area=1#show</EventURL>
  <Images>
    <EventLargeImagePortrait>http://forumcinemaslv.blob.core.windows.net/1012/poster.jpg</EventLargeImagePortrait>
  </Images>
</Event>
"""


def parse(*events):
    return forumcinemas.parse_catalogue('<Events>' + ''.join(events) + '</Events>')


class ForumCinemasTest(unittest.TestCase):
    def test_extracts_titles_and_production_year_with_https_links(self):
        catalogue = parse(FILM)
        self.assertEqual(catalogue.listings, [
            ("302853", "Bāka", "https://www.forumcinemas.lv/event/302853/title/b%C4%81ka_2019/"),
        ])
        self.assertEqual(catalogue.details["302853"], (
            "The Lighthouse", 2019, forumcinemas.POSTER_ORIGIN + "/1012/poster.jpg",
        ))

    def test_cleans_only_known_labels_and_preserves_meaningful_punctuation(self):
        for raw, expected in (
            ("Lācis, lauva un zars: Yellow Letters", "Yellow Letters"),
            ("Jingle All the Way: Extended version (1996)", "Jingle All the Way"),
            ("Zvaniņš skan: Paplašinātā versija (1996)", "Zvaniņš skan"),
            ("Spider-Man: (Brand New) Brand New Day", "Spider-Man: (Brand New) Brand New Day"),
            ("2001: A Space Odyssey", "2001: A Space Odyssey"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(forumcinemas.clean_title(raw), expected)

    def test_skips_performances_secret_screenings_and_episode_collections(self):
        other = FILM.replace("302853", "304991")
        for event in (
            other.replace("Movie", "LiveEvent"), other.replace("Movie", "TheatrePerformance"),
            other.replace("Movie", "Concert"), other.replace("Drāma", "Koncerts"),
            other.replace("Šausmu", "Izstāde"), other.replace("Drāma", "Slepens"),
            other.replace("Bāka", "Pilns stāsts 6 sērijās"),
        ):
            with self.subTest(event=event):
                self.assertEqual(parse(FILM, event).listings, parse(FILM).listings)

    def test_rejects_empty_malformed_ambiguous_or_foreign_data(self):
        for xml in ("", "<html>Unavailable</html>", "<Events/>", "<Events>" + FILM,
                    "<!DOCTYPE Events><Events>" + FILM + "</Events>"):
            with self.subTest(xml=xml), self.assertRaises(ValueError):
                forumcinemas.parse_catalogue(xml)
        for event in (
            FILM, "<Event/>", FILM.replace("302853", "0"),
            FILM.replace("302853", "42").replace("Bāka (2019)", " "),
            FILM.replace("<ID>302853", "<ID>42"),
            FILM.replace("302853", "42").replace("forumcinemas.lv/", "forumcinemas.lv.example/"),
        ):
            with self.subTest(event=event), self.assertRaises(ValueError):
                parse(FILM, event)

    def test_missing_metadata_does_not_use_screening_year_or_foreign_image(self):
        event = FILM.replace("The Lighthouse (2019)", "").replace(">2019<", ">0<")
        event = event.replace("forumcinemaslv.blob.core.windows.net", "example.com")
        self.assertEqual(parse(event).details["302853"], ("", None, ""))
