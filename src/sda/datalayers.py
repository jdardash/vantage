"""The globe's data layer catalog, read on the server.

The catalog lives in ``templates/static/js/datalayers.js`` as strict JSON between
the ``/* CATALOG-JSON-BEGIN */`` and ``/* CATALOG-JSON-END */`` markers, so the
browser module and this one share a single list. The assistant's
``find_layers(query)`` tool searches it here and its ``set_layer(id, on)`` action
checks ids with :func:`get_layer` before the panel switches a layer on with
``SDADataLayers.setLayer``.

Search follows the browser's rules exactly: the query is folded (lower case,
accents dropped, punctuation to spaces), every word must appear in the layer's
name, group, region or tags, and hits are ranked by how the name matches
(exact, prefix, word start, anywhere, tags only), then by catalog order.

Metadata only: nothing here fetches a tile or touches the network.
"""

from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any

JS_PATH = Path(__file__).resolve().parent / "templates" / "static" / "js" / "datalayers.js"
BEGIN = "/* CATALOG-JSON-BEGIN */"
END = "/* CATALOG-JSON-END */"

_NON_ALNUM = re.compile(r"[^0-9a-z]+")


def fold(text: object) -> str:
    """Lower case, accents dropped, every run of other characters one space."""
    if not isinstance(text, str):
        return ""
    s = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return _NON_ALNUM.sub(" ", s.lower()).strip()


def _parse(source: str) -> tuple[dict[str, Any], ...]:
    start = source.index(BEGIN) + len(BEGIN)
    stop = source.index(END, start)
    body = source[start:stop].strip()
    body = re.sub(r"^var\s+CATALOG\s*=\s*", "", body).rstrip().rstrip(";")
    data = json.loads(body)
    if not isinstance(data, list):
        raise ValueError("data layer catalog is not a list")
    return tuple(data)


@lru_cache(maxsize=1)
def catalog() -> tuple[dict[str, Any], ...]:
    """Every catalog entry, in panel order (read once from datalayers.js)."""
    return _parse(JS_PATH.read_text(encoding="utf-8"))


def layer_ids() -> list[str]:
    return [str(e["id"]) for e in catalog()]


def get_layer(layer_id: str) -> dict[str, Any] | None:
    """A copy of one entry, or None for an id the catalog does not have."""
    for e in catalog():
        if e["id"] == layer_id:
            copy: dict[str, Any] = json.loads(json.dumps(e))
            return copy
    return None


def _name_tier(entry: dict[str, Any], q: str) -> int:
    name = fold(entry["name"])
    if name == q:
        return 0
    if name.startswith(q):
        return 1
    if " " + q in name:
        return 2
    if q in name:
        return 3
    return 4


def search(query: str, limit: int | None = None) -> list[str]:
    """Ids of the layers matching every word of ``query``, best first."""
    q = fold(query)
    if not q:
        return []
    words = q.split(" ")
    hits: list[tuple[int, int, str]] = []
    for i, e in enumerate(catalog()):
        hay = " " + fold(" ".join([e["name"], e["group"], e["region"], " ".join(e["tags"])])) + " "
        if all(w in hay for w in words):
            hits.append((_name_tier(e, q), i, str(e["id"])))
    hits.sort()
    ids = [h[2] for h in hits]
    return ids[:limit] if limit is not None and limit >= 0 else ids


def find_layers(query: str, limit: int = 10) -> list[dict[str, Any]]:
    """Compact records for the assistant: what each matching layer is and where it is from."""
    out = []
    for layer_id in search(query, limit):
        e = get_layer(layer_id)
        if e is None:
            continue
        out.append({
            "id": e["id"],
            "name": e["name"],
            "group": e["group"],
            "region": e["region"],
            "date": e.get("date", ""),
            "about": e.get("about", ""),
            "credit": e["credit"],
        })
    return out
