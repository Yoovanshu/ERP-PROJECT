"""A small per-visitor limit for public forms (grievances, document checks), kept in the cache.

    from core import throttle
    if throttle.too_many(request, "grievance", limit=8, seconds=3600):
        ...  # show "Please wait" instead of doing the work

The counting is in core/ratelimit.py (shared cache, atomic). Sign-in limits are there too, not here.
"""
from . import ratelimit
from .audit import client_network


def too_many(request, bucket, limit, seconds=600):
    """Count one use of `bucket` by this visitor. True once they go past `limit` uses in `seconds`."""
    key = f"throttle:{bucket}:{client_network(request) or 'unknown'}"
    return ratelimit.hit(key, seconds) > limit
