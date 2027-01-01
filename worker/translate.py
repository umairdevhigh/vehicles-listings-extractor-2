"""Translate non-English listing text to English.

Gemini has priority (if GEMINI_API_KEY is set); several vehicles go in one request. Whatever Gemini
cannot do is translated by the tool's own model (offline_translate.py). run.log names the engine.
"""
import json
import logging
import os
import re
import time

import requests
from bs4 import BeautifulSoup

from . import offline_translate
from .constants import NOT_AVAILABLE

# Thai, CJK, kana, Korean, Cyrillic, Arabic
FOREIGN = re.compile(r"[\u0e00-\u0e7f\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af\u0400-\u04ff\u0600-\u06ff]")
TEXT_COLUMNS = ("title", "meta_title", "meta_description", "features", "model_code", "colour", "body_type", "model")
BATCH_CHARS = 12000
_cache = {}
GEMINI, OWN = "Gemini", "tool's own translator"
_engine = {}  # source text -> which of the two translated it
_gemini_refused = False
_own_broken = False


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


def _gemini(todo, key):
    global _gemini_refused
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
            for source, result in zip(batch, _gemini_batch(batch, key)):
                if result.strip() and not needs_translation(result):
                    _cache[source], _engine[source] = result, GEMINI
        except Exception as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            _gemini_refused = status in (400, 401, 403)  # the key or project; retrying cannot help
            logging.warning("Gemini translation failed: %s", str(exc).replace(key, "***")[:350])


def _own(todo):
    global _own_broken
    if _own_broken or not todo:
        return
    logging.info("Using the tool's own translator for %s texts", len(todo))
    try:
        for source, result in zip(todo, offline_translate.translate(todo)):
            if result.strip():
                _cache[source], _engine[source] = result, OWN
    except Exception as exc:
        _own_broken = True
        logging.error("Tool's own translator failed: %s: %s", type(exc).__name__, str(exc)[:300])


def _translate(texts):
    """Fill the cache: Gemini first, the tool's own translator for whatever Gemini did not do."""
    todo = [t for t in dict.fromkeys(texts) if t not in _cache]
    if not todo:
        return
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        logging.warning("GEMINI_API_KEY is not set, so Gemini is not used")
    elif not _gemini_refused:
        _gemini(todo, key)
    _own([t for t in todo if t not in _cache])
    counts = [sum(_engine.get(t) == name for t in todo) for name in (GEMINI, OWN)]
    logging.info("Translation: %s texts | Gemini %s | tool's own translator %s | not translated %s",
                 len(todo), counts[0], counts[1], len(todo) - sum(counts))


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
        used = set()
        for column in TEXT_COLUMNS:
            if needs_translation(row.get(column)):
                used.add(_engine.get(row[column]))
                row[column] = _cache.get(row[column], row[column])
        if needs_translation(row.get("description")):
            soup, nodes = _nodes(row["description"])
            for node in nodes:
                used.add(_engine.get(_clean_node(node)))
                node.replace_with(_cache.get(_clean_node(node), str(node)))
            row["description"] = str(soup)
        if used - {None}:
            logging.info("Translated by %s | %s", " + ".join(sorted(used - {None})), row.get("source_url"))
        left = [c for c in TEXT_COLUMNS + ("description",) if needs_translation(row.get(c))]
        if left:
            logging.warning("Not translated: %s | %s", ",".join(left), row.get("source_url"))
