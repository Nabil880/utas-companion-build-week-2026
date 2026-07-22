Place the Moderation Form Word template here as:

  moderation_form_template.docx

Or set EXAM_MODERATION_MODERATION_FORM_DOCX_TEMPLATE_PATH to another path (relative to project root or absolute).

Use {{ placeholder_name }} placeholders as documented for the Exam Moderation Form DOCX export.

---

Place the ToS (Table of Specifications) Word template here as:

  tos_template.docx

Or set EXAM_MODERATION_TOS_DOCX_TEMPLATE_PATH to another path (relative to project root or absolute).

To render the ToS table as a real Word table (not plain text), put this placeholder
as its own paragraph where you want the table to appear:

  {{ tos_table }}

Older templates may still use {{ tos_table_block }} which inserts a text block instead.
