from pathlib import Path
from io import BytesIO
import os
from unittest.mock import Mock
from PIL import Image
from tempfile import TemporaryDirectory
import unittest
import xml.etree.ElementTree as ET
from generate_feed import (extract_listing, extract_rows, merge, update, publication_date, existing, MEDIA, SOURCE,
                           save_thumbnail, valid_thumbnail, thumbnail_name, collect_thumbnails, make_rss)

def sample(slug='un-article', title="Actualité & espace", date="08 décembre 2026"):
    return {"title": title, "link": "/air/actualites/" + slug, "description": "Résumé <exemple> & source.", "date": date}

def example_image():
    out = BytesIO()
    photo = Image.new("RGB", (1400, 900), "steelblue")
    exif = Image.Exif()
    exif[315] = "Auteur de test"
    photo.save(out, format="JPEG", exif=exif)
    return out.getvalue()

IMAGE_URL = "https://www.defense.gouv.fr/sites/default/files/air/photo.jpg?itok=abc&x=1"
FEED_URL = "https://rvbcocardes.github.io/airfr-rss/feed.xml"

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
            bare = sample()
            # Ancienne version : une URL externe déclarée dans le XML.
            row = dict(bare, image=IMAGE_URL)
            path.write_bytes(make_rss(extract_rows([row]), FEED_URL))
            old = ET.parse(path).find("./channel/item")
            guid = old.findtext("guid")
            pubdate = old.findtext("pubDate")
            name = thumbnail_name(IMAGE_URL)
            save_thumbnail(example_image(), path.parent / "images" / name)
            mirrored = dict(row, hosted_image=name)
            local_url = FEED_URL.removesuffix("feed.xml") + "images/" + name
            self.assertTrue(update(path, [mirrored], FEED_URL))
            item = ET.parse(path).find("./channel/item")
            self.assertEqual(item.findtext("guid"), guid)
            self.assertEqual(item.findtext("pubDate"), pubdate)
            self.assertEqual(item.find(f"{{{MEDIA}}}thumbnail").get("url"), local_url)
            self.assertEqual(item.find(f"{{{MEDIA}}}content").get("type"), "image/jpeg")
            self.assertIn(local_url, item.findtext("description"))
            self.assertEqual(existing(path)[0]["description"], bare["description"])
            self.assertFalse(update(path, [mirrored], FEED_URL))
            # Si l'image est indisponible à la prochaine collecte, garder la JPG locale.
            self.assertFalse(update(path, [bare], FEED_URL))
            self.assertEqual(ET.parse(path).find("./channel/item").findtext("description").count("<img"), 1)
            # Si le fichier local est réellement perdu, supprimer le lien cassé.
            (path.parent / "images" / name).unlink()
            self.assertTrue(update(path, [bare], FEED_URL))
            self.assertIsNone(ET.parse(path).find(f"./channel/item/{{{MEDIA}}}thumbnail"))

    def test_thumbnail_created_and_credit_preserved(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "photo.jpg"
            save_thumbnail(example_image(), path)
            self.assertTrue(valid_thumbnail(path))
            with Image.open(path) as im:
                self.assertEqual(im.size, (720, 463))
                self.assertEqual(im.getexif().get(315), "Auteur de test")
            bad = Path(folder) / "bad.jpg"
            with self.assertRaises(OSError):
                save_thumbnail(b"<html>page intermediaire</html>", bad)
            self.assertFalse(bad.exists())

    def test_migration_without_download_keeps_articles(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "feed.xml"
            row = dict(sample(), image=IMAGE_URL)
            path.write_bytes(make_rss(extract_rows([row]), FEED_URL))
            self.assertTrue(update(path, [row], FEED_URL))
            item = ET.parse(path).find("./channel/item")
            self.assertIsNone(item.find(f"{{{MEDIA}}}thumbnail"))
            self.assertEqual(item.findtext("description"), row["description"])
            self.assertFalse(update(path, [row], FEED_URL))

    def test_capture_uses_actual_current_src_and_existing_file(self):
        with TemporaryDirectory() as folder:
            page = Mock()
            locator = page.locator.return_value
            locator.all.return_value = []
            row = dict(sample(), image="https://www.defense.gouv.fr/sites/default/files/styles/test/photo.jpg")
            locator.evaluate_all.return_value = [{"link": row["link"], "source": IMAGE_URL, "ready": True}]
            response = Mock(headers={"content-type": "image/jpeg"})
            response.body.return_value = example_image()
            collect_thumbnails(page, [row], {IMAGE_URL: response}, Path(folder))
            name = thumbnail_name(IMAGE_URL)
            self.assertEqual(row["hosted_image"], name)
            self.assertTrue(valid_thumbnail(Path(folder) / name))
            response.body.assert_called_once()
            # Même URL déjà en cache : pas de nouvelle exportation des données.
            new = sample()
            collect_thumbnails(page, [new], {}, Path(folder))
            self.assertEqual(new["hosted_image"], name)

    def test_pruning_retains_historical_valid_images(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "feed.xml"
            image_dir = path.parent / "images"
            name = thumbnail_name(IMAGE_URL)
            orphan = thumbnail_name(IMAGE_URL + "2")
            for filename in (name, orphan):
                save_thumbnail(example_image(), image_dir / filename)
            update(path, [dict(sample(), hosted_image=name)], FEED_URL)
            self.assertTrue((image_dir / name).exists())
            self.assertFalse((image_dir / orphan).exists())
            update(path, [sample("nouveau")], FEED_URL)
            self.assertTrue((image_dir / name).exists())
            self.assertEqual(len(existing(path)), 2)

    @unittest.skipUnless(os.environ.get("GITHUB_ACTIONS") == "true", "Chromium installé dans GitHub Actions")
    def test_chromium_with_simulated_source(self):
        # Pas de réseau externe : Playwright intercepte intégralement le site fictif.
        from playwright.sync_api import sync_playwright
        markup = f"""<main id='main-content'><div class='fr-card'>
        <div class='fr-card__content'><h3><a href='/air/actualites/un-article'>Article</a></h3>
        <p class='fr-card__detail'>20 décembre 2026</p></div>
        <picture><source srcset='{IMAGE_URL.replace('&', '&amp;')}'><img src='/sites/default/files/air/alternative.jpg'></picture></div></main>"""
        with TemporaryDirectory() as folder, sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                page = browser.new_page()
                def route_handler(route):
                    if route.request.url == SOURCE:
                        route.fulfill(status=200, content_type="text/html", body=markup)
                    elif route.request.url == IMAGE_URL:
                        route.fulfill(status=200, content_type="image/jpeg", body=example_image())
                    else:
                        route.abort()
                page.route("**/*", route_handler)
                responses = {}
                page.on("response", lambda response: responses.__setitem__(response.url, response))
                page.goto(SOURCE, wait_until="domcontentloaded")
                rows = extract_listing(page.content())
                collect_thumbnails(page, rows, responses, Path(folder))
                self.assertEqual(rows[0]["hosted_image"], thumbnail_name(IMAGE_URL))
                self.assertTrue(valid_thumbnail(Path(folder) / rows[0]["hosted_image"]))
            finally:
                browser.close()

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
