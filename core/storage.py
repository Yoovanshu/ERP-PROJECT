"""Where private uploads live.

They sit outside MEDIA_ROOT so the web server never serves them directly; every
download goes through core.views.stored_file, which checks permission first.
"""
from django.conf import settings
from django.core.files.storage import FileSystemStorage


def private_storage():
    """Callable storage (Django evaluates it when models load)."""
    return FileSystemStorage(location=settings.PRIVATE_MEDIA_ROOT, base_url=None)
