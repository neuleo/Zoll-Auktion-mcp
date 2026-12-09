"""Unit tests for zoll-auktion-mcp parser, client helpers, PDF reader, and cron cache."""

from pathlib import Path
import pymupdf

from src.client import resolve_categories, resolve_radius_code
from src.cron_cache import ZollCronCache
from src.documents import extract_pdf_text
from src.models import ZollAuctionSummary
from src.parser import (
    parse_bid_count,
    parse_detail_page,
    parse_end_time_iso,
    parse_german_eur,
    parse_remaining_hours,
    parse_search_results,
)

SAMPLE_SEARCH_HTML = """
<html><body>
<div>1.799 Treffer</div>
<a href="/auktion/auktionsuebersicht.php?n0=search&pagination=180">Letzte</a>
<ul>
<li class="mb-2">
 <article class="row">
  <div>
   <a href="/auktion/produkt/1_ThinkPad_T14/990502">
    <img src="/auktion/bilder/1_ThinkPad_T14/t_990502_abc/thumb.jpg"/>
   </a>
  </div>
  <div>
   <button data-za-auktionen-id="990502" id="likestar_990502"></button>
   <div class="kachel_auktion_link"><a href="/auktion/produkt/1_ThinkPad_T14/990502">1 Think­Pad T14</a></div>
   <ul aria-label="Auktionsdetails">
    <li><span aria-label="Artikelstandort"></span> 50667 Köln</li>
    <li><span aria-label="Restlaufzeit"></span> noch 2 Stunden 30 Minuten</li>
    <li><span aria-label="Gebotsstatus"></span> 1 Gebot</li>
   </ul>
   <p class="text-right m-0 mt-auto"><span class="font-weight-bold">145,50 EUR</span></p>
  </div>
 </article>
</li>
</ul>
</body></html>
"""

SAMPLE_DETAIL_HTML = """
<html><body>
<ol class="breadcrumb"><li><a>Zoll-Auktion</a></li><li><a>Elektronik</a></li><li><a>Notebooks</a></li></ol>
<h4>Auktionsüberblick</h4>
<h4>1 ThinkPad T14 Gen 2</h4>
<div>Auktions-ID: 990502</div>
<div>145,50 EUR 1 Gebot 412 mal angesehen</div>
<dl>
  <dt>Auktionsende:</dt><dd>Mi., 09.12.2026 - 18:30 Uhr</dd>
  <dt>verbleibende Zeit:</dt><dd>noch 2 Stunden 30 Minuten</dd>
  <dt>Minimalgebot:</dt><dd>150,50 EUR</dd>
  <dt>Anbieter:</dt><dd>Hauptzollamt Köln (2 weitere Auktionen)</dd>
  <dt>Abholung:</dt><dd>Ja</dd>
  <dt>Versand:</dt><dd>Deutschland (7,50 EUR)</dd>
  <dt>Straße:</dt><dd>Stolberger Str. 200</dd>
  <dt>PLZ / Ort:</dt><dd>50933 Köln</dd>
  <dt>Bundesland:</dt><dd>Nordrhein-Westfalen</dd>
</dl>
<div class="col-12">
  <h4>Gegenstandsbeschreibung</h4>
  <p>Marke: Lenovo</p>
  <p>RAM: 16 GB</p>
  <p>Gebrauchsspuren: leichte Kratzer am Deckel</p>
</div>
<img src="/gui/images/ajax-loader.gif" data-za-orgsrc="/auktion/bilder/tp/galerie_large_990502_1/foto1.jpg" alt="Vorderseite"/>
<img src="/auktion/bilder/tp/t_990502_1/thumb.jpg" alt="Thumb"/>
<a href="/auktion/docs/990502_gutachten.pdf">Gutachten</a>
</body></html>
"""


def test_helpers():
    assert parse_german_eur("1.245,50 EUR") == 1245.5
    assert parse_end_time_iso("Mi., 09.12.2026 - 10:55 Uhr") == "2026-12-09T10:55:00"
    assert parse_bid_count("keine Gebote") == 0
    assert parse_bid_count("17 Gebote") == 17
    hrs, ended = parse_remaining_hours("noch 1 Tag 2 Stunden 30 Minuten")
    assert not ended and hrs is not None and abs(hrs - 26.5) < 0.01
    hrs2, ended2 = parse_remaining_hours("beendet")
    assert ended2 and hrs2 == 0.0
    assert resolve_radius_code(15) == "1"
    assert resolve_radius_code(80) == "3"
    assert "1107" in resolve_categories(["notebooks", "1107"])


def test_parsers():
    hits, pages, items = parse_search_results(SAMPLE_SEARCH_HTML)
    assert hits == 1799
    assert pages == 180
    assert len(items) == 1
    assert items[0].auction_id == "990502"
    assert items[0].title == "1 ThinkPad T14"
    assert items[0].plz == "50667"
    assert items[0].bid_count == 1
    assert items[0].current_price_eur == 145.5

    det = parse_detail_page(SAMPLE_DETAIL_HTML, "990502", "https://www.zoll-auktion.de/auktion/produkt/x/990502")
    assert det is not None
    assert det.title == "1 ThinkPad T14 Gen 2"
    assert det.min_bid_eur == 150.5
    assert det.views == 412
    assert det.shipping_cost_eur == 7.5
    assert det.pickup_allowed is True
    assert det.specs["RAM"] == "16 GB"
    assert len(det.images) == 1
    assert "galerie_large_990502_1" in det.images[0].source_url
    assert len(det.pdf_urls) == 1


def test_pdf_reader(tmp_path: Path):
    p = tmp_path / "doc.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Fahrzeugbericht: Bremsen verschlissen.")
    doc.save(str(p))
    doc.close()
    res = extract_pdf_text(p)
    assert res["total_pages"] == 1
    assert "Bremsen verschlissen" in res["text"]


def test_cron_cache(tmp_path: Path):
    cache = ZollCronCache(db_path=str(tmp_path / "cron.db"))
    item = ZollAuctionSummary(
        auction_id="990502",
        title="ThinkPad T14",
        url="https://www.zoll-auktion.de/auktion/produkt/x/990502",
        hours_remaining=2.0,
        bid_count=1,
        current_price_eur=145.5,
    )
    res1 = cache.evaluate_deals("job1", [item], mode="both", max_hours_remaining=3.0, max_bids=2, max_price=200.0)
    assert len(res1["new"]) == 1
    assert len(res1["ending_soon"]) == 1

    # Second call should NOT re-alert on new or ending_soon
    res2 = cache.evaluate_deals("job1", [item], mode="both", max_hours_remaining=3.0, max_bids=2, max_price=200.0)
    assert len(res2["new"]) == 0
    assert len(res2["ending_soon"]) == 0
