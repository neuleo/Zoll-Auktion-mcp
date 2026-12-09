"""Persistent SQLite cache for tracking new auctions, ending-soon snipe alerts, and Phase-2 bid approvals."""

import os
import sqlite3
import time
from typing import Any, Optional

from .models import ZollAuctionSummary

DEFAULT_CACHE_DIR = os.environ.get("ZOLL_CACHE_DIR", os.path.expanduser("~/.cache/zoll-auktion-mcp"))
DEFAULT_DB_PATH = os.path.join(DEFAULT_CACHE_DIR, "cron_cache.db")


class ZollCronCache:
    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path or DEFAULT_DB_PATH
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path, timeout=10.0)

    def _init_db(self) -> None:
        with self._get_conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS seen_auctions (
                    job_id TEXT NOT NULL,
                    auction_id TEXT NOT NULL,
                    title TEXT,
                    current_price_eur REAL,
                    bid_count INTEGER,
                    hours_remaining REAL,
                    alerted_new INTEGER NOT NULL DEFAULT 0,
                    alerted_ending_soon INTEGER NOT NULL DEFAULT 0,
                    first_seen_at REAL NOT NULL,
                    last_seen_at REAL NOT NULL,
                    PRIMARY KEY (job_id, auction_id)
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_zoll_seen_job ON seen_auctions (job_id)")
            # Prepared schema for Phase-2 Approval-Only Bidding (see ROADMAP_PHASE2_BIDDING.md)
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS bid_approvals (
                    request_id TEXT PRIMARY KEY,
                    auction_id TEXT NOT NULL,
                    title TEXT,
                    max_bid_eur REAL NOT NULL,
                    approval_token_hash TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    executed_at REAL,
                    reason TEXT
                )
                """
            )
            conn.commit()

    def evaluate_deals(
        self,
        job_id: str,
        items: list[ZollAuctionSummary],
        mode: str = "both",  # 'new', 'ending_soon', 'both'
        max_hours_remaining: Optional[float] = 3.0,
        max_bids: Optional[int] = None,
        max_price: Optional[float] = None,
        auto_mark: bool = True,
    ) -> dict[str, list[dict[str, Any]]]:
        """Evaluate new and/or ending-soon auction alerts without duplicate notifications."""
        if not items:
            return {"new": [], "ending_soon": []}

        with self._get_conn() as conn:
            cur = conn.execute(
                """
                SELECT auction_id, alerted_new, alerted_ending_soon
                FROM seen_auctions
                WHERE job_id = ?
                """,
                (job_id,),
            )
            existing = {
                row[0]: {"alerted_new": bool(row[1]), "alerted_ending_soon": bool(row[2])}
                for row in cur.fetchall()
            }

        new_alerts: list[dict[str, Any]] = []
        ending_alerts: list[dict[str, Any]] = []
        now = time.time()
        rows_to_upsert: list[tuple] = []

        for item in items:
            if item.ended:
                continue
            prev = existing.get(item.auction_id)
            is_new = prev is None
            already_alerted_new = prev["alerted_new"] if prev else False
            already_alerted_ending = prev["alerted_ending_soon"] if prev else False

            mark_new = already_alerted_new
            mark_ending = already_alerted_ending

            # Price/bid eligibility for ending_soon alert
            within_price = max_price is None or (
                item.current_price_eur is not None and item.current_price_eur <= max_price
            )
            within_bids = max_bids is None or (
                item.bid_count is not None and item.bid_count <= max_bids
            )
            within_time = max_hours_remaining is None or (
                item.hours_remaining is not None and item.hours_remaining <= max_hours_remaining
            )

            if mode in ("new", "both") and is_new and within_price and within_bids:
                new_alerts.append({"alert_type": "new", "item": item.model_dump()})
                mark_new = True

            if (
                mode in ("ending_soon", "both")
                and not already_alerted_ending
                and within_time
                and within_price
                and within_bids
            ):
                ending_alerts.append({"alert_type": "ending_soon", "item": item.model_dump()})
                mark_ending = True

            rows_to_upsert.append(
                (
                    job_id,
                    item.auction_id,
                    item.title,
                    item.current_price_eur,
                    item.bid_count,
                    item.hours_remaining,
                    1 if (mark_new or is_new) else 0,
                    1 if mark_ending else 0,
                    now,
                    now,
                )
            )

        if auto_mark and rows_to_upsert:
            with self._get_conn() as conn:
                conn.executemany(
                    """
                    INSERT INTO seen_auctions (
                        job_id, auction_id, title, current_price_eur, bid_count,
                        hours_remaining, alerted_new, alerted_ending_soon,
                        first_seen_at, last_seen_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(job_id, auction_id) DO UPDATE SET
                        title = excluded.title,
                        current_price_eur = excluded.current_price_eur,
                        bid_count = excluded.bid_count,
                        hours_remaining = excluded.hours_remaining,
                        alerted_new = MAX(seen_auctions.alerted_new, excluded.alerted_new),
                        alerted_ending_soon = MAX(seen_auctions.alerted_ending_soon, excluded.alerted_ending_soon),
                        last_seen_at = excluded.last_seen_at
                    """,
                    rows_to_upsert,
                )
                conn.commit()

        return {"new": new_alerts, "ending_soon": ending_alerts}

    def reset_job(self, job_id: str) -> int:
        with self._get_conn() as conn:
            cur = conn.execute("DELETE FROM seen_auctions WHERE job_id = ?", (job_id,))
            conn.commit()
            return cur.rowcount

    def get_job_stats(self, job_id: str) -> dict[str, Any]:
        with self._get_conn() as conn:
            cur = conn.execute(
                "SELECT COUNT(*), MIN(first_seen_at), MAX(last_seen_at) FROM seen_auctions WHERE job_id = ?",
                (job_id,),
            )
            count, first_seen, last_seen = cur.fetchone()
            return {
                "job_id": job_id,
                "tracked_auctions": count or 0,
                "first_seen_timestamp": first_seen,
                "last_seen_timestamp": last_seen,
            }
