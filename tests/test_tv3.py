import unittest

from tv2arr.sources import tv3


PAGE = """
<meta property="og:type" content="video.movie">
<meta property="og:url" content="https://play.tv3.lv/filmas/filma-101/">
<meta property="og:image" content="https://tv3cdn.lv/thumbnails/film.jpg">
<meta property="video:release_date" content="2026-11-27T22:21:38+02:00">
<div class="tv3-tvplay-video-single-post" data-video-id="101">
  <div class="tv3-video-post-labels">
    <span class="tv3-video-post-label tvplay-video-label__special">Pēdējā iespēja</span>
    <span class="tv3-video-post-label">2024</span>
    <span class="tv3-video-post-label tvplay-video-label__special">18+</span>
    <span class="tv3-video-post-label">The Fabulous Four</span>
  </div>
</div>
<div class="tv3-video-post-labels">
  <span class="tv3-video-post-label">Unrelated film</span>
</div>
"""


class TV3Test(unittest.TestCase):
    def test_reads_movie_labels_without_promotion_or_rating(self):
        self.assertEqual(tv3.parse_details(PAGE, "101"), (
            "The Fabulous Four", 2024, "https://tv3cdn.lv/thumbnails/film.jpg",
        ))

    def test_does_not_substitute_broadcast_date_or_badge_for_missing_metadata(self):
        self.assertEqual(tv3.parse_details(PAGE.replace("2024", ""), "101")[:2],
                         ("The Fabulous Four", None))
        self.assertEqual(tv3.parse_details(PAGE.replace("The Fabulous Four", ""), "101")[:2],
                         ("", 2024))

    def test_unverified_pages_fail_so_the_next_scan_can_retry(self):
        for html in (
            PAGE.replace('data-video-id="101"', 'data-video-id="102"'),
            PAGE.replace("filma-101", "filma-102"),
            PAGE.replace("video.movie", "video.episode"),
            PAGE.replace("2024", "").replace("The Fabulous Four", ""),
            f'<meta name="{tv3.PRODUCT_META}Id" content="102">' + PAGE,
            "<html>Unavailable</html>",
        ):
            with self.subTest(html=html), self.assertRaises(ValueError):
                tv3.parse_details(html, "101")

    def test_rejects_untrusted_poster_origins(self):
        for origin in ("http://tv3cdn.lv", "https://tv3cdn.lv.example.org", "https://tv3cdn.lv@example.org"):
            with self.subTest(origin=origin):
                self.assertEqual(tv3.parse_details(PAGE.replace("https://tv3cdn.lv", origin), "101")[2], "")
