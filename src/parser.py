"""HTML parsers for zoll-auktion.de search results and auction detail pages."""

import html as html_lib
import re
from typing import Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from .models import ZollAuctionDetail, ZollAuctionSummary, ZollImageRef

SITE_BASE = "https://www.zoll-auktion.de"


def clean_text(val: str) -> str:
    if not val:
        return ""
    # Strip soft hyphens (\xad) used for word-wrapping in Zoll-Auktion titles
    text = html_lib.unescape(val).replace("\xa0", " ").replace("\xad", "")
    return re.sub(r"\s+", " ", text).strip()


def parse_german_eur(raw: str) -> Optional[float]:
    if not raw:
        return None
    m = re.search(r"(\d{1,3}(?:\.\d{3})*(?:,\d{1,2})|\d+(?:,\d{1,2})?)", raw)
    if not m:
        return None
    try:
        return float(m.group(1).replace(".", "").replace(",", "."))
    except ValueError:
        return None


def parse_remaining_hours(raw: str) -> tuple[Optional[float], bool]:
    """Convert strings like 'noch 2 Tage 5 Stunden' or 'beendet' to (hours, ended)."""
    txt = clean_text(raw).lower()
    if not txt:
        return None, False
    if "beendet" in txt or "abgelaufen" in txt:
        return 0.0, True

    days = 0.0
    hours = 0.0
    mins = 0.0
    secs = 0.0
    if m := re.search(r"(\d+)\s*tag", txt):
        days = float(m.group(1))
    if m := re.search(r"(\d+)\s*stunde", txt):
        hours = float(m.group(1))
    if m := re.search(r"(\d+)\s*minute", txt):
        mins = float(m.group(1))
    if m := re.search(r"(\d+)\s*sekunde", txt):
        secs = float(m.group(1))

    if days == hours == mins == secs == 0.0:
        return None, False
    total_hours = days * 24.0 + hours + (mins / 60.0) + (secs / 3600.0)
    return round(total_hours, 3), False


def parse_end_time_iso(raw: str) -> Optional[str]:
    """Convert 'Mi., 09.12.2026 - 10:55 Uhr' -> '2026-12-09T10:55:00'."""
    m = re.search(r"(\d{2})\.(\d{2})\.(\d{4})\s*-\s*(\d{2}):(\d{2})", raw or "")
    if not m:
        return None
    day, month, year, hour, minute = m.groups()
    return f"{year}-{month}-{day}T{hour}:{minute}:00"


def extract_plz(text: str) -> Optional[str]:
    m = re.search(r"\b(\d{5})\b", text or "")
    return m.group(1) if m else None


def parse_bid_count(raw: str) -> Optional[int]:
    txt = clean_text(raw).lower()
    if "keine gebote" in txt or "kein gebot" in txt:
        return 0
    m = re.search(r"(\d+)\s*gebot", txt)
    return int(m.group(1)) if m else None


def parse_search_results(html: str) -> tuple[Optional[int], int, list[ZollAuctionSummary]]:
    """Parse search page HTML into (total_hits, total_pages, list[ZollAuctionSummary])."""
    soup = BeautifulSoup(html, "lxml")

    total_hits: Optional[int] = None
    body_text = clean_text(soup.get_text(" "))
    if m_tot := re.search(r"(\d[\d.]*)\s*Treffer", body_text, re.I):
        try:
            total_hits = int(m_tot.group(1).replace(".", ""))
        except ValueError:
            pass

    total_pages = 1
    for a in soup.find_all("a", href=re.compile(r"pagination=(\d+)")):
        if m_p := re.search(r"pagination=(\d+)", a.get("href", "")):
            total_pages = max(total_pages, int(m_p.group(1)))

    items: list[ZollAuctionSummary] = []
    seen_ids: set[str] = set()

    for btn in soup.find_all(attrs={"data-za-auktionen-id": True}):
        auction_id = str(btn.get("data-za-auktionen-id", "")).strip()
        if not auction_id or auction_id in seen_ids:
            continue

        # Walk up to the <article class="row"> or <li class="mb-2"> card container
        card = btn.find_parent("article") or btn.find_parent("li")
        if not card:
            continue
        seen_ids.add(auction_id)

        link_el = card.select_one(".kachel_auktion_link a") or card.find(
            "a", href=re.compile(rf"/auktion/produkt/.+/{re.escape(auction_id)}$")
        )
        href = link_el.get("href", "") if link_el else f"/auktion/produkt/auktion/{auction_id}"
        url = urljoin(SITE_BASE, href)
        title = clean_text(link_el.get_text() if link_el else "")
        if not title and link_el and link_el.get("title"):
            title = clean_text(link_el["title"])

        img_el = card.find("img", src=re.compile(r"/auktion/bilder/"))
        thumb_url = urljoin(SITE_BASE, img_el["src"]) if img_el and img_el.get("src") else None

        location = ""
        remaining_raw = ""
        bid_raw = ""

        loc_icon = card.find(attrs={"aria-label": "Artikelstandort"})
        if loc_icon and loc_icon.find_parent("li"):
            location = clean_text(loc_icon.find_parent("li").get_text())

        time_icon = card.find(attrs={"aria-label": "Restlaufzeit"})
        if time_icon and time_icon.find_parent("li"):
            remaining_raw = clean_text(time_icon.find_parent("li").get_text())

        bid_icon = card.find(attrs={"aria-label": "Gebotsstatus"})
        if bid_icon and bid_icon.find_parent("li"):
            bid_raw = clean_text(bid_icon.find_parent("li").get_text())

        price_el = card.select_one("p.text-right .font-weight-bold") or card.find(
            string=re.compile(r"\d+,\d{2}\s*EUR")
        )
        price_raw = clean_text(price_el.get_text() if hasattr(price_el, "get_text") else str(price_el or ""))
        hours_rem, ended = parse_remaining_hours(remaining_raw)

        items.append(
            ZollAuctionSummary(
                auction_id=auction_id,
                title=title,
                url=url,
                thumbnail_url=thumb_url,
                plz=extract_plz(location),
                location=location,
                remaining_raw=remaining_raw,
                hours_remaining=hours_rem,
                ended=ended,
                bid_count=parse_bid_count(bid_raw),
                current_price_eur=parse_german_eur(price_raw),
                current_price_raw=price_raw or None,
            )
        )

    return total_hits, total_pages, items


def parse_detail_page(html: str, auction_id: str, url: str) -> Optional[ZollAuctionDetail]:
    """Parse an auction detail page HTML into ZollAuctionDetail."""
    if not html or len(html) < 500 or "Auktions-ID" not in html:
        return None

    soup = BeautifulSoup(html, "lxml")

    # Breadcrumb categories
    category_path: list[str] = []
    bc = soup.find(attrs={"aria-label": re.compile(r"Breadcrumb|Sie sind hier", re.I)}) or soup.find(
        "ol", class_=re.compile(r"breadcrumb", re.I)
    )
    if bc:
        for item in bc.find_all(["a", "li"]):
            txt = clean_text(item.get_text())
            if txt and txt not in ("Zoll-Auktion", "Alle Auktionen", "Auktionsdetails") and txt not in category_path:
                category_path.append(txt)

    # Title
    title = ""
    h4_title = None
    for h4 in soup.find_all("h4"):
        t = clean_text(h4.get_text())
        if t and t not in (
            "Auktionsüberblick",
            "Gegenstandsbeschreibung",
            "Besichtigung, Abholung, Versand, Zahlung",
            "Rechtliche Informationen",
        ):
            h4_title = h4
            title = t
            break
    if not title and soup.title:
        title = clean_text(soup.title.get_text()).replace("Zoll-Auktion - ", "")

    # Extract key-value pairs from dt/dd and th/td
    pairs: dict[str, str] = {}
    for dt in soup.find_all("dt"):
        dd = dt.find_next_sibling("dd")
        if dd:
            k = clean_text(dt.get_text()).rstrip(":").lower()
            v = clean_text(dd.get_text(" "))
            if k and k not in pairs:
                pairs[k] = v
    for th in soup.find_all("th"):
        td = th.find_next_sibling("td")
        if td:
            k = clean_text(th.get_text()).rstrip(":").lower()
            v = clean_text(td.get_text(" "))
            if k and k not in pairs:
                pairs[k] = v

    end_time_raw = pairs.get("auktionsende", pairs.get("auktion endete", ""))
    remaining_raw = pairs.get("verbleibende zeit", "")
    hours_rem, ended = parse_remaining_hours(remaining_raw)

    # Current price, bids, views
    page_text = clean_text(soup.get_text(" "))
    current_price_eur: Optional[float] = None
    if m_price := re.search(r"(\d{1,3}(?:\.\d{3})*,\d{2})\s*EUR\s+\d+\s+Gebot", page_text, re.I):
        current_price_eur = parse_german_eur(m_price.group(1))
    elif m_price2 := re.search(r"Aktuelles Gebot[:\s]+(\d[\d.,]*\s*EUR)", page_text, re.I):
        current_price_eur = parse_german_eur(m_price2.group(1))
    elif m_price3 := re.search(r"Startpreis[:\s]+(\d[\d.,]*\s*EUR)", page_text, re.I):
        current_price_eur = parse_german_eur(m_price3.group(1))

    min_bid_eur = parse_german_eur(pairs.get("minimalgebot", ""))
    if min_bid_eur is None and (m_mb := re.search(r"Minimalgebot:\s*(\d[\d.,]*\s*EUR)", page_text, re.I)):
        min_bid_eur = parse_german_eur(m_mb.group(1))

    bid_count = None
    if m_bids := re.search(r"(\d+)\s+Gebote?\b", page_text, re.I):
        bid_count = int(m_bids.group(1))
    elif "keine gebote" in page_text.lower():
        bid_count = 0

    views = None
    if m_views := re.search(r"(\d[\d.]*)\s+mal angesehen", page_text, re.I):
        try:
            views = int(m_views.group(1).replace(".", ""))
        except ValueError:
            pass

    seller = pairs.get("anbieter", "")
    seller = re.sub(r"\(\d+\s*weitere Auktionen?\)", "", seller, flags=re.I).strip()

    location = pairs.get("plz / ort", pairs.get("ort", ""))
    plz = extract_plz(location)
    street = pairs.get("straße") or pairs.get("strasse")
    bundesland = pairs.get("bundesland")

    abholung_raw = pairs.get("abholung", "").lower()
    pickup_allowed = True if "ja" in abholung_raw else (False if "nein" in abholung_raw else None)

    shipping_info = pairs.get("versand", "")
    shipping_cost_eur = parse_german_eur(shipping_info)
    payment_method = pairs.get("zahlungsart", pairs.get("zahlungsmethoden", ""))

    # Description & structured specs
    description = ""
    specs: dict[str, str] = {}
    h_desc = soup.find("h4", string=re.compile(r"Gegenstandsbeschreibung", re.I))
    if h_desc and h_desc.parent:
        desc_lines = [
            clean_text(line)
            for line in h_desc.parent.get_text("\n").splitlines()
            if clean_text(line) and clean_text(line) != "Gegenstandsbeschreibung"
        ]
        description = "\n".join(desc_lines)
        for line in desc_lines:
            if ":" in line:
                k, v = line.split(":", 1)
                k, v = k.strip(), v.strip()
                if 1 < len(k) <= 45 and v:
                    specs[k] = v

    # High-resolution gallery images (using data-za-orgsrc, data-zoom-image, or src)
    images: list[ZollImageRef] = []
    seen_img_urls: set[str] = set()
    for img in soup.find_all("img"):
        cand = (
            img.get("data-za-orgsrc")
            or img.get("data-zoom-image")
            or img.get("data-src")
            or img.get("src")
            or ""
        ).strip()
        if not cand or "ajax-loader" in cand or "/auktion/bilder/" not in cand:
            continue
        # Prefer galerie_large_ over smaller t_ thumbnails
        if "/t_" in cand:
            continue
        full_img_url = urljoin(SITE_BASE, cand)
        if full_img_url in seen_img_urls:
            continue
        seen_img_urls.add(full_img_url)
        images.append(
            ZollImageRef(
                index=len(images) + 1,
                alt=clean_text(img.get("alt", "")),
                source_url=full_img_url,
            )
        )

    # Fallback: include thumbnail if no gallery images found
    if not images:
        for img in soup.find_all("img", src=re.compile(r"/auktion/bilder/")):
            full_img_url = urljoin(SITE_BASE, img["src"])
            if full_img_url not in seen_img_urls:
                seen_img_urls.add(full_img_url)
                images.append(
                    ZollImageRef(index=1, alt=clean_text(img.get("alt", "")), source_url=full_img_url)
                )

    # Any PDF attachments
    pdf_urls: list[str] = []
    for a in soup.find_all("a", href=re.compile(r"\.pdf(?:\?|$)", re.I)):
        full_pdf = urljoin(SITE_BASE, a["href"])
        if full_pdf not in pdf_urls:
            pdf_urls.append(full_pdf)

    return ZollAuctionDetail(
        auction_id=str(auction_id),
        title=title,
        url=url,
        category_path=category_path,
        end_time_raw=end_time_raw,
        end_time_iso=parse_end_time_iso(end_time_raw),
        remaining_raw=remaining_raw,
        hours_remaining=hours_rem,
        ended=ended,
        current_price_eur=current_price_eur,
        min_bid_eur=min_bid_eur,
        bid_count=bid_count,
        views=views,
        seller=seller,
        location=location,
        plz=plz,
        street=street,
        bundesland=bundesland,
        pickup_allowed=pickup_allowed,
        shipping_info=shipping_info,
        shipping_cost_eur=shipping_cost_eur,
        payment_method=payment_method,
        description=description,
        specs=specs,
        images=images,
        pdf_urls=pdf_urls,
    )
