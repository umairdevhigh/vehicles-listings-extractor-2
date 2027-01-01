"""Translate non-English listing text to English.

Several vehicles are sent to Gemini in one request (if GEMINI_API_KEY is set), which needs very few
requests. Google Translate (free, no key) is the fallback; it often refuses shared cloud servers.
"""
import json
import logging
import os
import re
import time

import requests
from bs4 import BeautifulSoup

from .constants import NOT_AVAILABLE

# Thai, CJK, kana, Korean, Cyrillic, Arabic
FOREIGN = re.compile(r"[\u0e00-\u0e7f\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af\u0400-\u04ff\u0600-\u06ff]")
TEXT_COLUMNS = ("title", "meta_title", "meta_description", "features", "model_code", "colour", "body_type", "model")
BATCH_CHARS = 12000
_cache = {}
_google_failures = 0
_gemini_refused = False


def needs_translation(text):
    return bool(text) and text != NOT_AVAILABLE and bool(FOREIGN.search(str(text)))


def _gemini_batch(texts, key):
    """Translate a list of strings in one request; returns a list of the same length."""
    model = os.getenv("GEMINI_MODEL", "gemini-flash-latest")
    prompt = ("Translate every string in this JSON array to English. Keep numbers and model names. "
              "Reply with only a JSON array of the same length, in the same order.\n"
              + json.dumps(texts, ensure_ascii=False))
    for attempt in range(3):
        response = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            headers={"x-goog-api-key": key},
            json={"contents": [{"parts": [{"text": prompt}]}],
                  "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"}},
            timeout=180,
        )
        if response.status_code in (429, 503) and attempt < 2:
            time.sleep(30)  # per-minute quota
            continue
        if not response.ok:
            try:
                reason = response.json()["error"]["message"]
            except Exception:
                reason = response.text
            raise requests.HTTPError(f"{response.status_code}: {reason[:300]}", response=response)
        out = json.loads(response.json()["candidates"][0]["content"]["parts"][0]["text"])
        if len(out) != len(texts):
            raise ValueError("wrong number of translations")
        return [str(x) for x in out]


def _google(text):
    from deep_translator import GoogleTranslator
    return GoogleTranslator(source="auto", target="en").translate(text[:4900])


def _translate(texts):
    """Fill the cache for the given strings."""
    global _google_failures, _gemini_refused
    todo = [t for t in dict.fromkeys(texts) if t not in _cache]
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if key and not _gemini_refused:
        batches, size = [[]], 0
        for text in todo:
            if batches[-1] and size + len(text) > BATCH_CHARS:
                batches.append([])
                size = 0
            batches[-1].append(text)
            size += len(text)
        for batch in filter(None, batches):
            if _gemini_refused:
                break
            try:
                _cache.update(zip(batch, _gemini_batch(batch, key)))
            except Exception as exc:
                status = getattr(getattr(exc, "response", None), "status_code", None)
                _gemini_refused = status in (400, 401, 403)  # the key or project; retrying cannot help
                logging.warning("Gemini translation failed: %s", str(exc).replace(key, "***")[:350])
    for text in todo:
        if text in _cache or _google_failures >= 3:  # stop asking once Google is refusing us
            continue
        try:
            time.sleep(0.3)
            result = _google(text)
            if result:
                _cache[text] = result
            _google_failures = 0
        except Exception as exc:
            _google_failures += 1
            logging.warning("Google translation failed: %s", str(exc)[:120])


def _nodes(html):
    soup = BeautifulSoup(html, "html.parser")
    return soup, [n for n in soup.find_all(string=True) if needs_translation(str(n))]


def _clean_node(node):
    return re.sub(r"\s+", " ", str(node)).strip()


def translate_rows(rows):
    """Translate the text columns of the rows in place, keeping description HTML."""
    texts = []
    for row in rows:
        texts += [row[c] for c in TEXT_COLUMNS if needs_translation(row.get(c))]
        if needs_translation(row.get("description")):
            texts += [_clean_node(n) for n in _nodes(row["description"])[1]]
    if not texts:
        return
    _translate(texts)
    for row in rows:
        for column in TEXT_COLUMNS:
            if needs_translation(row.get(column)):
                row[column] = _cache.get(row[column], row[column])
        if needs_translation(row.get("description")):
            soup, nodes = _nodes(row["description"])
            for node in nodes:
                node.replace_with(_cache.get(_clean_node(node), str(node)))
            row["description"] = str(soup)
        left = [c for c in TEXT_COLUMNS + ("description",) if needs_translation(row.get(c))]
        if left:
            logging.warning("Not translated: %s | %s", ",".join(left), row.get("source_url"))
