#!/usr/bin/env python3
# OSM Tactics Lab — veille RSS + surveillance d'une page officielle
# Dépendances : Python 3 (bibliothèque standard uniquement)

import hashlib
import html
import json
import re
import time
import urllib.error
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from email.utils import parsedate_to_datetime

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
FEED_FILE = DATA_DIR / "tactics-feed.json"
STATE_FILE = DATA_DIR / "feed-state.json"

USER_AGENT = "Mozilla/5.0 (compatible; OSM-Tactics-Lab/2.0; +https://github.com/)"

# Les flux RSS/Atom sont communautaires. Ils ne prouvent pas qu'une tactique
# fonctionne et ne sont jamais marqués comme vérifiés automatiquement.
FEED_SOURCES = [
    {
        "name": "Reddit OSM",
        "url": "https://www.reddit.com/r/onlinesoccermanager/.rss",
        "type": "community",
        "reliability": "variable",
    },
    {
        "name": "OSM Guide",
        "url": "https://osmguides.com/feed/",
        "type": "community",
        "reliability": "à évaluer",
    },
]

# Page officielle de support : elle sert de référence et de témoin de changement.
# Ce n'est pas un flux d'annonces. Le script signale uniquement les changements
# de contenu entre deux exécutions.
OFFICIAL_PAGES = [
    {
        "name": "Aide officielle OSM — meilleures tactiques",
        "url": "https://support.onlinesoccermanager.com/hc/en-us/articles/4406262539537-What-are-the-best-Tactics",
        "type": "official_reference",
        "reliability": "officielle",
    },
]

MAX_ITEMS_PER_FEED = 40
REQUEST_TIMEOUT = 25
MAX_BODY_BYTES = 5_000_000

# YouTube : recherche publique via l'API officielle.
# Ajouter YOUTUBE_API_KEY dans GitHub > Settings > Secrets and variables >
# Actions > New repository secret. Sans clé, la veille continue sans YouTube.
YOUTUBE_API_URL = "https://www.googleapis.com/youtube/v3/search"
YOUTUBE_QUERIES = [
    "Online Soccer Manager OSM tactics",
    "OSM counter tactics formation",
    "Online Soccer Manager 4-2-3-1 tactics",
]
YOUTUBE_MAX_RESULTS_PER_QUERY = 10


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def local_name(tag):
    """Retire l'espace de noms XML : {namespace}title -> title."""
    return tag.rsplit("}", 1)[-1].lower()


def child_text(element, names):
    for child in list(element):
        if local_name(child.tag) in names:
            value = "".join(child.itertext()).strip()
            if value:
                return value
    return ""


def parse_date(value):
    if not value:
        return ""
    value = value.strip()
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError):
        return value


def fetch(url, accept):
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": accept,
        },
    )
    with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
        body = response.read(MAX_BODY_BYTES + 1)
        if len(body) > MAX_BODY_BYTES:
            raise ValueError("réponse trop volumineuse")
        return body


def parse_feed(source, body):
    root = ET.fromstring(body)
    entries = []

    # RSS 2.0 : channel/item
    for node in root.iter():
        if local_name(node.tag) == "item":
            title = child_text(node, {"title"})
            link = child_text(node, {"link"})
            published = (
                child_text(node, {"pubdate", "date", "published", "updated"})
            )
            if title and link:
                entries.append((title, link, parse_date(published)))

    # Atom : entry/link href
    if not entries:
        for node in root.iter():
            if local_name(node.tag) != "entry":
                continue
            title = child_text(node, {"title"})
            published = child_text(node, {"updated", "published"})
            link = ""
            for child in list(node):
                if local_name(child.tag) == "link":
                    rel = child.attrib.get("rel", "alternate")
                    href = child.attrib.get("href", "")
                    if href and rel in ("alternate", ""):
                        link = href
                        break
                    if href and not link:
                        link = href
            if title and link:
                entries.append((title, link, parse_date(published)))

    # Certains flux RSS utilisent un lien comme élément texte, d'autres un href.
    return entries[:MAX_ITEMS_PER_FEED]


class VisibleTextParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.in_title = False
        self.title = []
        self.skip_depth = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag.lower() == "title":
            self.in_title = True
        if tag.lower() in ("script", "style", "noscript", "svg"):
            self.skip_depth += 1
        if tag.lower() == "meta" and attrs.get("name", "").lower() == "description":
            self.description = attrs.get("content", "")

    def handle_endtag(self, tag):
        if tag.lower() == "title":
            self.in_title = False
        if tag.lower() in ("script", "style", "noscript", "svg") and self.skip_depth:
            self.skip_depth -= 1

    def handle_data(self, data):
        text = " ".join(data.split())
        if not text:
            return
        if self.in_title:
            self.title.append(text)
        if not self.skip_depth:
            self.parts.append(text)


def load_json(path, default):
    try:
        with path.open("r", encoding="utf-8") as file:
            return json.load(file)
    except FileNotFoundError:
        return default
    except (json.JSONDecodeError, OSError):
        # On ne détruit pas silencieusement le fichier : le défaut est utilisé
        # pour cette exécution et un message d'erreur est ajouté au rapport.
        return default


def save_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as file:
        json.dump(payload, file, ensure_ascii=False, indent=2)
    temporary.replace(path)



def collect_youtube(api_key, seen_links):
    """Recherche des vidéos OSM publiques via YouTube Data API v3."""
    collected = []
    statuses = []

    for query in YOUTUBE_QUERIES:
        params = urllib.parse.urlencode({
            "part": "snippet",
            "q": query,
            "type": "video",
            "order": "date",
            "publishedAfter": "2025-01-01T00:00:00Z",
            "maxResults": YOUTUBE_MAX_RESULTS_PER_QUERY,
            "relevanceLanguage": "en",
            "key": api_key,
        })
        url = f"{YOUTUBE_API_URL}?{params}"
        try:
            body = fetch(url, "application/json")
            data = json.loads(body.decode("utf-8"))
            results = data.get("items", [])
            added = 0

            for result in results:
                video_id = (result.get("id") or {}).get("videoId")
                snippet = result.get("snippet") or {}
                title = snippet.get("title", "").strip()
                if not video_id or not title:
                    continue

                link = f"https://www.youtube.com/watch?v={video_id}"
                if link in seen_links:
                    continue
                seen_links.add(link)

                collected.append({
                    "title": html.unescape(title),
                    "published": parse_date(snippet.get("publishedAt", "")),
                    "link": link,
                    "source": "YouTube — recherche OSM",
                    "source_type": "community_video",
                    "channel": snippet.get("channelTitle", ""),
                    "reliability": "à évaluer — vidéo communautaire",
                    "verified": False,
                    "confidence": "non évaluée",
                    "status": "vidéo à examiner; vérifier date, match et paramètres",
                    "description": (snippet.get("description", "") or "")[:500],
                })
                added += 1

            statuses.append({
                "name": f"YouTube: {query}",
                "type": "community_video",
                "status": "ok",
                "entries_found": len(results),
                "new_items": added,
            })

        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError,
                ValueError, OSError, json.JSONDecodeError) as error:
            statuses.append({
                "name": f"YouTube: {query}",
                "type": "community_video",
                "status": "error",
                "error": f"{type(error).__name__}: {error}",
            })

    return collected, statuses


def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    state = load_json(STATE_FILE, {"seen_links": [], "page_hashes": {}})
    seen_links = set(state.get("seen_links", []))
    page_hashes = state.get("page_hashes", {})
    items = []
    errors = []
    source_status = []

    # 1) Flux communautaires RSS / Atom
    for source in FEED_SOURCES:
        started = time.monotonic()
        try:
            body = fetch(
                source["url"],
                "application/atom+xml, application/rss+xml, application/xml, text/xml",
            )
            entries = parse_feed(source, body)
            added = 0
            for title, link, published in entries:
                if link in seen_links:
                    continue
                seen_links.add(link)
                items.append({
                    "title": html.unescape(title),
                    "published": published,
                    "link": link,
                    "source": source["name"],
                    "source_type": source["type"],
                    "reliability": source["reliability"],
                    "verified": False,
                    "confidence": "non évaluée",
                    "status": "à examiner",
                })
                added += 1

            source_status.append({
                "name": source["name"],
                "type": source["type"],
                "status": "ok",
                "entries_found": len(entries),
                "new_items": added,
                "duration_seconds": round(time.monotonic() - started, 2),
            })
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError,
                ET.ParseError, ValueError, OSError) as error:
            message = f"{source['name']}: {type(error).__name__}: {error}"
            errors.append(message)
            source_status.append({
                "name": source["name"],
                "type": source["type"],
                "status": "error",
                "error": message,
            })
        except Exception as error:
            message = f"{source['name']}: erreur inattendue: {error}"
            errors.append(message)
            source_status.append({
                "name": source["name"],
                "type": source["type"],
                "status": "error",
                "error": message,
            })

    # 2) YouTube : activé uniquement si la clé API est configurée.
    youtube_api_key = __import__("os").environ.get("YOUTUBE_API_KEY", "").strip()
    if youtube_api_key:
        youtube_items, youtube_status = collect_youtube(youtube_api_key, seen_links)
        items.extend(youtube_items)
        source_status.extend(youtube_status)
        for result in youtube_status:
            if result.get("status") == "error":
                errors.append(f"{result['name']}: {result.get('error', 'erreur inconnue')}")
    else:
        source_status.append({
            "name": "YouTube Data API",
            "type": "community_video",
            "status": "skipped",
            "reason": "Secret GitHub YOUTUBE_API_KEY absent; aucune recherche YouTube effectuée.",
        })

    # 3) Pages officielles : première exécution = référence initiale.
    # Les exécutions suivantes signalent un changement de contenu.
    for source in OFFICIAL_PAGES:
        started = time.monotonic()
        try:
            body = fetch(source["url"], "text/html,application/xhtml+xml")
            parser = VisibleTextParser()
            parser.description = ""
            parser.feed(body.decode("utf-8", errors="replace"))
            page_text = re.sub(r"\s+", " ", " ".join(parser.parts)).strip()
            page_title = " ".join(parser.title).strip() or source["name"]
            fingerprint = hashlib.sha256(page_text.encode("utf-8")).hexdigest()
            old_fingerprint = page_hashes.get(source["url"])
            changed = old_fingerprint is not None and old_fingerprint != fingerprint

            if old_fingerprint is None:
                page_hashes[source["url"]] = fingerprint
                page_result = "baseline_created"
            elif changed:
                page_hashes[source["url"]] = fingerprint
                item_id = f"page-change:{source['url']}:{fingerprint}"
                if item_id not in seen_links:
                    seen_links.add(item_id)
                    items.append({
                        "title": f"Page officielle modifiée : {page_title}",
                        "published": now_iso(),
                        "link": source["url"],
                        "source": source["name"],
                        "source_type": source["type"],
                        "reliability": source["reliability"],
                        "verified": True,
                        "confidence": "source officielle, changement à examiner",
                        "status": "modification détectée — contenu à comparer",
                        "change_id": fingerprint,
                    })
                page_result = "content_changed"
            else:
                page_result = "unchanged"

            source_status.append({
                "name": source["name"],
                "type": source["type"],
                "status": "ok",
                "page_result": page_result,
                "duration_seconds": round(time.monotonic() - started, 2),
            })
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError,
                ValueError, OSError) as error:
            message = f"{source['name']}: {type(error).__name__}: {error}"
            errors.append(message)
            source_status.append({
                "name": source["name"],
                "type": source["type"],
                "status": "error",
                "error": message,
            })
        except Exception as error:
            message = f"{source['name']}: erreur inattendue: {error}"
            errors.append(message)
            source_status.append({
                "name": source["name"],
                "type": source["type"],
                "status": "error",
                "error": message,
            })

    # Limite la taille de l'historique des liens déjà vus.
    state = {
        "updated_at": now_iso(),
        "seen_links": list(seen_links)[-5000:],
        "page_hashes": page_hashes,
    }
    save_json(STATE_FILE, state)

    if errors and items:
        status = f"{len(items)} nouvel(le)(s) élément(s), avec erreurs sur certaines sources"
    elif errors:
        status = "Échec partiel ou total des sources"
    elif items:
        status = f"{len(items)} nouvel(le)(s) élément(s) récupéré(s)"
    else:
        status = "Aucun nouvel élément détecté"

    payload = {
        "generated_at": now_iso(),
        "status": status,
        "sources_checked": len(FEED_SOURCES) + len(OFFICIAL_PAGES) + (len(YOUTUBE_QUERIES) if youtube_api_key else 0),
        "items_count": len(items),
        "items": items,
        "source_status": source_status,
        "errors": errors,
        "notice": (
            "Les flux communautaires et vidéos YouTube sont non vérifiés. Une modification "
            "d'une page officielle signale un changement de contenu, pas "
            "nécessairement un changement du moteur de match. Aucune tactique "
            "n'est validée automatiquement."
        ),
    }
    save_json(FEED_FILE, payload)

    print(status)
    print(f"Nouveaux éléments : {len(items)}")
    print(f"Sources en erreur : {len(errors)}")
    print(f"Fichier généré : {FEED_FILE}")


if __name__ == "__main__":
    main()
