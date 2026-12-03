"""Team-name cleanup so the same club from two sources becomes one team."""
import hashlib
import re
import unicodedata

# Add spellings here when two sources disagree. Keys and values are compared after normalising.
ALIASES = {
    "cote divoire": "ivory coast",
    "dr congo": "congo dr",
    "democratic republic of congo": "congo dr",
    "congo drc": "congo dr",
    "cape verde islands": "cape verde",
    "cabo verde": "cape verde",
    "kaizer chiefs fc": "kaizer chiefs",
    "orlando pirates fc": "orlando pirates",
    "mamelodi sundowns fc": "mamelodi sundowns",
    "al ahly sc": "al ahly",
    "zamalek sc": "zamalek",
    "wydad ac": "wydad casablanca",
    "raja ca": "raja casablanca",
    "esperance sportive de tunis": "esperance tunis",
    "es tunis": "esperance tunis",
}

_SUFFIX = re.compile(r"\b(fc|sc|cf|ac)\b")


def normalise(name: str) -> str:
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"['’`]", "", s)
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    if s in ALIASES:
        return ALIASES[s]
    stripped = re.sub(r"\s+", " ", _SUFFIX.sub("", s)).strip()
    return ALIASES.get(stripped, stripped or s)


def match_id(competition: str, date: str, home: str, away: str) -> str:
    key = f"{competition}|{date}|{normalise(home)}|{normalise(away)}"
    return hashlib.sha1(key.encode()).hexdigest()[:16]
