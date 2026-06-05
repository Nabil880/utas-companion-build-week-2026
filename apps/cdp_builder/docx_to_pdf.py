"""
Convert CDP DOCX bytes to PDF using LibreOffice headless (same layout as Word).

Requires LibreOffice on the server: install libreoffice-writer (Linux/Docker)
or LibreOffice for Windows, and ensure soffice is on PATH, or set CDP_SOFFICE_PATH.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import tempfile

from django.conf import settings

logger = logging.getLogger(__name__)


def _windows_libreoffice_soffice_paths():
    out: list[str] = []
    bases: list[str] = []
    for key in ("ProgramFiles", "ProgramFiles(x86)"):
        v = os.environ.get(key)
        if v:
            bases.append(v)
    bases.extend([r"C:\Program Files", r"C:\Program Files (x86)"])
    seen_bases: set[str] = set()
    for base in bases:
        if not base or base in seen_bases or not os.path.isdir(base):
            continue
        seen_bases.add(base)
        try:
            for name in os.listdir(base):
                if not name.lower().startswith("libreoffice"):
                    continue
                candidate = os.path.join(base, name, "program", "soffice.exe")
                if os.path.isfile(candidate):
                    out.append(candidate)
        except OSError:
            continue
    return out


def _resolve_soffice_executable() -> str | None:
    configured = getattr(settings, "CDP_SOFFICE_PATH", None) or os.environ.get("CDP_SOFFICE_PATH")
    if configured:
        configured = configured.strip().strip('"')
        if os.path.isfile(configured):
            return configured

    for name in ("soffice", "soffice.exe", "libreoffice", "libreoffice.exe"):
        path = shutil.which(name)
        if path and os.path.isfile(path):
            return path

    if sys.platform == "win32":
        for candidate in _windows_libreoffice_soffice_paths():
            return candidate

    return None


def docx_bytes_to_pdf(docx_bytes: bytes) -> bytes:
    soffice = _resolve_soffice_executable()
    if not soffice:
        raise RuntimeError(
            "PDF export needs LibreOffice. Install LibreOffice and add it to PATH, "
            "or set CDP_SOFFICE_PATH to the full path of soffice.exe (Windows) or soffice (Linux). "
            "On Docker: apt-get install -y libreoffice-writer."
        )

    with tempfile.TemporaryDirectory(prefix="cdp_pdf_") as tmp:
        docx_path = os.path.join(tmp, "cdp.docx")
        with open(docx_path, "wb") as f:
            f.write(docx_bytes)

        cmd = [
            soffice,
            "--headless",
            "--nologo",
            "--nofirststartwizard",
            "--convert-to",
            "pdf",
            "--outdir",
            tmp,
            docx_path,
        ]
        try:
            completed = subprocess.run(
                cmd,
                check=False,
                timeout=int(getattr(settings, "CDP_SOFFICE_CONVERT_TIMEOUT_SEC", 120)),
                capture_output=True,
                text=True,
            )
        except subprocess.TimeoutExpired as e:
            raise RuntimeError(
                "LibreOffice PDF conversion timed out. Try again or increase CDP_SOFFICE_CONVERT_TIMEOUT_SEC."
            ) from e
        except OSError as e:
            raise RuntimeError(f"Could not run LibreOffice ({soffice}): {e}") from e

        pdf_path = os.path.join(tmp, "cdp.pdf")
        if completed.returncode != 0 or not os.path.isfile(pdf_path):
            err = (completed.stderr or completed.stdout or "").strip()
            logger.warning("LibreOffice PDF conversion failed: rc=%s stderr=%s", completed.returncode, err[:2000])
            raise RuntimeError(
                "LibreOffice could not produce a PDF. " + (f"Details: {err[:500]}" if err else "Check server logs.")
            )

        with open(pdf_path, "rb") as f:
            return f.read()
