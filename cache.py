"""
cache.py — JSON file cache with TTL support.
Single source of truth for all cached data across the pipeline.
"""
import json
import logging
import os
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)

CACHE_FILE = os.path.join(os.path.dirname(__file__), "cache", "job_cache.json")
_cache: dict = {}


def load_cache():
    global _cache
    os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r") as f:
                _cache = json.load(f)
            logger.info(f"Cache loaded: {len(_cache)} entries from {CACHE_FILE}")
        except Exception as e:
            logger.warning(f"Failed to load cache ({e}). Starting fresh.")
            _cache = {}
    else:
        logger.info("No cache file found. Starting fresh.")
        _cache = {}


def save_cache():
    try:
        os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
        with open(CACHE_FILE, "w") as f:
            json.dump(_cache, f, indent=2, default=str)
        logger.info(f"Cache saved: {len(_cache)} entries to {CACHE_FILE}")
    except Exception as e:
        logger.warning(f"Failed to save cache: {e}")


def is_expired(entry: dict) -> bool:
    try:
        expires_at = datetime.fromisoformat(entry["expires_at"])
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) > expires_at
    except Exception:
        return True


def get_cached(key: str):
    entry = _cache.get(key)
    if entry is None:
        return None
    if is_expired(entry):
        del _cache[key]
        return None
    return entry.get("value")


def set_cached(key: str, value, ttl_hours: float):
    expires_at = datetime.now(timezone.utc) + timedelta(hours=ttl_hours)
    _cache[key] = {
        "value": value,
        "expires_at": expires_at.isoformat(),
    }
