"""The public check of a document (/verify/). Rules and what may be shown live in verification.py."""
from django.shortcuts import get_object_or_404, render

from core import throttle

from . import verification
from .models import IssuedDocument


def verify(request):
    """The manual form: serial number plus verification code. A serial number alone shows nothing about anyone."""
    serial, code = request.GET.get("serial", "").strip(), request.GET.get("code", "").strip()
    context = {"serial": serial, "code": code, "searched": bool(serial or code)}
    if serial or code:
        if throttle.too_many(request, "verify", limit=60):
            context["limited"] = True
        elif not verification.clean_code(code):
            context["need_code"] = True
        else:
            doc = verification.lookup(serial, code)
            context["facts"] = verification.public_facts(doc) if doc else None
    return render(request, "services/verify.html", context)


def verify_token(request, token):
    """The page a QR code or the printed link opens. The long random token is the proof that the visitor holds the document."""
    doc = get_object_or_404(IssuedDocument, verify_token=token)
    return render(request, "services/verify.html", {"facts": verification.public_facts(doc), "searched": True, "serial": doc.serial_no,
                                                    "scanned": True})
