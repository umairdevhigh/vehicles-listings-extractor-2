"""The tool's own translator: an open model (M2M100, MIT licence) that runs on the worker itself.

No key, no quota, no outside service. Used when Gemini is not available.
Run `python -m worker.offline_translate` to download the model and see sample output.
"""
import re

MODEL_NAME = "facebook/m2m100_418M"
CHUNK_CHARS = 150
BATCH = 8
SCRIPTS = (("th", r"[\u0e00-\u0e7f]"), ("ja", r"[\u3040-\u30ff]"), ("ko", r"[\uac00-\ud7af]"),
           ("zh", r"[\u4e00-\u9fff]"), ("ru", r"[\u0400-\u04ff]"), ("ar", r"[\u0600-\u06ff]"))
_loaded = None


def language_of(text):
    for code, pattern in SCRIPTS:
        if re.search(pattern, text):
            return code
    return None


def split_chunks(text):
    """Cut long text at spaces: the model loses or repeats words on long input."""
    chunks = [""]
    for word in text.split():
        while len(word) > CHUNK_CHARS:  # scripts written without spaces
            chunks.append(word[:CHUNK_CHARS])
            word = word[CHUNK_CHARS:]
        if chunks[-1] and len(chunks[-1]) + len(word) >= CHUNK_CHARS:
            chunks.append(word)
        else:
            chunks[-1] = f"{chunks[-1]} {word}".strip()
    return [c for c in chunks if c]


def _load():
    global _loaded
    if _loaded is None:
        from transformers import M2M100ForConditionalGeneration, M2M100Tokenizer
        _loaded = (M2M100Tokenizer.from_pretrained(MODEL_NAME),
                   M2M100ForConditionalGeneration.from_pretrained(MODEL_NAME).eval())
    return _loaded


def _generate(chunks, language):
    import torch
    tokenizer, model = _load()
    tokenizer.src_lang = language
    out = []
    for start in range(0, len(chunks), BATCH):
        encoded = tokenizer(chunks[start:start + BATCH], return_tensors="pt", padding=True,
                            truncation=True, max_length=400)
        with torch.inference_mode():
            tokens = model.generate(**encoded, forced_bos_token_id=tokenizer.get_lang_id("en"),
                                    num_beams=3, max_new_tokens=200, no_repeat_ngram_size=4)
        out += tokenizer.batch_decode(tokens, skip_special_tokens=True)
    return out


def translate(texts):
    """Return an English string for each input string."""
    plans, by_language = [], {}
    for text in texts:
        plan = []
        for chunk in split_chunks(text):
            language = language_of(chunk)
            if language:
                by_language.setdefault(language, {})[chunk] = None
            plan.append((language, chunk))
        plans.append(plan)
    for language, chunks in by_language.items():
        by_language[language] = dict(zip(chunks, _generate(list(chunks), language)))
    return [" ".join(by_language[lang][chunk].strip() if lang else chunk for lang, chunk in plan)
            for plan in plans]


if __name__ == "__main__":
    samples = ["รถไม่มีชนหนัก ไม่มีน้ำท่วม ภายในสวย", "เครื่องเกียร์ ช่วงล่างใช้งานได้ดี",
               "รถไมล์น้อย 66000 กม เท่านั้น", "เกียร์ออโต้ แอร์หลัง กล้องหลัง", "สีเทา",
               "Toyota Yaris 1.2 ปี 2023 รถบ้านมือเดียว", "事故歴なし、エアコン、パワーステアリング",
               "车况很好，无事故", "Автомобиль в отличном состоянии"]
    for source, result in zip(samples, translate(samples)):
        print(f"::notice title=translation::{source} => {result}")
