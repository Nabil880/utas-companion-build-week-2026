# Git context — sanitized demo fixture

- **Repo root:** `/demo/utascompanion_starter`
- **Branch:** `demo/fix-required-example`
- **HEAD:** `fixreq0000000000000000000000000000000001`
- **Working tree:** clean

## Changed files

- `M` apps/advising/views.py
- `M` templates/advising/advisory_audit_run_detail.html

## Untracked files (respecting .gitignore)

_None._

## Diff stat

```
 apps/advising/views.py                              | 2 +-
 templates/advising/advisory_audit_run_detail.html   | 2 +-
 2 files changed, 2 insertions(+), 2 deletions(-)
```

## Truncated diff (relevant paths)

```diff
diff --git a/templates/advising/advisory_audit_run_detail.html b/templates/advising/advisory_audit_run_detail.html
--- a/templates/advising/advisory_audit_run_detail.html
+++ b/templates/advising/advisory_audit_run_detail.html
@@ -1,5 +1,5 @@
-        <span class="badge">Returned</span>
+        <span class="badge">Action needed</span>
```
