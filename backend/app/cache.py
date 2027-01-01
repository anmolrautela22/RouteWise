"""Exact-prompt cache: Redis when REDIS_URL is set, in-memory otherwise."""
import hashlib
import json

from .config import settings


def cache_key(project_id, prompt, tier="auto"):
    # Tier is part of the key: a cheap-tier cached answer must never be
    # served to a caller who explicitly asked for the strong tier.
    return "rw:chat:" + hashlib.sha256(
        f"{project_id}:{tier}:{prompt}".encode()).hexdigest()


class MemoryCache:
    mode = "memory"

    def __init__(self):
        self.store = {}

    def get(self, key):
        value = self.store.get(key)
        return json.loads(value) if value else None

    def set(self, key, value):
        self.store[key] = json.dumps(value)

    def clear(self):
        self.store.clear()


class RedisCache:
    mode = "redis"

    def __init__(self, url):
        import redis
        self.client = redis.Redis.from_url(url, decode_responses=True,
                                           socket_connect_timeout=2)

    def get(self, key):
        value = self.client.get(key)
        return json.loads(value) if value else None

    def set(self, key, value):
        self.client.set(key, json.dumps(value), ex=3600)

    def clear(self):
        for key in self.client.scan_iter("rw:chat:*"):
            self.client.delete(key)


def build_cache():
    if settings.redis_url:
        try:
            cache = RedisCache(settings.redis_url)
            cache.client.ping()
            return cache
        except Exception:
            pass  # fall back to in-memory; cache must never break routing
    return MemoryCache()


cache = build_cache()
