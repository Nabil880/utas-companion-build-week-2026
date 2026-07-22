"""
Handout text extraction + OpenRouter JSON audit (ported from legacy/streamlit/audit_handouts.py).
"""
from __future__ import annotations

import io
import json
import re
from typing import Any, Dict, List, Optional, Tuple, TypedDict

import requests
from django.conf import settings


class HandoutChunk(TypedDict):
    file: str
    unit: str
    heading: str
    text: str
    captions: List[str]
    category: str


_CAPTION_RE = re.compile(
    r"(?im)^\s*(figure|fig\.|table|eq\.|equation)\s*\d+" r"(\s*[:.\-–—]\s*.*)?$"
)


def _clean_text(s: str) -> str:
    if not s:
        return ""
    s = s.replace("\u00ad", "")
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def _first_nonempty_line(text: str) -> str:
    for line in (text or "").splitlines():
        s = line.strip()
        if s:
            return s[:200]
    return ""


def _extract_captions(text: str) -> List[str]:
    if not text:
        return []
    caps: List[str] = []
    for m in _CAPTION_RE.finditer(text):
        line = (m.group(0) or "").strip()
        if line and line not in caps:
            caps.append(line[:250])
    return caps


def parse_pdf_bytes(filename: str, data: bytes) -> List[HandoutChunk]:
    import pdfplumber

    out: List[HandoutChunk] = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for i, page in enumerate(pdf.pages):
            text = page.extract_text() or ""
            text = _clean_text(text)
            out.append(
                {
                    "file": filename,
                    "unit": f"page {i + 1}",
                    "heading": _first_nonempty_line(text),
                    "text": text,
                    "captions": _extract_captions(text),
                    "category": "",
                }
            )
    return out


def parse_pptx_bytes(filename: str, data: bytes) -> List[HandoutChunk]:
    from pptx import Presentation

    prs = Presentation(io.BytesIO(data))
    out: List[HandoutChunk] = []

    for idx, slide in enumerate(prs.slides, start=1):
        title = ""
        try:
            if slide.shapes.title and slide.shapes.title.text:
                title = slide.shapes.title.text.strip()
        except Exception:
            title = ""

        texts: List[str] = []
        for shape in slide.shapes:
            try:
                if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                    t = shape.text_frame.text
                    if t and t.strip():
                        texts.append(t.strip())
            except Exception:
                continue

        notes = ""
        try:
            if slide.has_notes_slide and slide.notes_slide and slide.notes_slide.notes_text_frame:
                notes = (slide.notes_slide.notes_text_frame.text or "").strip()
        except Exception:
            notes = ""

        full = "\n".join(texts)
        if notes:
            full = (full + "\n\n[NOTES]\n" + notes).strip()

        full = _clean_text(full)
        heading = title.strip() if title.strip() else _first_nonempty_line(full)

        out.append(
            {
                "file": filename,
                "unit": f"slide {idx}",
                "heading": heading,
                "text": full,
                "captions": _extract_captions(full),
                "category": "",
            }
        )

    return out


def parse_text_bytes(filename: str, data: bytes) -> List[HandoutChunk]:
    """Parse committed fictional/plain-text handouts as one source unit."""
    try:
        raw = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raw = data.decode("latin-1", errors="replace")
    text = _clean_text(raw)
    return [
        {
            "file": filename,
            "unit": "document",
            "heading": _first_nonempty_line(text),
            "text": text,
            "captions": _extract_captions(text),
            "category": "",
        }
    ]


def parse_uploaded_bytes(filename: str, data: bytes) -> List[HandoutChunk]:
    from pathlib import Path

    ext = Path(filename).suffix.lower()
    if ext == ".pdf":
        return parse_pdf_bytes(filename, data)
    if ext == ".pptx":
        return parse_pptx_bytes(filename, data)
    if ext in (".txt", ".md"):
        return parse_text_bytes(filename, data)
    if ext == ".ppt":
        return [
            {
                "file": filename,
                "unit": "file",
                "heading": "unsupported .ppt",
                "text": "Unsupported format: .ppt (please export/save as .pptx).",
                "captions": [],
                "category": "",
            }
        ]
    return [
        {
            "file": filename,
            "unit": "file",
            "heading": "unsupported",
            "text": f"Unsupported format: {ext}",
            "captions": [],
            "category": "",
        }
    ]


def build_corpus_from_uploads(uploaded: List[Tuple[str, bytes]]) -> List[HandoutChunk]:
    corpus: List[HandoutChunk] = []
    for filename, data in uploaded or []:
        corpus.extend(parse_uploaded_bytes(filename, data))
    return corpus


def _compact_chunk(c: HandoutChunk, max_chars: int = 2600) -> HandoutChunk:
    t = c.get("text", "") or ""
    if len(t) <= max_chars:
        return c
    head = t[: int(max_chars * 0.75)]
    tail = t[-int(max_chars * 0.2) :]
    t2 = (head + "\n...\n" + tail).strip()
    return {
        "file": c["file"],
        "unit": c["unit"],
        "heading": c.get("heading", "") or "",
        "text": t2,
        "captions": (c.get("captions") or [])[:15],
        "category": c.get("category", ""),
    }


def _flatten_weekly(draft_bundle: Dict[str, Any]) -> str:
    w = (draft_bundle or {}).get("weekly", {}) or {}
    theory = w.get("theory_rows", []) or []
    practical = w.get("practical_rows", []) or []

    def fmt(kind: str, rows: List[Dict[str, Any]]) -> List[str]:
        out = [f"[{kind}]"]
        for i, r in enumerate(rows, start=1):
            if not any((r.get(k) for k in ["week", "topic", "hours", "methods", "assessment", "clos", "gas"])):
                continue
            out.append(
                f"- Row {i}: week={r.get('week', '')}, hours={r.get('hours', '')}, "
                f"topic={r.get('topic', '')}, CLOs={r.get('clos', '')}, GAs={r.get('gas', '')}, "
                f"methods={r.get('methods', '')}, assessment={r.get('assessment', '')}"
            )
        return out

    lines = fmt("Theory", theory) + [""] + fmt("Practical", practical)
    return "\n".join(lines).strip()


AUDIT_SYSTEM_PROMPT = """You are an academic course handout auditor for UTAS.
You must output ONLY valid JSON matching the exact contract provided by the user.
Ground truth:
- Use the CDP snapshot (goals/CLOs/weekly topics/sources) as ground truth.
Evidence rules:
- Use ONLY the uploaded handouts as evidence; be conservative.
- Handouts may include:
  (A) current lecture handouts
  (B) optional lab/practical experiment handouts
  (C) optional previous semester versions of either/both
- If you cannot confidently support a judgement, set evidence="insufficient" and explain what is missing in remarks.
- When lab handouts are provided, treat them as evidence for the PRACTICAL portion of the CDP weekly distribution (practical rows, practical CLO/GA coverage, practical methods/assessment alignment).
Previous comparison:
- If previous handouts are provided, comment ONLY on observable differences; otherwise mark updated_vs_previous as not_applicable.
Output constraints:
- Never include markdown fences or extra commentary outside JSON.
- Keep evidence specific: mention file + unit (page/slide) and a short quote/summary pointer.
"""


def _tag_handout_corpus(corp: Optional[List[HandoutChunk]], cat: str) -> Optional[List[HandoutChunk]]:
    if not corp:
        return None
    out: List[HandoutChunk] = []
    for c in corp:
        cc = dict(c)
        cc["category"] = cat
        out.append(cc)  # type: ignore
    return out


def _cap_chunks(xs: List[HandoutChunk], max_n: int) -> List[HandoutChunk]:
    if len(xs) <= max_n:
        return xs
    head_n = max_n // 2
    tail_n = max_n - head_n
    return xs[:head_n] + xs[-tail_n:]


def _corpus_has_ext(chunks: Optional[List[HandoutChunk]], exts: Tuple[str, ...]) -> bool:
    if not chunks:
        return False
    for c in chunks:
        fn = (c.get("file") or "").lower()
        if any(fn.endswith(e) for e in exts):
            return True
    return False


def build_course_audit_ai_material_pack(
    cdp_bundle: Dict[str, Any],
    corpus: List[HandoutChunk],
    corpus_prev: Optional[List[HandoutChunk]] = None,
    corpus_lab_current: Optional[List[HandoutChunk]] = None,
    corpus_lab_previous: Optional[List[HandoutChunk]] = None,
    *,
    cap_current: int = 70,
    cap_previous: int = 50,
    compact_max_chars: int = 2600,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """
    Build CDP snapshot + compacted handout sections for Course Audit AI prompts.

    Larger ``cap_*`` values (used by CA-AI-2B v2) retain more pages/slides for multi-stage review.
    """
    course = (cdp_bundle or {}).get("course", {}) or {}
    doc = (cdp_bundle or {}).get("doc", {}) or {}
    semester = str(course.get("semester") or doc.get("semester") or "").strip()
    academic_year = str(course.get("academic_year") or doc.get("academic_year") or "").strip()
    lecturer_name = str(
        (cdp_bundle or {}).get("lecturer_name")
        or course.get("lecturer_name")
        or ""
    ).strip()

    cdp_snapshot: Dict[str, Any] = {
        "course_code": course.get("course_code", ""),
        "course_title": course.get("course_title", ""),
        "semester": semester,
        "academic_year": academic_year,
        "lecturer_name": lecturer_name,
        "goals": (cdp_bundle or {}).get("goals_text", "") or "",
        "clos": (cdp_bundle or {}).get("clos_table", "") or "",
        "weekly_topics": _flatten_weekly(cdp_bundle),
        "sources": (cdp_bundle or {}).get("sources_text", "") or "",
        "materials": {
            "has_ppt": _corpus_has_ext(corpus, (".pptx", ".ppt")),
            "has_pdf": _corpus_has_ext(corpus, (".pdf",)),
            "has_lab_manual": bool(corpus_lab_current),
        },
    }

    corpus_lecture_cur = _tag_handout_corpus(corpus, "lecture") or []
    corpus_lecture_prev = _tag_handout_corpus(corpus_prev, "lecture") if corpus_prev else None
    corpus_lab_cur = _tag_handout_corpus(corpus_lab_current, "lab") if corpus_lab_current else None
    corpus_lab_prev = _tag_handout_corpus(corpus_lab_previous, "lab") if corpus_lab_previous else None

    def _comp(c: HandoutChunk) -> HandoutChunk:
        return _compact_chunk(c, max_chars=compact_max_chars)

    current_compact = [_comp(c) for c in corpus_lecture_cur if (c.get("text") or "").strip()]
    current_compact = _cap_chunks(current_compact, cap_current)

    prev_compact = None
    if corpus_lecture_prev:
        prev_compact = [_comp(c) for c in corpus_lecture_prev if (c.get("text") or "").strip()]
        prev_compact = _cap_chunks(prev_compact, cap_previous)

    lab_current_compact = None
    if corpus_lab_cur:
        lab_current_compact = [_comp(c) for c in corpus_lab_cur if (c.get("text") or "").strip()]
        lab_current_compact = _cap_chunks(lab_current_compact, cap_current)

    lab_prev_compact = None
    if corpus_lab_prev:
        lab_prev_compact = [_comp(c) for c in corpus_lab_prev if (c.get("text") or "").strip()]
        lab_prev_compact = _cap_chunks(lab_prev_compact, cap_previous)

    sections: Dict[str, Any] = {
        "handouts_current": current_compact,
        "handouts_previous": prev_compact,
        "handouts_lab_current": lab_current_compact,
        "handouts_lab_previous": lab_prev_compact,
    }
    return cdp_snapshot, sections


def prepare_llm_payload(
    cdp_bundle: Dict[str, Any],
    corpus: List[HandoutChunk],
    corpus_prev: Optional[List[HandoutChunk]] = None,
    corpus_lab_current: Optional[List[HandoutChunk]] = None,
    corpus_lab_previous: Optional[List[HandoutChunk]] = None,
) -> Dict[str, Any]:
    cdp_snapshot, sections = build_course_audit_ai_material_pack(
        cdp_bundle,
        corpus,
        corpus_prev,
        corpus_lab_current,
        corpus_lab_previous,
        cap_current=70,
        cap_previous=50,
    )

    user_payload = {
        "cdp_snapshot": cdp_snapshot,
        **sections,
        "contract": {
            "pc_review": [
                {"criterion": "coverage_vs_outcomes", "rating": "below|meet|above", "evidence": "...", "remarks": "..."},
                {"criterion": "updated_vs_previous", "rating": "below|meet|above|not_applicable", "evidence": "...", "remarks": "..."},
                {"criterion": "innovative_methods", "rating": "below|meet|above", "evidence": "...", "remarks": "..."},
                {"criterion": "logical_sequence", "rating": "below|meet|above", "evidence": "...", "remarks": "..."},
            ],
            "cc_review": [
                {"criterion": "template_utilized", "yes_no": "yes|no", "evidence": "...", "remarks": "..."},
                {"criterion": "outcomes_per_chapter", "yes_no": "yes|no", "evidence": "...", "remarks": "..."},
                {"criterion": "numbering_structure", "yes_no": "yes|no", "evidence": "...", "remarks": "..."},
                {"criterion": "linguistic_clarity", "yes_no": "yes|no", "evidence": "...", "remarks": "..."},
                {"criterion": "organization", "yes_no": "yes|no", "evidence": "...", "remarks": "..."},
                {"criterion": "captions_present", "yes_no": "yes|no", "evidence": "...", "remarks": "..."},
                {"criterion": "proper_citation", "yes_no": "yes|no", "evidence": "...", "remarks": "..."},
                {"criterion": "relevant_references", "yes_no": "yes|no", "evidence": "...", "remarks": "..."},
            ],
            "overall_summary": "...",
            "action_items": ["..."],
            "trace": [
                {
                    "chunk": {"file": "...", "unit": "slide 7", "heading": "..."},
                    "highlights": ["..."],
                    "linked_criteria": ["coverage_vs_outcomes"],
                }
            ],
        },
    }

    user_prompt = (
        "Evaluate the course handouts against the CDP snapshot.\n"
        "Return ONLY JSON that matches the contract inside this payload.\n"
        "Use BOTH lecture handouts and (if provided) lab/practical experiment handouts as evidence.\n\n"
        + json.dumps(user_payload, ensure_ascii=False)
    )

    return {
        "system": AUDIT_SYSTEM_PROMPT,
        "user": user_prompt,
        "cdp_snapshot": cdp_snapshot,
    }


def _extract_json(text: str) -> Dict[str, Any]:
    s = (text or "").strip()
    if not s:
        raise ValueError("Empty model response.")
    if s[0] != "{":
        i = s.find("{")
        j = s.rfind("}")
        if i >= 0 and j > i:
            s = s[i : j + 1]
    return json.loads(s)


def run_handout_audit(
    payload: Dict[str, Any],
    api_key: str,
    model: str | None = None,
    app_url: str | None = None,
    app_title: str = "UTAS Companion",
    timeout_s: int = 120,
) -> Dict[str, Any]:
    if not api_key:
        raise RuntimeError("Missing OpenRouter API key (set OPENROUTER_API_KEY).")

    model = model or getattr(settings, "COURSE_AUDIT_AI_MODEL", "openrouter/auto")
    base = (getattr(settings, "OPENROUTER_API_BASE_URL", None) or "https://openrouter.ai/api/v1").rstrip("/")
    url = f"{base}/chat/completions"
    site = getattr(settings, "OPENROUTER_SITE_URL", None) or "http://localhost:8000"

    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": payload["system"]},
            {"role": "user", "content": payload["user"]},
        ],
        "temperature": 0.1,
        "max_tokens": 2400,
    }

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Referer": app_url or site,
        "X-Title": app_title,
    }

    r = requests.post(url, headers=headers, json=body, timeout=timeout_s)
    if r.status_code >= 400:
        raise RuntimeError(f"OpenRouter error {r.status_code}: {r.text[:4000]}")

    data = r.json()
    txt = (data.get("choices", [{}])[0].get("message", {}).get("content", ""))
    out = _extract_json(txt)

    out.setdefault("pc_review", [])
    out.setdefault("cc_review", [])
    out.setdefault("overall_summary", "")
    out.setdefault("action_items", [])
    out.setdefault("trace", [])
    return out
