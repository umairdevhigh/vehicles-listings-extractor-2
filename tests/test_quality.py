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
from worker.parser import _pretty_model, build_vehicle_row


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


def test_translation_keeps_html(monkeypatch):
    monkeypatch.setattr(translate, "_google", lambda t: "\n".join("English" for _ in t.split("\n")))
    assert translate.translate_html("<p>สีเทา</p><p>ขาย</p>") == "<p>English</p><p>English</p>"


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
