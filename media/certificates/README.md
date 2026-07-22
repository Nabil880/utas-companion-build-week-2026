# Certificate media (UTAS Companion)

Place **Template Factory** certificate `.docx` files under `templates/` (see `templates/README.md`).

Generated outputs are stored under `certificates/generated/` via Django `FileField` paths — do not commit generated files to git.

Use `MEDIA_ROOT`-relative paths only in code (never hardcode host paths like `C:\Users\...`).
