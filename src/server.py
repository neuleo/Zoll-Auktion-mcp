"""
Zoll-Auktion MCP Server (zoll-auktion.de).
Provides auction search (categories, native PLZ radius, shipping/pickup, vehicle filters,
ending-soon/newest sorting, max_bids/max_hours filtering), full details, image caching
for AI vision tools (native MCP ImageContent + HTTP /images/... route), optional PDF reading,
and SQLite deal/snipe monitoring via MCPHub / Hermes.
"""

import argparse
import base64
import json
import logging
import os
import re
import sys
from pathlib import Path
from typing import Optional

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ImageContent, TextContent
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse

from .client import DEFAULT_CACHE_DIR, ZollAuktionClient
from .constants import (
    CATEGORIES,
    CATEGORY_ALIASES,
    RADIUS_OPTIONS,
    SHIPPING_OPTIONS,
    SORT_OPTIONS,
    VEHICLE_BODY_TYPES,
    VEHICLE_EURO_CLASSES,
    VEHICLE_FUEL_TYPES,
    VEHICLE_MAKES,
    VEHICLE_TRANSMISSIONS,
)
from .cron_cache import ZollCronCache
from .documents import extract_pdf_text
from .models import ZollAuctionSummary, ZollCachedImage

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] [%(name)s] %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger("zoll-auktion-mcp")

CACHE_DIR = Path(os.environ.get("ZOLL_CACHE_DIR", DEFAULT_CACHE_DIR))
IMAGES_DIR = CACHE_DIR / "images"
IMAGES_DIR.mkdir(parents=True, exist_ok=True)
PUBLIC_BASE_URL = os.environ.get("ZOLL_PUBLIC_BASE_URL", "").strip()

client = ZollAuktionClient(cache_dir=str(CACHE_DIR))
cron_cache = ZollCronCache(db_path=str(CACHE_DIR / "cron_cache.db"))

app = MCPServer("zoll-auktion-mcp")

_SAFE_SEG_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


@app.custom_route("/images/{auction_id}/{filename}", methods=["GET"])
async def serve_cached_image(request: Request):
    """Serve cached gallery JPEGs over HTTP for external vision tools."""
    auction_id = request.path_params.get("auction_id", "")
    filename = request.path_params.get("filename", "")

    if not (
        _SAFE_SEG_RE.match(auction_id)
        and _SAFE_SEG_RE.match(filename)
        and filename.lower().endswith(".jpg")
    ):
        return JSONResponse({"error": "Invalid image path"}, status_code=400)

    target = (IMAGES_DIR / auction_id / filename).resolve()
    base = IMAGES_DIR.resolve()
    if not str(target).startswith(str(base) + os.sep) or not target.is_file():
        return JSONResponse({"error": "Image not found"}, status_code=404)

    return FileResponse(str(target), media_type="image/jpeg")


def _filter_items(
    items: list[ZollAuctionSummary],
    max_bids: Optional[int] = None,
    max_hours_remaining: Optional[float] = None,
    include_ended: bool = False,
) -> list[ZollAuctionSummary]:
    out: list[ZollAuctionSummary] = []
    for item in items:
        if item.ended and not include_ended:
            continue
        if max_bids is not None and (item.bid_count is None or item.bid_count > max_bids):
            continue
        if max_hours_remaining is not None and (
            item.hours_remaining is None or item.hours_remaining > max_hours_remaining
        ):
            continue
        out.append(item)
    return out


@app.tool()
async def zoll_search(
    query: str = "",
    categories: Optional[list[str]] = None,
    plz: str = "",
    radius_km: Optional[int] = None,
    min_price: Optional[float] = None,
    max_price: Optional[float] = None,
    shipping_de: bool = False,
    pickup_only: bool = False,
    shipping_eu: bool = False,
    sort_by: str = "ending_soon",
    max_bids: Optional[int] = None,
    max_hours_remaining: Optional[float] = None,
    vehicle_makes: Optional[list[str]] = None,
    vehicle_model: str = "",
    vehicle_fuel_types: Optional[list[str]] = None,
    vehicle_transmissions: Optional[list[str]] = None,
    page: int = 1,
    max_pages_fetch: int = 1,
) -> str:
    """
    Durchsucht zoll-auktion.de nach laufenden Auktionen mit Kategorie-, Preis-,
    PLZ-Umkreis-, Versand- und KFZ-Filtern sowie optionalem Schnäppchen-Filter.

    Argumente:
    - query: Freitext-Suchbegriff (z. B. 'ThinkPad', 'Hilti', 'MacBook', 'UniFi').
    - categories: Kategorie-IDs oder Aliase wie ['elektronik', 'it', 'werkzeug', 'pkw', 'uhren', 'mischposten'].
    - plz / radius_km: PLZ (z. B. '50667') und Umkreis in km (20, 50, 100, 250, 500).
    - min_price / max_price: Aktueller Preis in Euro (Von / Bis).
    - shipping_de: True filtert auf Artikel mit 'Versand nach Deutschland'.
    - pickup_only / shipping_eu: Weitere Versand-/Abholfilter.
    - sort_by: 'ending_soon' (Standard, bald endend), 'newest' (Neueste), 'price_asc', 'price_desc'.
    - max_bids: Nachgelagerter Filter: höchstens N Gebote (z. B. 0 oder 2 für unentdeckte Deals).
    - max_hours_remaining: Nachgelagerter Filter: höchstens N Stunden Restlaufzeit (z. B. 4.0).
    - vehicle_makes / vehicle_model / vehicle_fuel_types / vehicle_transmissions: KFZ-Filter aus zoll_list_vehicle_filters.
    - page / max_pages_fetch: Startseite (1-basiert) und Anzahl abzurufender Seiten (1–5).
    """
    pages_to_get = max(1, min(5, max_pages_fetch))
    start_p = max(1, page)
    all_raw: list[ZollAuctionSummary] = []
    total_hits: Optional[int] = None
    total_pages = 1

    for p in range(start_p, start_p + pages_to_get):
        hits, tp, batch = await client.search(
            query=query,
            categories=categories,
            plz=plz,
            radius_km=radius_km,
            min_price=min_price,
            max_price=max_price,
            shipping_de=shipping_de,
            pickup_only=pickup_only,
            shipping_eu=shipping_eu,
            sort_by=sort_by,
            page=p,
            vehicle_makes=vehicle_makes,
            vehicle_model=vehicle_model,
            vehicle_fuel_types=vehicle_fuel_types,
            vehicle_transmissions=vehicle_transmissions,
        )
        if total_hits is None:
            total_hits = hits
        total_pages = max(total_pages, tp)
        all_raw.extend(batch)
        if p >= tp or not batch:
            break

    filtered = _filter_items(
        all_raw,
        max_bids=max_bids,
        max_hours_remaining=max_hours_remaining,
    )

    return json.dumps(
        {
            "portal_total_hits": total_hits,
            "portal_total_pages": total_pages,
            "fetched_pages": f"{start_p}..{start_p + pages_to_get - 1}",
            "returned_count": len(filtered),
            "results": [item.model_dump() for item in filtered],
        },
        ensure_ascii=False,
        indent=2,
    )


@app.tool()
async def zoll_get_details(auction_id: str, url: Optional[str] = None) -> str:
    """
    Ruft alle Details zu einer Zoll-Auktion ab: aktuelles Gebot, Minimalgebot, Gebote,
    Aufrufe, Auktionsende, Anbieter, Standort, Versandkosten, Zustandsbeschreibung,
    Mängelhinweise sowie Bild- und PDF-URLs.

    Argumente:
    - auction_id: Numerische Auktions-ID (z. B. '990502').
    - url: Optional vollständige Produkt-URL aus zoll_search.
    """
    detail = await client.get_detail(auction_id=auction_id, url=url)
    if not detail:
        return json.dumps({"error": f"Auktion {auction_id} nicht gefunden."}, ensure_ascii=False)
    return json.dumps(detail.model_dump(), ensure_ascii=False, indent=2)


@app.tool()
async def zoll_get_images(
    auction_id: str,
    url: Optional[str] = None,
    max_images: int = 6,
    include_mcp_images: bool = True,
) -> list[TextContent | ImageContent]:
    """
    Lädt die hochauflösenden Galerie-Fotos einer Auktion (mit Browser-Session über den
    lokalen Cache, damit keine WAF-Blockade greift) und liefert sie für Hermes' Visual Tool
    sowohl als HTTP-URL (/images/...) als auch direkt als MCP ImageContent.

    Argumente:
    - auction_id: Auktions-ID.
    - url: Optional vollständige Produkt-URL.
    - max_images: Maximale Anzahl Bilder (Standard 6, max. 12).
    - include_mcp_images: True hängt Base64-JPEGs direkt als MCP ImageContent an.
    """
    detail = await client.get_detail(auction_id=auction_id, url=url)
    if not detail:
        return [TextContent(type="text", text=json.dumps({"error": "Auktion nicht gefunden."}))]

    limit = max(1, min(12, max_images))
    base_url = PUBLIC_BASE_URL or None
    cached: list[ZollCachedImage] = []

    for img_ref in detail.images[:limit]:
        try:
            ci = await client.cache_image(
                auction_id=str(auction_id),
                image_url=img_ref.source_url,
                alt=img_ref.alt,
                referer=detail.url,
                base_url=base_url,
            )
            cached.append(ci)
        except Exception as exc:
            logger.warning("Konnte Bild %s nicht cachen: %s", img_ref.source_url, exc)

    payload = {
        "auction_id": str(auction_id),
        "title": detail.title,
        "total_gallery_images": len(detail.images),
        "returned_images": len(cached),
        "http_route_template": f"/images/{auction_id}/<filename>",
        "images": [c.model_dump() for c in cached],
    }

    blocks: list[TextContent | ImageContent] = [
        TextContent(type="text", text=json.dumps(payload, ensure_ascii=False, indent=2))
    ]
    if include_mcp_images:
        for ci in cached:
            b64 = base64.b64encode(Path(ci.local_path).read_bytes()).decode("ascii")
            blocks.append(ImageContent(type="image", data=b64, mimeType="image/jpeg"))
    return blocks


@app.tool()
async def zoll_read_pdf(
    auction_id: str,
    pdf_url: str,
    start_page: int = 1,
    end_page: Optional[int] = None,
    max_pages: int = 15,
) -> str:
    """
    Lädt ein auf einer Zoll-Auktion verlinktes PDF (z. B. KFZ-Gutachten) und extrahiert den Text.
    """
    pdf_path = await client.download_pdf(auction_id=auction_id, pdf_url=pdf_url)
    res = extract_pdf_text(pdf_path=pdf_path, start_page=start_page, end_page=end_page, max_pages=max_pages)
    res["auction_id"] = str(auction_id)
    res["pdf_url"] = pdf_url
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
async def zoll_check_deals(
    job_id: str,
    mode: str = "both",
    query: str = "",
    categories: Optional[list[str]] = None,
    plz: str = "",
    radius_km: Optional[int] = None,
    min_price: Optional[float] = None,
    max_price: Optional[float] = None,
    shipping_de: bool = False,
    max_hours_remaining: float = 3.0,
    max_bids: Optional[int] = None,
    pages_to_scan: int = 2,
    auto_mark: bool = True,
) -> str:
    """
    Cronjob-Tool für Hermes: Überwacht ein Suchprofil auf zoll-auktion.de und meldet
    ohne Duplikate:
    - mode='new': neu eingestellte Auktionen
    - mode='ending_soon': bald auslaufende Schnäppchen (<= max_hours_remaining, <= max_bids, <= max_price)
    - mode='both': beide Signale kombiniert (Standard)

    Argumente:
    - job_id: Eindeutiger Name des Suchprofils (z. B. 'elektronik_snipe_de').
    - mode: 'new', 'ending_soon' oder 'both'.
    - Weitere Suchfilter analog zu zoll_search.
    """
    sort_by = "newest" if mode == "new" else "ending_soon"
    all_items: list[ZollAuctionSummary] = []
    scan_pages = max(1, min(5, pages_to_scan))

    for p in range(1, scan_pages + 1):
        _, tp, batch = await client.search(
            query=query,
            categories=categories,
            plz=plz,
            radius_km=radius_km,
            min_price=min_price,
            max_price=max_price,
            shipping_de=shipping_de,
            sort_by=sort_by,
            page=p,
        )
        all_items.extend(batch)
        if p >= tp or not batch:
            break

    alerts = cron_cache.evaluate_deals(
        job_id=job_id,
        items=all_items,
        mode=mode if mode in ("new", "ending_soon", "both") else "both",
        max_hours_remaining=max_hours_remaining,
        max_bids=max_bids,
        max_price=max_price,
        auto_mark=auto_mark,
    )
    stats = cron_cache.get_job_stats(job_id)

    return json.dumps(
        {
            "job_id": job_id,
            "mode": mode,
            "scanned_items": len(all_items),
            "new_count": len(alerts["new"]),
            "ending_soon_count": len(alerts["ending_soon"]),
            "new": alerts["new"],
            "ending_soon": alerts["ending_soon"],
            "cache_stats": stats,
        },
        ensure_ascii=False,
        indent=2,
    )


@app.tool()
def zoll_list_categories() -> str:
    """Listet alle 84 offiziellen Kategorien, Kurz-Aliase, Versand- und Sortieroptionen auf."""
    return json.dumps(
        {
            "categories": CATEGORIES,
            "aliases": CATEGORY_ALIASES,
            "radius_options": RADIUS_OPTIONS,
            "shipping_options": SHIPPING_OPTIONS,
            "sort_options": list(SORT_OPTIONS.keys()),
        },
        ensure_ascii=False,
        indent=2,
    )


@app.tool()
def zoll_list_vehicle_filters() -> str:
    """Listet alle KFZ-Suchfilter (Marken, Karosserie, Kraftstoff, Getriebe, Euro-Norm) auf."""
    return json.dumps(
        {
            "makes": VEHICLE_MAKES,
            "body_types": VEHICLE_BODY_TYPES,
            "fuel_types": VEHICLE_FUEL_TYPES,
            "transmissions": VEHICLE_TRANSMISSIONS,
            "euro_classes": VEHICLE_EURO_CLASSES,
        },
        ensure_ascii=False,
        indent=2,
    )


@app.tool()
def zoll_reset_cron_job(job_id: str) -> str:
    """Setzt den SQLite-Cache eines Monitoring-Jobs (job_id) zurück."""
    deleted = cron_cache.reset_job(job_id)
    return json.dumps({"job_id": job_id, "deleted_entries": deleted}, ensure_ascii=False)


def main() -> None:
    parser = argparse.ArgumentParser(description="Zoll-Auktion MCP Server")
    parser.add_argument(
        "--transport",
        choices=["stdio", "sse", "streamable-http"],
        default="stdio",
        help="MCP Transportmodus (Standard: stdio)",
    )
    parser.add_argument("--host", default="0.0.0.0", help="Bind-Host für HTTP/SSE")
    parser.add_argument("--port", type=int, default=8087, help="Port für HTTP/SSE")
    args = parser.parse_args()

    global PUBLIC_BASE_URL
    if not PUBLIC_BASE_URL and args.transport in ("sse", "streamable-http"):
        PUBLIC_BASE_URL = f"http://localhost:{args.port}"

    logger.info("Starte zoll-auktion-mcp (%s) auf %s:%s", args.transport, args.host, args.port)
    if args.transport == "stdio":
        app.run(transport="stdio")
    else:
        allowed_hosts_env = os.environ.get("ZOLL_ALLOWED_HOSTS", "").strip()
        if allowed_hosts_env:
            ts = TransportSecuritySettings(
                enable_dns_rebinding_protection=True,
                allowed_hosts=[h.strip() for h in allowed_hosts_env.split(",") if h.strip()],
            )
        else:
            ts = TransportSecuritySettings(enable_dns_rebinding_protection=False)
        app.run(
            transport=args.transport,
            host=args.host,
            port=args.port,
            transport_security=ts,
        )


if __name__ == "__main__":
    main()
