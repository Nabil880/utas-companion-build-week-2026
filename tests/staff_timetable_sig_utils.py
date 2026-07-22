"""Shared signature fixtures for Staff Timetable tests (H2B-H)."""

from __future__ import annotations

import base64

from django.core.files.base import ContentFile

# 1x1 PNG
MIN_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
MIN_PNG_BYTES = base64.b64decode(MIN_PNG_B64)
# Minimal JPEG (1x1)
MIN_JPG_BYTES = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0a"
    "HBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwhMjIyMjIy"
    "MjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjL/wAARCAABAAEDASIA"
    "AhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAn/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QAFQEB"
    "AQAAAAAAAAAAAAAAAAAAAAX/xAAUEQEAAAAAAAAAAAAAAAAAAAAA/9oADAMBAAIQAxAAAAGfAP/E"
    "ABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAQUCf//EABQRAQAAAAAAAAAAAAAAAAAAAAD/2gAI"
    "AQMBAT8Bf//EABQRAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQIBAT8Bf//Z"
)

DRAWN_SIGNATURE_DATA_URL = f"data:image/png;base64,{MIN_PNG_B64}"


def staff_tt_signature_file(name: str = "signature.png") -> ContentFile:
    return ContentFile(MIN_PNG_BYTES, name=name)


def staff_tt_jpg_signature_file(name: str = "signature.jpg") -> ContentFile:
    return ContentFile(MIN_JPG_BYTES, name=name)
