"""The sealed folder: where the files of an anonymised person go. Nothing is served from it.

When a person's personal data is anonymised (core/personal_data.py) their files cannot stay where people can reach them, and the
project's rule is never to delete. So each file moves to `PRIVATE_MEDIA_ROOT/sealed/`, and its `StoredFile` row is kept with the
owner cleared, `restricted` set and a neutral name. A sealed file is never opened through `/files/<id>/` by anyone (`StoredFile.access_for`
refuses it), and the web server never serves the folder. Only someone with access to the server's disk can read it, for example to
answer a legal order. Whether the university must keep, hand over or destroy such files is an open question for its lawyer.

A move cannot be undone by a database rollback, so it is done in two steps: the file is COPIED into the sealed folder at once, and the
old copy is removed only after the transaction has committed. If anything fails in between, the old file is still where the record
expects it and the extra copy in the sealed folder is harmless. A crash after the commit but before the removal leaves an old copy that
no record points at.

    seal_stored_file(stored)        a private upload (receipt, scan, photo)
    seal_media_file(field_file)     a public upload held in a file column (the faculty photo): it leaves the public folder, and so do its
                                    thumbnails (core/thumbs.py), which are copies of the same personal data
"""
import logging
import mimetypes
import shutil
import uuid
from pathlib import Path

from django.conf import settings
from django.db import transaction

from . import thumbs

logger = logging.getLogger("fcb.personal_data")
SEALED_FOLDER = "sealed"


def is_sealed_name(name):
    """True when a stored file name lies in the sealed folder."""
    return str(name or "").replace("\\", "/").startswith(f"{SEALED_FOLDER}/")


def neutral_name(name, fallback=""):
    """A file name with nothing of the person in it: "file" and the extension of the original ("Asha_Rao_Receipt.PDF" becomes "file.pdf")."""
    suffix = Path(str(name or "")).suffix.lower() or fallback
    return f"file{suffix}"


def sealed_root():
    """The sealed folder on disk (made when first needed)."""
    return Path(settings.PRIVATE_MEDIA_ROOT) / SEALED_FOLDER


def _remove_old_copy(source):
    """After the commit: take the old copy away, so the file exists only in the sealed folder. A file that is gone or in use is only logged."""
    try:
        Path(source).unlink()
    except FileNotFoundError:
        pass
    except OSError:
        logger.warning("The old copy of a sealed file could not be removed (a %s file in the folder %s)", Path(source).suffix, Path(source).parent.name)


def _move_into_sealed(source, extension):
    """Copy one file into the sealed folder under a fresh random name and arrange for the old copy to go once the transaction commits.
    Returns the new name relative to PRIVATE_MEDIA_ROOT.

    A file that is no longer on disk is logged and still gets a sealed name, so the row says it is sealed."""
    name = f"{SEALED_FOLDER}/{uuid.uuid4().hex}{extension}"
    target = Path(settings.PRIVATE_MEDIA_ROOT) / name
    if source is not None and Path(source).exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(source), str(target))
        transaction.on_commit(lambda: _remove_old_copy(source))
    else:
        logger.warning("A file to be sealed was not on disk (a %s file in the folder %s)", Path(source).suffix if source else "", Path(source).parent.name if source else "")
    return name


def seal_stored_file(stored):
    """Seal one private upload. Returns True when it changed, False when it was sealed already.

    The file moves to the sealed folder, the row keeps its place in every table that points at it, the owner is cleared, the row is
    marked `restricted` and the file name shown to people is replaced by a neutral one. Nothing is deleted. Safe to run twice."""
    if is_sealed_name(stored.file.name):
        return False
    from .models import StoredFile

    extension = Path(stored.file.name or "").suffix.lower()
    source = stored.file.storage.path(stored.file.name) if stored.file.name else None
    new_name = _move_into_sealed(source, extension)
    shown = neutral_name(stored.original_name, extension)
    StoredFile.objects.filter(pk=stored.pk).update(file=new_name, owner=None, restricted=True, original_name=shown)
    stored.file.name, stored.owner, stored.restricted, stored.original_name = new_name, None, True, shown
    return True


def seal_media_file(field_file):
    """Move a public upload (a file column such as `Faculty.photo`) into the sealed folder. Returns True when there was a file to move.

    The caller clears the column afterwards. The old public copy is gone from the public folder, so it can no longer be reached by its address."""
    if not field_file or not field_file.name:
        return False
    source = field_file.storage.path(field_file.name)
    _move_into_sealed(source, Path(field_file.name).suffix.lower())
    for small in thumbs.thumbnail_paths(field_file.name, field_file.storage):  # the small copies the pages show are the same face: they go too
        _move_into_sealed(small, ".webp")
    return True


def file_entry(stored):
    """How a private upload appears in a person's download: its name, kind, date and the link they can open it by. A sealed file has no link."""
    from django.urls import reverse

    entry = {"name": stored.original_name, "kind": stored.mime, "date": stored.created_at.date().isoformat()}
    if is_sealed_name(stored.file.name):
        entry["sealed"] = True
    else:
        entry["download"] = reverse("core:stored_file", args=[stored.pk])
    return entry


def media_entry(field_file):
    """How a public upload held in a file column appears in a person's download."""
    name = Path(field_file.name).name
    return {"name": name, "kind": mimetypes.guess_type(name)[0] or "", "download": field_file.url}
