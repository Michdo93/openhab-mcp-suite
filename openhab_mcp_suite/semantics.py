"""The home as people talk about it: rooms, devices, and what they measure or do."""

from __future__ import annotations

import difflib
import re

_FOLD = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "é": "e", "è": "e", "à": "a"})
# What people say -> semantic tags and item types that mean it
_WORDS = {
    "licht": "light", "lampe": "light", "leuchte": "light", "lights": "light", "lamp": "light",
    "temperatur": "temperature", "warm": "temperature", "kalt": "temperature",
    "heizung": "heating", "thermostat": "heating", "rollladen": "blinds", "rolladen": "blinds",
    "rollo": "blinds", "jalousie": "blinds", "shutter": "blinds", "fenster": "window",
    "tuer": "door", "schloss": "lock", "feuchte": "humidity", "luftfeuchtigkeit": "humidity",
    "batterie": "battery", "akku": "battery", "strom": "power", "leistung": "power",
    "energie": "energy", "bewegung": "motion", "steckdose": "outlet", "plug": "outlet",
    "kueche": "kitchen", "wohnzimmer": "livingroom", "schlafzimmer": "bedroom", "bad": "bathroom",
    "flur": "corridor", "keller": "cellar", "garten": "garden", "buero": "office",
}  # fmt: skip


def fold(text: str) -> str:
    """Lower case, umlauts written out, CamelCase and separators split: "KücheLicht" -> "kueche licht"."""
    text = re.sub(r"(?<=[a-zäöüß0-9])(?=[A-ZÄÖÜ])", " ", text or "")
    text = text.lower().translate(_FOLD)
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def semantic(item: dict) -> str:
    """Location_Indoor_Room_Kitchen, Equipment_Lightbulb, Point_Control_Switch or ''."""
    return str(((item.get("metadata") or {}).get("semantics") or {}).get("value", ""))


def relation(item: dict, key: str) -> str | None:
    config = ((item.get("metadata") or {}).get("semantics") or {}).get("config") or {}
    return config.get(key)


class Home:
    """Read-only view of the item list with the relations of the semantic model resolved."""

    def __init__(self, items: dict[str, dict], hidden=()):
        import fnmatch

        self.items = {n: i for n, i in items.items() if not any(fnmatch.fnmatchcase(n, h) for h in hidden)}
        self.locations = [i for i in self.items.values() if semantic(i).startswith("Location")]
        self.equipment = [i for i in self.items.values() if semantic(i).startswith("Equipment")]

    def location_of(self, item: dict) -> str | None:
        """Name of the location an item is in, following point -> equipment -> location."""
        seen = set()
        while item and item["name"] not in seen:
            seen.add(item["name"])
            if semantic(item).startswith("Location"):
                return item["name"]
            place = relation(item, "hasLocation")
            if place:
                return place
            parent = relation(item, "isPointOf") or relation(item, "isPartOf")
            item = self.items.get(parent) if parent else None
        return None

    def rooms_within(self, location: str) -> set[str]:
        """The location itself and everything inside it."""
        found, queue = {location}, [location]
        while queue:
            current = queue.pop()
            for child in self.locations:
                if relation(child, "isPartOf") == current and child["name"] not in found:
                    found.add(child["name"])
                    queue.append(child["name"])
        return found

    def find_location(self, text: str) -> dict | None:
        wanted = fold(text)
        best, score = None, 0.0
        for place in self.locations:
            for name in _names(place):
                value = 1.0 if name == wanted else difflib.SequenceMatcher(None, name, wanted).ratio()
                if value > score:
                    best, score = place, value
        return best if score >= 0.75 else None

    def in_room(self, location: str) -> list[dict]:
        rooms = self.rooms_within(location)
        return [
            i for i in self.items.values() if not semantic(i).startswith("Location") and self.location_of(i) in rooms
        ]

    def search(self, query: str) -> list[tuple[float, dict]]:
        """Items ranked by how well name, label, synonyms, tags and room match all query words."""
        words = fold(query).split()
        if not words:
            return []
        hits = []
        for item in self.items.values():
            place = self.items.get(self.location_of(item) or "")
            own = " ".join(_names(item))
            around = " ".join([*_names(place), fold(semantic(place))]) if place else ""
            tags = fold(semantic(item) + " " + " ".join(item.get("tags") or []))
            total = 0.0
            for word in words:
                meaning = _WORDS.get(word, word)
                if word in own.split():
                    total += 1.0
                elif word in own or meaning in tags.replace(" ", ""):
                    total += 0.8
                elif word in around or meaning in around.replace(" ", ""):
                    total += 0.7
                elif difflib.get_close_matches(word, own.split(), n=1, cutoff=0.82):
                    total += 0.6
                else:
                    break
            else:
                # Points can be switched and read; prefer them to the group around them
                hits.append((total / len(words) + (0.1 if semantic(item).startswith("Point") else 0), item))
        hits.sort(key=lambda h: (-h[0], h[1]["name"]))
        return hits


def _names(item: dict) -> list[str]:
    synonyms = str(((item.get("metadata") or {}).get("synonyms") or {}).get("value", ""))
    names = [item["name"], re.sub(r"\[.*", "", item.get("label") or ""), *synonyms.split(",")]
    return [f for f in (fold(n) for n in names) if f]


def line(item: dict, home: Home | None = None) -> str:
    """One item in one line. Short on purpose: every character costs context."""
    label = re.sub(r"\s*\[.*", "", item.get("label") or "").replace("\n", " ")[:60]
    parts = [item["name"], item.get("type", ""), str(item.get("state", ""))[:80].replace("\n", " ")]
    if label:
        parts.append(label)
    if home:
        place = home.location_of(item)
        if place and place != item["name"]:
            parts.append(f"in {place}")
    return " | ".join(parts)
