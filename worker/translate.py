"""Translate non-English listing text to English (free service, Gemini as fallback)."""
import logging
import os
import re

import requests
from bs4 import BeautifulSoup

from .constants import NOT_AVAILABLE

# Thai, CJK, kana, Korean, Cyrillic, Arabic
FOREIGN = re.compile(r"[\u0e00-\u0e7f\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af\u0400-\u04ff\u0600-\u06ff]")
TEXT_COLUMNS = ("title", "meta_title", "meta_description", "features", "model_code", "colour", "body_type", "model")
_cache = {}


def needs_translation(text):
    return bool(text) and text != NOT_AVAILABLE and bool(FOREIGN.search(str(text)))


def _google(text):
    from deep_translator import GoogleTranslator
    return GoogleTranslator(source="auto", target="en").translate(text)


def _gemini(text):
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        return None
    response = requests.post(
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent",
        headers={"x-goog-api-key": key},
        json={"contents": [{"parts": [{"text": "Translate to English. Reply with the translation only, "
                                               "keep numbers and line breaks:\n" + text}]}]},
        timeout=90,
    )
    response.raise_for_status()
    return response.json()["candidates"][0]["content"]["parts"][0]["text"].strip()


def translate_text(text):
    if not needs_translation(text):
        return text
    if text in _cache:
        return _cache[text]
    chunks, current = [], ""
    for line in str(text).split("\n"):
        if current and len(current) + len(line) > 4000:
            chunks.append(current)
            current = ""
        current = f"{current}\n{line}" if current else line[:4000]
    chunks.append(current)
    out = []
    for chunk in chunks:
        result = None
        for backend in (_google, _gemini):
            try:
                result = backend(chunk) if needs_translation(chunk) else chunk
            except Exception as exc:
                logging.warning("Translation failed (%s): %s", backend.__name__, str(exc)[:120])
            if result:
                break
        if not result:
            return text
        out.append(result)
    _cache[text] = "\n".join(out)
    return _cache[text]


def translate_html(html):
    """Translate text nodes only, so the formatting tags survive."""
    if not needs_translation(html):
        return html
    soup = BeautifulSoup(html, "html.parser")
    nodes = [n for n in soup.find_all(string=True) if needs_translation(str(n))]
    values = [re.sub(r"\s+", " ", str(n)).strip() for n in nodes]
    lines = translate_text("\n".join(values)).split("\n")  # one request per description
    if len(lines) != len(values):
        lines = [translate_text(v) for v in values]
    for node, line in zip(nodes, lines):
        node.replace_with(line)
    return str(soup)


def translate_row(row):
    for column in TEXT_COLUMNS:
        row[column] = translate_text(row.get(column))
    row["description"] = translate_html(row.get("description"))
    left = [c for c in TEXT_COLUMNS + ("description",) if needs_translation(row.get(c))]
    if left:
        logging.warning("Not translated: %s | %s", ",".join(left), row.get("source_url"))
    return row
