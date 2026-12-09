#!/usr/bin/env python3
"""Instantané pour le diagramme de classes du vocabulaire Omeka S « artinq ».

Lit le vocabulaire, ses classes et propriétés, les modèles de ressources (qui relient
classes et propriétés), puis les items de chaque classe pour savoir vers quelles classes
pointent réellement les propriétés de type ressource (les modèles ne le disent pas).
Écrit diagramme.json à côté de lui.

    python3 generer_diagramme.py
"""
import json
import sys
import time
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

API = "https://humanum-p8.fr/omk_artificialinquiries/api"
VOCAB_ID = 7
OUT = Path(__file__).with_name("diagramme.json")


def get(url):
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "artinq-diagramme"})
            with urllib.request.urlopen(req, timeout=60) as r:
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
        batch = get(f"{API}/{path}{sep}per_page=200&page={page}") or []
        out += batch
        if len(batch) < 200:
            return out
        page += 1


def log(msg):
    print(msg, file=sys.stderr)


def main():
    vocab = get(f"{API}/vocabularies/{VOCAB_ID}")
    classes = page_all(f"resource_classes?vocabulary_id={VOCAB_ID}")
    all_props = {p["o:id"]: p for p in page_all("properties")}
    all_vocabs = {v["o:id"]: v["o:prefix"] for v in page_all("vocabularies")}
    templates = page_all("resource_templates")
    log(f"{len(classes)} classes, {len(all_props)} propriétés (tous vocabulaires), {len(templates)} modèles")

    class_by_id = {c["o:id"]: c for c in classes}
    all_class_terms = {}  # id -> term, toutes classes (pour les cibles hors vocabulaire)
    for c in page_all("resource_classes"):
        all_class_terms[c["o:id"]] = c["o:term"]

    def pterm(pid):
        p = all_props.get(pid)
        return p["o:term"] if p else f"?:{pid}"

    # --- Modèles → (classe, propriété)
    usage = defaultdict(lambda: defaultdict(lambda: {"templates": [], "required": 0, "dataTypes": Counter(), "altLabels": Counter()}))
    class_templates = defaultdict(list)
    orphan_templates = []
    for t in templates:
        cid = (t.get("o:resource_class") or {}).get("o:id")
        info = {"id": t["o:id"], "label": t["o:label"], "owner": (t.get("o:owner") or {}).get("o:id"),
                "props": len(t["o:resource_template_property"])}
        if cid not in class_by_id:
            info["class"] = all_class_terms.get(cid)
            orphan_templates.append(info)
            continue
        class_templates[cid].append(info)
        for rp in t["o:resource_template_property"]:
            pid = rp["o:property"]["o:id"]
            u = usage[cid][pid]
            u["templates"].append(t["o:id"])
            u["required"] += 1 if rp.get("o:is_required") else 0
            for d in rp.get("o:data_type") or []:
                u["dataTypes"][d] += 1
            if rp.get("o:alternate_label"):
                u["altLabels"][rp["o:alternate_label"]] += 1

    # --- Données → cibles réellement observées
    observed = defaultdict(lambda: defaultdict(Counter))  # cid -> pid -> Counter(target class term)
    literal_seen = defaultdict(Counter)                    # cid -> Counter(pid) valeurs littérales/uri
    item_class = {}
    items_by_class = {}
    for c in classes:
        its = page_all(f"items?resource_class_id={c['o:id']}")
        items_by_class[c["o:id"]] = len(its)
        for it in its:
            item_class[it["o:id"]] = c["o:term"]
        log(f"  {c['o:term']}: {len(its)} items")
        c["_items"] = its
    pending = set()
    for c in classes:
        for it in c["_items"]:
            for vals in it.values():
                if isinstance(vals, list):
                    for v in vals:
                        if isinstance(v, dict) and v.get("value_resource_id") and v["value_resource_id"] not in item_class:
                            pending.add(v["value_resource_id"])
    for rid in sorted(pending):
        r = get(f"{API}/resources/{rid}") or get(f"{API}/items/{rid}")
        rc = (r or {}).get("o:resource_class") or {}
        item_class[rid] = all_class_terms.get(rc.get("o:id")) or "(sans classe)"
    max_per_item = defaultdict(Counter)  # cid -> pid -> plus grand nombre de valeurs sur un même item
    for c in classes:
        for it in c.pop("_items"):
            per_item = Counter()
            for vals in it.values():
                if not isinstance(vals, list):
                    continue
                for v in vals:
                    if not isinstance(v, dict) or "property_id" not in v:
                        continue
                    per_item[v["property_id"]] += 1
                    if v.get("value_resource_id"):
                        observed[c["o:id"]][v["property_id"]][item_class.get(v["value_resource_id"], "(inconnue)")] += 1
                    else:
                        literal_seen[c["o:id"]][v["property_id"]] += 1
            for pid, n in per_item.items():
                max_per_item[c["o:id"]][pid] = max(max_per_item[c["o:id"]][pid], n)

    # --- Assemblage
    out_classes = []
    used_props = set()
    for c in sorted(classes, key=lambda c: c["o:local_name"]):
        cid = c["o:id"]
        props = []
        for pid in set(usage[cid]) | set(observed[cid]) | set(literal_seen[cid]):
            p = all_props.get(pid, {})
            u = usage[cid].get(pid)
            dts = dict(u["dataTypes"]) if u else {}
            targets = dict(observed[cid].get(pid, {}))
            is_rel = bool(targets) or any(d.startswith("resource") for d in dts)
            used_props.add(pid)
            props.append({
                "term": pterm(pid), "label": p.get("o:label"), "comment": p.get("o:comment"),
                "vocab": all_vocabs.get((p.get("o:vocabulary") or {}).get("o:id")),
                "templates": u["templates"] if u else [],
                "required": u["required"] if u else 0,
                "dataTypes": dts,
                "altLabels": [a for a, _ in u["altLabels"].most_common(3)] if u else [],
                "kind": "relation" if is_rel else "attribute",
                "targets": targets,
                "literalValues": literal_seen[cid].get(pid, 0),
                "maxPerItem": max_per_item[cid].get(pid, 0),
                "inTemplate": bool(u),
            })
        props.sort(key=lambda x: (-len(x["templates"]), x["term"]))
        out_classes.append({
            "id": cid, "term": c["o:term"], "local": c["o:local_name"], "label": c["o:label"],
            "comment": c.get("o:comment"), "items": items_by_class[cid],
            "templates": class_templates[cid], "props": props,
        })

    vocab_props = [p for p in all_props.values() if (p.get("o:vocabulary") or {}).get("o:id") == VOCAB_ID]
    data = {
        "generated": datetime.now(timezone.utc).isoformat(),
        "api": API,
        "vocab": {"id": VOCAB_ID, "prefix": vocab["o:prefix"], "label": vocab["o:label"],
                  "namespace": vocab["o:namespace_uri"], "classes": len(classes), "properties": len(vocab_props)},
        "templatesTotal": len(templates),
        "classes": out_classes,
        "unusedProperties": sorted(({"term": p["o:term"], "label": p["o:label"], "comment": p.get("o:comment")}
                                    for p in vocab_props if p["o:id"] not in used_props), key=lambda x: x["term"]),
        "orphanTemplates": orphan_templates,
    }
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"Écrit {OUT} ({OUT.stat().st_size // 1024} Ko)")


if __name__ == "__main__":
    main()
