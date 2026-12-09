"""Pydantic data models for zoll-auktion.de auctions, details, and cached images."""

from typing import Optional
from pydantic import BaseModel, Field


class ZollAuctionSummary(BaseModel):
    auction_id: str
    title: str
    url: str
    thumbnail_url: Optional[str] = None
    plz: Optional[str] = None
    location: str = ""
    remaining_raw: str = ""
    hours_remaining: Optional[float] = None
    ended: bool = False
    bid_count: Optional[int] = None
    current_price_eur: Optional[float] = None
    current_price_raw: Optional[str] = None


class ZollImageRef(BaseModel):
    index: int
    alt: str = ""
    source_url: str


class ZollCachedImage(BaseModel):
    image_id: str
    filename: str
    alt: str = ""
    width: int
    height: int
    size_bytes: int
    local_path: str
    http_url: Optional[str] = None
    source_url: str


class ZollAuctionDetail(BaseModel):
    auction_id: str
    title: str
    url: str
    category_path: list[str] = Field(default_factory=list)
    end_time_raw: str = ""
    end_time_iso: Optional[str] = None
    remaining_raw: str = ""
    hours_remaining: Optional[float] = None
    ended: bool = False
    current_price_eur: Optional[float] = None
    min_bid_eur: Optional[float] = None
    bid_count: Optional[int] = None
    views: Optional[int] = None
    seller: str = ""
    location: str = ""
    plz: Optional[str] = None
    street: Optional[str] = None
    bundesland: Optional[str] = None
    pickup_allowed: Optional[bool] = None
    shipping_info: str = ""
    shipping_cost_eur: Optional[float] = None
    payment_method: str = ""
    description: str = ""
    specs: dict[str, str] = Field(default_factory=dict)
    images: list[ZollImageRef] = Field(default_factory=list)
    pdf_urls: list[str] = Field(default_factory=list)
