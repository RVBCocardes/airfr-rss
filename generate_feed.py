"""Génération d'un flux RSS non officiel à partir de la page publique Air."""
import argparse
from datetime import datetime, timezone
from email.utils import format_datetime, parsedate_to_datetime
from pathlib import Path
import re
import unicodedata
from urllib.parse import urljoin, urlsplit, urlunsplit
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo
from lxml import html

SOURCE = "https://www.defense.gouv.fr/air/actualites"
SELECTOR = '#main-content h3 a[href^="/air/actualites/"]'
ATOM = "http://www.w3.org/2005/Atom"
ET.register_namespace("atom", ATOM)
MONTHS = "janvier fevrier mars avril mai juin juillet aout septembre octobre novembre decembre".split()
LIMIT = 100
def class_match(name):
    return f"contains(concat(' ', normalize-space(@class), ' '), ' {name} ')"

def extract_listing(markup):
    tree = html.fromstring(markup)
    links = tree.xpath('//*[@id="main-content"]//h3/a[starts-with(@href, "/air/actualites/")]')
    rows = []
    for link in links:
        cards = link.xpath(f"ancestor::*[{class_match('fr-card__content')}][1]")
        if not cards:
            raise ValueError(f"Carte absente : {link.get('href')}")
        card = cards[0]
        dates = card.xpath(f".//*[{class_match('fr-card__detail')}]")
        descriptions = card.xpath(f".//*[{class_match('fr-card__desc')}]")
        if not dates:
            raise ValueError(f"Date absente : {link.get('href')}")
        rows.append({"title": link.text_content(), "link": link.get("href"),
                     "description": descriptions[0].text_content() if descriptions else "",
                     "date": dates[0].text_content()})
    if not rows:
        raise ValueError("Aucune actualité Air détectée.")
    return rows

def publication_date(value):
    clean = unicodedata.normalize("NFKD", value.lower())
    clean = "".join(c for c in clean if not unicodedata.combining(c))
    match = re.search(r"\b(\d{1,2})\s+([a-z]+)\s+(\d{4})\b", clean)
    if not match:
        raise ValueError(f"Date de publication non reconnue : {value!r}")
    day, month, year = match.groups()
    stamp = datetime(int(year), MONTHS.index(month) + 1, int(day), tzinfo=ZoneInfo("Europe/Paris"))
    return format_datetime(stamp.astimezone(timezone.utc), usegmt=True)

def canonical(value):
    url = urlsplit(urljoin(SOURCE, value))
    if (url.scheme, url.netloc) != ("https", "www.defense.gouv.fr") or not url.path.startswith("/air/actualites/") or url.path.rstrip("/") == "/air/actualites":
        raise ValueError(f"Lien d'article inattendu : {value}")
    slug = url.path.removeprefix("/air/actualites/").rstrip("/")
    if not slug or "/" in slug:
        raise ValueError(f"Sous-rubrique inattendue : {value}")
    return urlunsplit((url.scheme, url.netloc, url.path.rstrip("/"), "", ""))

def extract_rows(rows):
    if not rows:
        raise ValueError("Aucun article : conserver le RSS précédent.")
    result = {}
    for row in rows:
        title = " ".join(row["title"].split())
        if not title:
            raise ValueError("Titre manquant")
        link = canonical(row["link"])
        item = {"title": title, "link": link, "guid": link,
                "description": " ".join(row["description"].split()),
                "pubDate": publication_date(row["date"])}
        result[link] = item
    return list(result.values())

def fetch_rows(pages=2):
    from playwright.sync_api import sync_playwright
    from time import sleep
    rows = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page()
            for index in range(pages):
                url = SOURCE if index == 0 else f"{SOURCE}?page={index}"
                print(f"CHROMIUM {url}", flush=True)
                response = page.goto(url, wait_until="domcontentloaded", timeout=45000)
                if response is None or response.status >= 400:
                    raise RuntimeError(f"Accès refusé ou indisponible : {response.status if response else 'sans réponse'}. Collecte arrêtée.")
                # Navigation standard uniquement ; pas de contournement ni de CAPTCHA.
                page.locator(SELECTOR).first.wait_for(state="attached", timeout=20000)
                final, expected = urlsplit(page.url), urlsplit(url)
                if (final.scheme, final.netloc, final.path.rstrip("/"), final.query) != (expected.scheme, expected.netloc, expected.path.rstrip("/"), expected.query):
                    raise RuntimeError(f"URL finale inattendue : {page.url}. Collecte arrêtée.")
                result = extract_listing(page.content())
                extract_rows(result)  # Valider chaque page avant de continuer.
                print(f"Page {index + 1} : {len(result)} liens valides", flush=True)
                rows.extend(result)
                if index + 1 < pages:
                    sleep(2)
        finally:
            browser.close()
    return rows

def existing(path):
    if not path.exists():
        return []
    root = ET.parse(path).getroot()
    return [{field: item.findtext(field, default="") for field in
             ("title", "link", "guid", "description", "pubDate")}
            for item in root.findall("./channel/item")]

def merge(previous, current):
    by_guid = {item["guid"]: item for item in previous}
    by_guid.update({item["guid"]: item for item in current})
    return sorted(by_guid.values(), key=lambda item: (parsedate_to_datetime(item["pubDate"]), item["guid"]), reverse=True)[:LIMIT]

def make_rss(items, feed_url):
    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")
    for tag, value in {
        "title": "Armée de l’Air et de l’Espace — Actualités",
        "link": SOURCE,
        "description": "Flux non officiel : titres, dates et résumés publics du ministère des Armées et des Anciens combattants.",
        "language": "fr-FR",
        "ttl": "60",
        "lastBuildDate": format_datetime(datetime.now(timezone.utc), usegmt=True),
    }.items():
        ET.SubElement(channel, tag).text = value
    if feed_url:
        ET.SubElement(channel, f"{{{ATOM}}}link", {"href": feed_url, "rel": "self", "type": "application/rss+xml"})
    for record in items:
        item = ET.SubElement(channel, "item")
        for field in ("title", "link", "guid", "description", "pubDate"):
            attrs = {"isPermaLink": "true"} if field == "guid" else {}
            ET.SubElement(item, field, attrs).text = record[field]
    ET.indent(rss, space="  ")
    return ET.tostring(rss, encoding="utf-8", xml_declaration=True)

def update(path, rows, feed_url):
    current = extract_rows(rows)
    previous = existing(path)
    items = merge(previous, current)
    old_url = None
    if path.exists():
        old_link = ET.parse(path).getroot().find(f"./channel/{{{ATOM}}}link")
        old_url = old_link.get("href") if old_link is not None else None
    if path.exists() and previous == items and old_url == (feed_url or None):
        return False
    data = make_rss(items, feed_url)
    root = ET.fromstring(data)
    if len(root.findall("./channel/item")) != len(items):
        raise RuntimeError("Contrôle XML échoué")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    return True

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--feed-url", default="")
    parser.add_argument("--output", type=Path, default=Path("feed.xml"))
    parser.add_argument("--pages", type=int, choices=range(1,4), default=2)
    args = parser.parse_args()
    rows = fetch_rows(args.pages)
    changed = update(args.output, rows, args.feed_url)
    print(f"{len(extract_rows(rows))} articles distincts détectés ; {len(existing(args.output))} dans le RSS ; {'RSS mis à jour' if changed else 'RSS inchangé'}.")

if __name__ == "__main__":
    main()
