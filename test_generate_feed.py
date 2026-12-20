from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import xml.etree.ElementTree as ET
from generate_feed import extract_listing, extract_rows, merge, update, publication_date, existing, MEDIA

def sample(slug='un-article', title="Actualité & espace", date="08 décembre 2026"):
    return {"title": title, "link": "/air/actualites/" + slug, "description": "Résumé <exemple> & source.", "date": date}

class FeedTests(unittest.TestCase):
    def test_html_listing(self):
        markup = """<main id="main-content"><h3><a href="/actualites/hors-sujet">Autre rubrique</a></h3><div class="fr-card__content"><h3><a href="/air/actualites/exemple">Actualité &amp; espace</a></h3><p class="fr-card__desc">Résumé &lt;exemple&gt;</p><div class="fr-card__end"><p class="fr-card__detail fr-text--xs">08 décembre 2026</p></div></div></main>"""
        result = extract_rows(extract_listing(markup))
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["title"], "Actualité & espace")
        self.assertEqual(result[0]["description"], "Résumé <exemple>")
        with self.assertRaises(ValueError):
            extract_listing("<html><body>Page intermédiaire</body></html>")
    def test_maximum(self):
        rows = [sample(f"article-{i}") for i in range(110)]
        self.assertEqual(len(merge([], extract_rows(rows))), 100)
    def test_image_from_actual_card_structure(self):
        markup = """<main id="main-content"><div class="fr-card fr-card--horizontal">
          <div class="fr-card__body"><div class="fr-card__content">
            <h3><a href="/air/actualites/exemple">Actualité synthétique</a></h3>
            <p class="fr-card__desc">Résumé &amp; source</p>
            <div class="fr-card__end"><p class="fr-card__detail">20 décembre 2026</p></div>
          </div></div>
          <div class="fr-card__header"><picture>
            <source srcset="https://www.defense.gouv.fr/sites/default/files/air/photo.jpg">
            <img class="fr-responsive-img" src="/sites/default/files/styles/16_9_md/public/air/photo.jpg?itok=abc&amp;x=1">
          </picture></div>
        </div></main>"""
        image = extract_rows(extract_listing(markup))[0]["image"]
        self.assertEqual(image, "https://www.defense.gouv.fr/sites/default/files/styles/16_9_md/public/air/photo.jpg?itok=abc&x=1")
    def test_image_fallback_and_reject_external(self):
        markup = """<main id="main-content"><div class="fr-card">
          <div class="fr-card__content"><h3><a href="/air/actualites/exemple">Actualité synthétique</a></h3><p class="fr-card__detail">20 décembre 2026</p></div>
          <picture><source srcset="/sites/default/files/air/photo.jpg"><img src="data:image/gif;base64,abc"></picture>
        </div></main>"""
        self.assertEqual(extract_rows(extract_listing(markup))[0]["image"], "https://www.defense.gouv.fr/sites/default/files/air/photo.jpg")
        unsafe = markup.replace("/sites/default/files/air/photo.jpg", "https://example.net/photo.jpg")
        self.assertEqual(extract_rows(extract_listing(unsafe))[0]["image"], "")
    def test_upgrade_with_media_and_no_duplicate_html(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "feed.xml"
            url = "https://example.org/rss.xml"
            bare = sample()
            self.assertTrue(update(path, [bare], url))
            old = ET.parse(path).find("./channel/item")
            guid = old.findtext("guid")
            pubdate = old.findtext("pubDate")
            image = "https://www.defense.gouv.fr/sites/default/files/air/photo.jpg?itok=abc&x=1"
            row = dict(bare, image=image)
            self.assertTrue(update(path, [row], url))
            item = ET.parse(path).find("./channel/item")
            self.assertEqual(item.findtext("guid"), guid)
            self.assertEqual(item.findtext("pubDate"), pubdate)
            self.assertEqual(item.find(f"{{{MEDIA}}}thumbnail").get("url"), image)
            self.assertEqual(item.find(f"{{{MEDIA}}}content").get("medium"), "image")
            self.assertIn("<img", item.findtext("description"))
            self.assertIn("&amp;", item.findtext("description"))
            self.assertEqual(existing(path)[0]["description"], bare["description"])
            self.assertFalse(update(path, [row], url))
            self.assertFalse(update(path, [bare], url))
            self.assertEqual(ET.parse(path).find("./channel/item").findtext("description").count("<img"), 1)
    def test_date(self):
        self.assertEqual(publication_date("08 décembre 2026"), "Mon, 07 Dec 2026 23:00:00 GMT")
    def test_dedup(self):
        self.assertEqual(len(extract_rows([sample(), sample()])), 1)
    def test_invalid(self):
        with self.assertRaises(ValueError):
            extract_rows([])
        with self.assertRaises(ValueError):
            extract_rows([sample(date="")])
    def test_historical_and_safe_output(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "rss.xml"
            self.assertTrue(update(path, [sample()], "https://example.org/rss.xml"))
            original = path.read_bytes()
            self.assertFalse(update(path, [sample()], "https://example.org/rss.xml"))
            with self.assertRaises(ValueError):
                update(path, [], "https://example.org/rss.xml")
            self.assertEqual(original, path.read_bytes())
            self.assertTrue(update(path, [sample("autre", date="09 décembre 2026")], "https://example.org/rss.xml"))
            root = ET.parse(path).getroot()
            self.assertEqual(len(root.findall("./channel/item")), 2)
            self.assertEqual(root.findtext("./channel/item[2]/title"), "Actualité & espace")

if __name__ == "__main__":
    unittest.main()
