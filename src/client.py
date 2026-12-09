"""HTTP client for zoll-auktion.de with persistent cookie session, browser UA, and local media cache."""

import asyncio
import hashlib
import io
import logging
import os
import time
from pathlib import Path
from typing import Optional
from urllib.parse import urlencode

import httpx
from PIL import Image

from .constants import (
    CATEGORY_ALIASES,
    CATEGORIES,
    RADIUS_KM_TO_CODE,
    RADIUS_OPTIONS,
    SORT_OPTIONS,
)
from .models import ZollAuctionDetail, ZollAuctionSummary, ZollCachedImage
from .parser import SITE_BASE, parse_detail_page, parse_search_results

logger = logging.getLogger("zoll-auktion-mcp.client")

DEFAULT_CACHE_DIR = os.environ.get("ZOLL_CACHE_DIR", os.path.expanduser("~/.cache/zoll-auktion-mcp"))


def resolve_radius_code(radius_km: Optional[int]) -> str:
    if radius_km is None:
        return "-"
    for limit, code in RADIUS_KM_TO_CODE:
        if radius_km <= limit:
            return code
    return "6"


def resolve_categories(categories: Optional[list[str]]) -> list[str]:
    if not categories:
        return []
    resolved: list[str] = []
    for raw in categories:
        val = str(raw).strip()
        if val in CATEGORIES:
            resolved.append(val)
        elif val.lower() in CATEGORY_ALIASES:
            resolved.extend(CATEGORY_ALIASES[val.lower()])
    return list(dict.fromkeys(resolved))


class ZollAuktionClient:
    """Async client for zoll-auktion.de (GET-only, persistent cookie jar, no HEAD requests)."""

    def __init__(
        self,
        cache_dir: Optional[str] = None,
        min_request_interval: float = 0.5,
        timeout: float = 30.0,
    ):
        self.cache_dir = Path(cache_dir or DEFAULT_CACHE_DIR)
        self.images_dir = self.cache_dir / "images"
        self.pdf_dir = self.cache_dir / "pdfs"
        self.images_dir.mkdir(parents=True, exist_ok=True)
        self.pdf_dir.mkdir(parents=True, exist_ok=True)
        self.min_request_interval = min_request_interval
        self.timeout = timeout
        self._last_request_ts = 0.0
        self._rate_lock = asyncio.Lock()
        self._headers = {
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
            "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
        }
        self._http: Optional[httpx.AsyncClient] = None

    async def _get_http(self) -> httpx.AsyncClient:
        if self._http is None or self._http.is_closed:
            self._http = httpx.AsyncClient(
                headers=self._headers,
                timeout=self.timeout,
                follow_redirects=True,
            )
        return self._http

    async def _get(self, url: str, referer: Optional[str] = None) -> httpx.Response:
        async with self._rate_lock:
            now = time.monotonic()
            elapsed = now - self._last_request_ts
            if elapsed < self.min_request_interval:
                await asyncio.sleep(self.min_request_interval - elapsed)
            self._last_request_ts = time.monotonic()

        http = await self._get_http()
        extra_headers = {"Referer": referer} if referer else {}
        resp = await http.get(url, headers=extra_headers)
        resp.raise_for_status()
        return resp

    async def search(
        self,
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
        page: int = 1,
        vehicle_makes: Optional[list[str]] = None,
        vehicle_model: str = "",
        vehicle_fuel_types: Optional[list[str]] = None,
        vehicle_transmissions: Optional[list[str]] = None,
    ) -> tuple[Optional[int], int, list[ZollAuctionSummary]]:
        """Search zoll-auktion.de using GET parameters."""
        params: list[tuple[str, str]] = [
            ("n0", "search"),
            ("t", "t1"),
            ("s", SORT_OPTIONS.get(sort_by, "12")),
        ]
        if query:
            params.append(("n2", query.strip()))
        for cat in resolve_categories(categories):
            params.append(("n1[]", cat))
        if plz:
            params.append(("n6", plz.strip()))
            params.append(("n4", resolve_radius_code(radius_km)))
        if min_price is not None:
            params.append(("n8", str(int(min_price))))
        if max_price is not None:
            params.append(("n7", str(int(max_price))))
        if pickup_only:
            params.append(("n5[]", "a"))
        if shipping_de:
            params.append(("n5[]", "1"))
        if shipping_eu:
            params.append(("n5[]", "2"))
        for mk in vehicle_makes or []:
            params.append(("c5[]", str(mk)))
        if vehicle_model:
            params.append(("ca", vehicle_model.strip()))
        for ft in vehicle_fuel_types or []:
            params.append(("c3[]", str(ft)))
        for tr in vehicle_transmissions or []:
            params.append(("c4[]", str(tr)))
        if page > 1:
            params.append(("pagination", str(page)))

        url = f"{SITE_BASE}/auktion/auktionsuebersicht.php?{urlencode(params)}"
        resp = await self._get(url, referer=f"{SITE_BASE}/auktion/auktionsuebersicht.php?n0=search")
        html = resp.content.decode("utf-8", errors="replace")
        return parse_search_results(html)

    async def get_detail(self, auction_id: str, url: Optional[str] = None) -> Optional[ZollAuctionDetail]:
        """Fetch and parse full auction details."""
        target_url = url or f"{SITE_BASE}/auktion/produkt/auktion/{auction_id}"
        resp = await self._get(target_url, referer=f"{SITE_BASE}/auktion/auktionsuebersicht.php?n0=search")
        html = resp.content.decode("utf-8", errors="replace")
        return parse_detail_page(html, auction_id=str(auction_id), url=str(resp.url))

    async def cache_image(
        self,
        auction_id: str,
        image_url: str,
        alt: str = "",
        referer: Optional[str] = None,
        max_dim: int = 1280,
        quality: int = 85,
        base_url: Optional[str] = None,
    ) -> ZollCachedImage:
        """Download gallery JPEG via GET, resize if huge, and save to local cache."""
        digest = hashlib.sha256(image_url.encode("utf-8")).hexdigest()[:12]
        out_dir = self.images_dir / str(auction_id)
        out_dir.mkdir(parents=True, exist_ok=True)
        fname = f"img_{digest}.jpg"
        out_path = out_dir / fname

        if out_path.is_file() and out_path.stat().st_size > 100:
            with Image.open(out_path) as existing:
                w, h = existing.size
        else:
            resp = await self._get(image_url, referer=referer or SITE_BASE)
            img = Image.open(io.BytesIO(resp.content))
            if img.mode != "RGB":
                img = img.convert("RGB")
            w, h = img.size
            if max(w, h) > max_dim:
                scale = max_dim / float(max(w, h))
                img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS)
                w, h = img.size
            img.save(str(out_path), format="JPEG", quality=quality, optimize=True)

        http_url = f"{base_url.rstrip('/')}/images/{auction_id}/{fname}" if base_url else None
        return ZollCachedImage(
            image_id=digest,
            filename=fname,
            alt=alt,
            width=w,
            height=h,
            size_bytes=out_path.stat().st_size,
            local_path=str(out_path),
            http_url=http_url,
            source_url=image_url,
        )

    async def download_pdf(self, auction_id: str, pdf_url: str, referer: Optional[str] = None) -> Path:
        digest = hashlib.sha256(pdf_url.encode("utf-8")).hexdigest()[:12]
        target = self.pdf_dir / f"{auction_id}_{digest}.pdf"
        if target.is_file() and target.stat().st_size > 100:
            return target
        resp = await self._get(pdf_url, referer=referer or SITE_BASE)
        target.write_bytes(resp.content)
        return target
