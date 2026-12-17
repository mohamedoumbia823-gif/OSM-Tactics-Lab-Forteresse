#!/usr/bin/env python3
import json
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

url = "https://www.reddit.com/r/onlinesoccermanager/.rss"
items = []
status = "Aucune donnée disponible"

try:
    req = urllib.request.Request(
        url, headers={"User-Agent": "OSM-Tactics-Lab/1.0"}
    )
    with urllib.request.urlopen(req, timeout=20) as response:
        root = ET.fromstring(response.read())

    ns = {"atom": "http://www.w3.org/2005/Atom"}
    for entry in root.findall("atom:entry", ns)[:30]:
        title = entry.findtext("atom:title", default="", namespaces=ns)
        link_el = entry.find("atom:link", ns)
        link = link_el.attrib.get("href", "") if link_el is not None else ""
        published = entry.findtext(
            "atom:updated", default="", namespaces=ns
        )
        if title and link:
            items.append({
                "title": title,
                "published": published,
                "link": link,
                "source": "Reddit r/onlinesoccermanager"
            })
    status = f"{len(items)} publication(s) récupérée(s)"
except Exception as exc:
    status = f"Erreur de collecte : {type(exc).__name__}"

Path("data").mkdir(exist_ok=True)
payload = {
    "generated_at": datetime.now(timezone.utc).isoformat(),
    "sources_status": status,
    "items": items,
    "notice": "Veille communautaire, tactiques non vérifiées."
}
Path("data/tactics-feed.json").write_text(
    json.dumps(payload, ensure_ascii=False, indent=2),
    encoding="utf-8"
)
