"""Resolve an ElevenLabs voice id from its name at runtime. The id is never written to disk."""
import json
import os
import pathlib
import urllib.parse
import urllib.request

KEY_FILE = "~/kdesk-analytics/elevenlabs-api-key.txt"
API = "https://api.elevenlabs.io/v2/voices"


def _key():
    k = (os.environ.get("ELEVENLABS_API_KEY") or "").strip()
    if k:
        return k
    try:
        return pathlib.Path(KEY_FILE).expanduser().read_text(encoding="utf-8").strip()
    except OSError:
        raise LookupError("no ElevenLabs key: set ELEVENLABS_API_KEY or put it in " + KEY_FILE)


def _http_fetch(url, key):
    req = urllib.request.Request(url, headers={"xi-api-key": key, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def voice_id(name, fetch=None):
    """Exact-name lookup; LookupError on zero or several matches. fetch(url, key) -> dict."""
    url = f"{API}?{urllib.parse.urlencode({'search': name})}"
    data = (fetch or _http_fetch)(url, _key())
    hits = [v for v in (data.get("voices") or []) if v.get("name") == name]
    if not hits:
        raise LookupError(f"no ElevenLabs voice named {name!r}")
    if len(hits) > 1:
        raise LookupError(f"{len(hits)} ElevenLabs voices named {name!r}; expected exactly one")
    return hits[0]["voice_id"]
