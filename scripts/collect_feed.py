#!/usr/bin/env python3
import json
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

SOURCES = [
    {
        "name": "Reddit OSM",
        "url": "https://www.reddit.com/r/onlinesoccermanager/.rss"
    },
    {
        "name": "OSM Guide",
        "url": "https://osmguides.com/feed/"
    }
]

items = []
errors = []
seen = set()

def collect(source):
    request = urllib.request.Request(
        source["url"],
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; OSMTacticsLab/1.0)",
            "Accept": "application/rss+xml, application/atom+xml, application/xml"
        }
    )

    with urllib.request.urlopen(request, timeout=20) as response:
        root = ET.fromstring(response.read())

    entries = root.findall(".//{http://www.w3.org/2005/Atom}entry")
    if not entries:
        entries = root.findall(".//item")

    for entry in entries[:30]:
        title = entry.findtext(
            "{http://www.w3.org/2005/Atom}title"
        ) or entry.findtext("title") or ""

        link_element = entry.find(
            "{http://www.w3.org/2005/Atom}link"
        )
        link = (
            link_element.attrib.get("href", "")
            if link_element is not None
            else entry.findtext("link", "")
        )

        published = (
            entry.findtext("{http://www.w3.org/2005/Atom}updated")
            or entry.findtext("pubDate")
            or ""
        )

        if title and link and link not in seen:
            seen.add(link)
            items.append({
                "title": title,
                "published": published,
                "link": link,
                "source": source["name"],
                "verified": False
            })

for source in SOURCES:
    try:
        collect(source)
    except urllib.error.HTTPError as error:
        errors.append(f"{source['name']}: HTTP {error.code}")
    except Exception as error:
        errors.append(f"{source['name']}: {type(error).__name__}")

if items:
    status = f"{len(items)} publication(s) récupérée(s)"
elif errors:
    status = "Échec des sources : " + " ; ".join(errors)
else:
    status = "Aucune publication disponible"

Path("data").mkdir(exist_ok=True)

payload = {
    "generated_at": datetime.now(timezone.utc).isoformat(),
    "sources_status": status,
    "sources_checked": len(SOURCES),
    "items_count": len(items),
    "items": items,
    "errors": errors,
    "notice": "Informations communautaires non vérifiées. Ne constituent pas des tactiques validées."
}

Path("data/tactics-feed.json").write_text(
    json.dumps(payload, ensure_ascii=False, indent=2),
    encoding="utf-8"
)

print(status)
print(f"Publications récupérées : {len(items)}")

### Après avoir remplacé le code

1. Appuie sur **Commit changes**.
2. Retourne dans **Actions**.
3. Lance **Run workflow**.
4. Attends que les deux étapes soient vertes.
5. Ouvre `data/tactics-feed.json`.

**Attention :** les adresses RSS proposées doivent encore être testées. Une exécution verte ne garantit pas que les sources ont fourni des publications.

Envoie-moi ensuite le nouveau contenu de `tactics-feed.json` et nous vérifierons la collecte.
