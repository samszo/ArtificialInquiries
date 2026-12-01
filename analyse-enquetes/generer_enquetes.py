#!/usr/bin/env python3
"""Instantané des enquêtes (artinq:Enquete) de la base Omeka S Artificial Inquiries.

L'API Omeka S n'envoie pas d'en-têtes CORS : la page index.html ne peut pas l'interroger
directement. Ce script parcourt les enquêtes et les ressources qui leur sont rattachées,
puis écrit enquetes.json à côté de lui.

    python3 generer_enquetes.py
"""
import json
import sys
import time
import urllib.request
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

API = "https://humanum-p8.fr/omk_artificialinquiries/api"
ENQUETE_CLASS_ID = 173
MAX_DEPTH = 3
# Ressources partagées entre toutes les enquêtes : on les lit, mais on ne suit pas leurs liens
# (sinon une seule « Exercice 1 » ou « Question » ramènerait toute la base).
NO_EXPAND = {"artinq:Exercice", "artinq:Question", "artinq:Participant", "artinq:Enquete",
             "artinq:LLM", "artinq:Role", "artinq:CategorieTache", "artinq:Critere",
             "artinq:NiveauPerformance", "artinq:Emotion", "artinq:TypeImpact", "artinq:Dimension"}
# Liens qu'on garde dans les valeurs sans aller lire la ressource (les traits d'un dessin
# ne sont que des coordonnées de points).
SKIP_PROPS = {"artinq:aPourTrait"}
OUT = Path(__file__).with_name("enquetes.json")


def get(url):
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "artinq-analyse"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if attempt == 2:
                raise
        except Exception:
            if attempt == 2:
                raise
        time.sleep(1 + attempt)


def page_all(path):
    out, page = [], 1
    while True:
        sep = "&" if "?" in path else "?"
        batch = get(f"{API}/{path}{sep}per_page=100&page={page}") or []
        out += batch
        if len(batch) < 100:
            return out
        page += 1


def cls(item):
    types = item.get("@type", [])
    if isinstance(types, str):
        types = [types]
    types = [t for t in types if t not in ("o:Item", "o:Media", "o:ItemSet")]
    return types[0] if types else None


def compact(item):
    """Garde ce qui sert à l'analyse : métadonnées, valeurs littérales, liens."""
    values = {}
    for k, vs in item.items():
        if ":" not in k or k.startswith("o:") or not isinstance(vs, list):
            continue
        out = []
        for v in vs:
            if not isinstance(v, dict) or "property_id" not in v:
                continue
            if v.get("value_resource_id"):
                out.append({"r": v["value_resource_id"], "t": v.get("display_title"),
                            **({"th": v["thumbnail_url"]} if v.get("thumbnail_url") else {})})
            elif v.get("@id"):
                out.append({"u": v["@id"], "t": v.get("o:label")})
            else:
                out.append({"v": v.get("@value")})
        if out:
            values[k] = out
    reverse = {k: [int(r["@id"].rstrip("/").split("/")[-1]) for r in rs]
               for k, rs in (item.get("@reverse") or {}).items()}
    media = item.get("o:media") or []
    return {
        "id": item["o:id"], "class": cls(item), "title": item.get("o:title"),
        "owner": (item.get("o:owner") or {}).get("o:id"),
        "template": (item.get("o:resource_template") or {}).get("o:id"),
        "created": (item.get("o:created") or {}).get("@value"),
        "modified": (item.get("o:modified") or {}).get("@value"),
        "public": item.get("o:is_public"),
        "media": len(media),
        "thumb": (item.get("thumbnail_display_urls") or {}).get("square"),
        "values": values, "reverse": reverse,
    }


def main():
    enquetes = page_all(f"items?resource_class_id={ENQUETE_CLASS_ID}")
    print(f"{len(enquetes)} enquêtes", file=sys.stderr)
    nodes = {}
    queue = deque()
    for e in enquetes:
        nodes[e["o:id"]] = compact(e)
        queue.append((e["o:id"], 0))

    while queue:
        nid, depth = queue.popleft()
        n = nodes[nid]
        if depth >= MAX_DEPTH or (depth > 0 and n["class"] in NO_EXPAND):
            continue
        linked = [v["r"] for k, vs in n["values"].items() if k not in SKIP_PROPS for v in vs if "r" in v]
        linked += [r for rs in n["reverse"].values() for r in rs]
        for rid in linked:
            if rid in nodes:
                continue
            it = get(f"{API}/items/{rid}")
            if not it:
                it = get(f"{API}/resources/{rid}")
            if not it or "o:id" not in it:
                continue
            nodes[rid] = compact(it)
            queue.append((rid, depth + 1))
        print(f"\r{len(nodes)} ressources lues", end="", file=sys.stderr)
    print(file=sys.stderr)

    data = {
        "generated": datetime.now(timezone.utc).isoformat(),
        "api": API,
        "enquetes": [e["o:id"] for e in enquetes],
        "nodes": nodes,
    }
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Écrit {OUT} ({OUT.stat().st_size // 1024} Ko)", file=sys.stderr)


if __name__ == "__main__":
    main()
