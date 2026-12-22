"""Lists of things a role can be limited to (programmes, batches, bodies, halls).

Core does not import feature modules, so each module registers its own list:

    # modules/academics/module.py
    from core import scopes

    @scopes.provide("programme")
    def programme_choices():
        return [(str(p.id), p.short_name) for p in Programme.objects.all()]

The Settings pages then show the right dropdown for each scope type.
"""
_providers = {}


def provide(scope_type):
    def decorator(fn):
        _providers[scope_type] = fn
        return fn

    return decorator


def choices(scope_type):
    fn = _providers.get(scope_type)
    if fn is None:
        return []
    try:
        return list(fn())
    except Exception:  # tables may not exist yet during the first migrate
        return []


def label(scope_type, scope_id):
    if not scope_id:
        return ""
    return dict(choices(scope_type)).get(str(scope_id), str(scope_id))


def available_types():
    return sorted(_providers)
