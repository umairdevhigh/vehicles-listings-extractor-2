"""Offline checks: no website is contacted."""
import csv
import io
import json
import sys
import zipfile

from PIL import Image

from worker import images, run_job, translate
from worker.clean import strip_contacts
from worker.constants import NOT_AVAILABLE
from worker.money import _rates, convert_row_to_usd
from worker.parser import _pretty_model, build_vehicle_row, refine_row


def test_contacts_removed_but_vehicle_numbers_kept():
    text = "<p>Call 087-998-9442 or +66 81 234 5678, Line : happycar.n https://goo.gl/x</p>"
    out = strip_contacts(text)
    assert not any(x in out for x in ("087", "234", "happycar", "goo.gl"))
    keep = "<p>Chassis XZB70-0011545, JE4L3T188RZ709204, 176,545 km, 2014-2018, 4WD</p>"
    assert strip_contacts(keep) == keep


def test_prices_become_usd():
    _rates.update(USD=1.0, THB=35.0)
    row = convert_row_to_usd({"fob_price": "350000", "currency": "THB"})
    assert (row["fob_price"], row["currency"]) == ("10000", "USD")


def test_translation_batches_and_keeps_html(monkeypatch):
    calls = []

    def fake(texts, key):
        calls.append(len(texts))
        return ["English"] * len(texts)

    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setattr(translate, "_gemini_batch", fake)
    rows = [{"title": f"สีเทา {i}", "description": "<p>ขาย</p><p>ok</p>"} for i in range(10)]
    translate.translate_rows(rows)
    assert len(calls) == 1
    assert rows[0]["title"] == "English" and rows[0]["description"] == "<p>English</p><p>ok</p>"


def test_model_names():
    assert _pretty_model("harrier-hybrid") == "Harrier Hybrid"
    assert _pretty_model(_pretty_model("jcb-others")) == "JCB Others"
    assert _pretty_model("liesse-ii") == "Liesse II"
    assert _pretty_model("d-max") == "D-MAX"


def test_unavailable_listing_skipped_and_jaftim_price():
    gone = "<html><h1>ประกาศนี้ไม่พร้อมใช้งานแล้ว</h1></html>"
    assert build_vehicle_row("https://www.kaidee.com/listing/1", gone, {})[0] is None
    page = ("<h1>Toyota Coaster 2018 (29 seater | jft100)</h1><ul><li>Under USD 3,000</li></ul>"
            "<div class='regular-price'>Car Price USD 52,321</div>")
    row, _ = build_vehicle_row("https://www.jaftim.com/used-toyota/coaster/29765", page, {})
    assert row["fob_price"] == "52321" and "jft" not in row["title"]


def test_job_end_to_end(tmp_path, monkeypatch):
    buf = io.BytesIO()
    Image.new("RGB", (400, 300), "red").save(buf, "JPEG")
    photo = buf.getvalue()
    listing = ("<html><head><meta property='og:image' content='https://x.test/{n}.jpg'></head>"
               "<h1>Toyota Aqua {n}</h1></html>")
    category = {
        "https://x.test/stock": "<a href='/id/1/'>a</a><a rel='next' href='/stock?page=2'>Next</a>",
        "https://x.test/stock?page=2": "<a href='/id/2/'>b</a>",
    }
    monkeypatch.setattr(run_job, "fetch_html",
                        lambda u, c: (category.get(u) or listing.format(n=u.split("/")[-2]), u, "test"))
    monkeypatch.setattr(run_job, "polite_sleep", lambda c: None)
    monkeypatch.setattr(images, "fetch_bytes", lambda u, c: photo)
    out = tmp_path / "out"
    job = tmp_path / "job_t.json"
    urls = ["https://x.test/stock", "https://x.test/id/3/", "https://x.test/id/3/", "https://x.test/id/1/"]
    job.write_text(json.dumps({"urls": urls, "output_dir": str(out), "settings": {}}))
    monkeypatch.setattr(sys, "argv", ["run_job", "--job", str(job)])
    run_job.main()
    rows = list(csv.DictReader((out / "vehicles.csv").open(encoding="utf-8")))
    assert [r["source_url"][-2] for r in rows] == ["1", "2", "3"]
    names = zipfile.ZipFile(out / "vehicle_images.zip").namelist()
    assert sorted(names) == sorted(r["image_files"] for r in rows)
    assert not (out / "images").exists() and rows[0]["fob_price"] == NOT_AVAILABLE


def test_refinements():
    def row(url, **values):
        base = dict.fromkeys(("title", "meta_title", "meta_description", "fuel", "year", "model", "colour", "engine_size_cc",
                              "mileage_km", "operating_hours"), NOT_AVAILABLE)
        base.update(source_url=url, **values)
        refine_row(base)
        return base

    r = row("https://www.kaidee.com/x", title="Mazda 2 1.3 2024 กต-6651", year="2020")
    assert (r["title"], r["year"]) == ("Mazda 2 1.3 2024", "2020")
    r = row("https://www.jaftim.com/x", title="Toyota Fortuner 2011 (push start | left hand drive jafnk 751)")
    assert r["title"] == "Toyota Fortuner 2011 (push start | left hand drive)"
    r = row("https://www.sbtjapan.com/x", title="2021 KUBOTA EXCAVATOR KX015-4 Excavator",
            mileage_km="1472", engine_size_cc="1", model="Excavator")
    assert (r["model"], r["operating_hours"], r["mileage_km"], r["engine_size_cc"]) == (
        "KX015-4", "1472", NOT_AVAILABLE, NOT_AVAILABLE)


def test_beforward_protocol_relative_images():
    page = "<h1>2016 TOYOTA Auris</h1>" + "".join(
        f"<a data-path='//image-cdn.beforward.jp/large/1/2/CF893594_{i}.jpg'></a>" for i in range(8))
    _, urls = build_vehicle_row("https://www.beforward.jp/toyota/auris/cf893594/id/1/", page, {})
    assert len(urls) == 8 and urls[0].startswith("https://")


def test_beforward_spec_table_and_version():
    html = """<html><head><meta property="og:title" content="BE FORWARD : 2003 NISSAN Civilian Bus">
    <script type="application/ld+json">{"@type":"BreadcrumbList","itemListElement":[{"name":"HOME"},{"name":"NISSAN"},{"name":"Bus"}]}</script>
    </head><body><h1>2003 NISSAN</h1><table>
    <tr><th>Engine Size</th><td>4,160cc</td><th>Ext. Color</th><td>White</td></tr>
    <tr><th>Location</th><td>YOKOHAMA</td><th>Fuel</th><td>Diesel</td></tr>
    <tr><th>Version/Class</th><td>KIDS BUS</td><th>Seats</th><td>30</td></tr>
    <tr><th>Drive</th><td>2wheel drive</td><th>Doors</th><td>3</td></tr></table></body></html>"""
    row, _ = build_vehicle_row("https://www.beforward.jp/nissan/civilian-bus/cf940705/id/1/", html, {})
    assert (row["engine_size_cc"], row["fuel"], row["drivetrain"], row["body_type"]) == ("4160", "Diesel", "2WD", "Bus")
    assert row["title"].endswith("KIDS BUS")
    assert "BE FORWARD" not in row["meta_title"]


def test_kaidee_year_contacts_and_branding():
    html = """<html><head><meta property="og:title" content="Mazda 2 2024 · ฿ 389,000 · Chon Buri | Kaidee">
    <meta name="description" content="฿ 389,000 · Used · Chon Buri — สนใจโทร: 086-563-9914">
    <script type="application/ld+json">{"@type":"Car","name":"Mazda 2 2024","description":"สนใจโทร: 086-563-9914\\nLINE ID:@abcd\\nGood car"}</script>
    </head><body><div>Year</div><div>2020</div>PAGE_DESC</body></html>"""
    row, _ = build_vehicle_row("https://www.kaidee.com/en/listing/1", html, {})
    assert row["year"] == "2020"
    assert row["description"] == "<p>Good car</p>"
    block = '<div class="kd-markdown"><p>สนใจโทร: 086</p><p>▬▬▬</p><p><strong>Clean</strong> car</p><ul><li>ABS</li></ul></div>'
    full, _ = build_vehicle_row("https://www.kaidee.com/en/listing/1", html.replace("PAGE_DESC", block), {})
    assert full["description"] == "<p><strong>Clean</strong> car</p><ul><li>ABS</li></ul>"
    assert row["meta_title"] == "Mazda 2 2024"
    assert row["meta_description"] == "Mazda 2 2024"


def test_gemini_refusal_is_not_retried(monkeypatch, caplog):
    from worker import translate
    calls = []

    class Refused:
        status_code, ok, text = 403, False, ""

        def json(self):
            return {"error": {"message": "Your project has been denied access."}}

    monkeypatch.setenv("GEMINI_API_KEY", "secret-key")
    monkeypatch.setattr(translate, "_gemini_refused", False)
    monkeypatch.setattr(translate, "_google_failures", 3)
    monkeypatch.setattr(translate.requests, "post", lambda *a, **k: calls.append(1) or Refused())
    translate._translate(["หนึ่ง"])
    translate._translate(["สอง"])
    assert len(calls) == 1
    assert "denied access" in caplog.text and "secret-key" not in caplog.text


def test_kaidee_single_paragraph_keeps_text():
    html = """<html><head><script type="application/ld+json">{"@type":"Car","name":"MG HS PHEV 1.5 X 2022 -1S1476V-"}</script></head>
    <body><div class="kd-markdown"><p>Clean car<br/>No accidents<br/>0804494466 ลี่<br/>ดูรถและทดลองขับได้ที่<br/>• แผนที่ :</p>
    <p>🆔 (include the "@")</p></div></body></html>"""
    row, _ = build_vehicle_row("https://www.kaidee.com/en/listing/1", html, {})
    assert row["description"] == "<p>Clean car<br/>No accidents</p>"
    assert row["title"] == "MG HS PHEV 1.5 X 2022"
    assert row["fuel"] == "Plug-in Hybrid"
