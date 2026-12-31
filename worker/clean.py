"""Remove seller contact details and links from listing text."""
import re

from .constants import NOT_AVAILABLE

PATTERNS = [
    re.compile(r"(?:https?://|www\.)[^\s<>\"']+", re.I),
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"),
    # Line / WhatsApp / WeChat IDs
    re.compile(r"(?:\bline(?:\s*id)?|ไลน์|\bwhats\s?app|\bwe\s?chat)\s*[:：@=]\s*@?[^\s<>,]+", re.I),
    re.compile(r"(?<![\w@])@[A-Za-z0-9._-]{4,}"),
    # International (+66 ...) and local (0XX-XXX-XXXX) phone numbers
    re.compile(r"(?<![\w-])\+\d{1,3}[\s.-]?\(?\d{1,4}\)?(?:[\s.-]?\d{2,4}){2,3}(?![\w-])"),
    re.compile(r"(?<![\w.,-])0\d{1,2}[\s.-]?\d{3}[\s.-]?\d{3,4}(?![\w,-])"),
]


def strip_contacts(text):
    if not text or text == NOT_AVAILABLE:
        return text
    for pattern in PATTERNS:
        text = pattern.sub("", text)
    text = re.sub(r"<(p|li|strong|b|em)>\s*</\1>", "", text)
    text = re.sub(r"[ \t]{2,}", " ", text).strip()
    return text or NOT_AVAILABLE
