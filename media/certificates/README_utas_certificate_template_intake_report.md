# UTAS Certificate Template Intake Report

## 1. Template Intake Report

Source set: UTAS Muscat / Department of Engineering & Technology / Electrical Electronics & Computer Engineering Unit certificate PDFs.

Observed common layout:
- A4 landscape certificate page.
- White background with faint geometric UTAS pattern.
- Oman Vision 2040 logo at the top-left.
- UTAS/Muscat logo block at the top-right.
- Three-line blue institutional header.
- Large orange certificate title.
- Centered recipient/participant/organization block.
- Centered recognition statement/body.
- Bottom signature block: HOU on left and HOD on right.

Observed certificate families:
1. Best Project certificate
2. Flexible Certificate of Appreciation
3. Guest Speaker / lecture certificate
4. Event Participation certificate
5. Organization / site-visit appreciation certificate

## 2. Placeholder Map

### Global placeholders
| Placeholder | Purpose | Type |
|---|---|---|
| `{{ certificate_title }}` | Certificate title, usually Certificate of Appreciation or Certificate of Participation | text |
| `{{ department }}` | Department name if header is made dynamic later | text |
| `{{ unit }}` | Full unit name if header is made dynamic later | text |
| `{{ unit_short_name }}` | Short unit reference, e.g. EECE Unit | text |
| `{{ campus }}` | Campus label, e.g. UTAS Muscat | text |
| `{{ certificate_date }}` | Display date printed on certificate | text |

### Best Project certificate
| Placeholder | Purpose | Type |
|---|---|---|
| `{{ recipient_name }}` | Student name | text |
| `{{ recognition_title }}` | Award/semester phrase | text |
| `{{ project_title }}` | Project title | text |
| `{{ level }}` | Level such as BACHELOR or ADVANCED DIPLOMA | text |
| `{{ specialization }}` | Specialization name | text |

### Flexible Appreciation certificate
| Placeholder | Purpose | Type |
|---|---|---|
| `{{ recipient_name }}` | Recipient name | text |
| `{{ recipient_affiliation }}` | Optional title/affiliation line | text |
| `{{ appreciation_body }}` | Full recognition paragraph/body | rich text or plain text |

### Guest Speaker certificate
| Placeholder | Purpose | Type |
|---|---|---|
| `{{ speaker_name }}` | Guest speaker name | text |
| `{{ speaker_affiliation }}` | Speaker position/organization | text |
| `{{ pronoun_possessive }}` | his/her/their | text |
| `{{ lecture_title }}` | Lecture/workshop/seminar title | text |
| `{{ audience }}` | Audience/program/students | text |
| `{{ event_date }}` | Event date inside the body | text |

### Event Participation certificate
| Placeholder | Purpose | Type |
|---|---|---|
| `{{ participant_name }}` | Participant name | text |
| `{{ participation_body }}` | Full participation recognition sentence/body | text |

### Organization Visit Appreciation certificate
| Placeholder | Purpose | Type |
|---|---|---|
| `{{ organization_unit }}` | Unit/division/team inside organization | text |
| `{{ organization_name }}` | Organization name | text |

## 3. Signature Placeholder Map

| Placeholder | Purpose | Type | Suggested render size |
|---|---|---|---|
| `{{ hou_signature }}` | HOU signature image | image/png | max 1.4 in wide x 0.45 in high |
| `{{ hou_name }}` | HOU name | text | normal text |
| `{{ hou_title }}` | HOU title | text | normal text |
| `{{ hod_signature }}` | HOD signature image | image/png | max 1.4 in wide x 0.45 in high |
| `{{ hod_name }}` | HOD name | text | normal text |
| `{{ hod_title }}` | HOD title | text | normal text |

Suggested defaults:
- `{{ hou_name }}` = Dr. Demo Unit Head
- `{{ hou_title }}` = HOU, Electrical Electronics & Computer Engineering Unit
- `{{ hod_name }}` = Dr. Demo Department Head
- `{{ hod_title }}` = HOD, Department of Engineering & Technology

## 4. DOCX Layout Reconstruction Plan

- Page size: A4 landscape.
- Background: full-page embedded image taken from the blank UTAS certificate background page.
- Header text: recreated as editable Word text in blue.
- Certificate title: editable placeholder in orange.
- Main content: editable Word paragraphs with placeholders.
- Signatures: two-column bottom block with image placeholders and name/title placeholders.
- No dynamic table/loop is required for individual certificate output.
- For batch generation, the app should repeat the template once per recipient record, producing one DOCX/PDF per record or one merged PDF.

## 5. Assets Needed

Already embedded:
- Full-page UTAS certificate background image.

Optional for higher fidelity:
- Official high-resolution UTAS logo.
- Official Muscat branch mark.
- Official Oman Vision 2040 logo.
- Official faint-pattern background as a vector or high-resolution image.
- Stored HOU/HOD signature PNGs from UTAS Companion.

## 6. Manual Word Adjustment Checklist

- Open each DOCX in Microsoft Word.
- Confirm page size is A4 landscape.
- Confirm logos/background appear behind all text.
- Replace `{{ certificate_title }}` with the required static title or keep it dynamic.
- Check long names and long lecture/project titles for wrapping.
- For long body paragraphs, reduce font size by 1-2 pt if needed.
- Confirm signature placeholders are replaced by PNG images and do not overlap names.
- Export a sample PDF from Word and compare against the official PDF.

## 7. Final Placeholder Contract

The JSON contract file in this package lists each DOCX template, placeholders, field types, recommended defaults, and implementation notes.

## 8. App Integration Notes

- The templates use literal double-curly placeholders in lowercase snake_case.
- Signature placeholders should be treated as image placeholders, not typed text, during final rendering.
- For optional fields such as `{{ recipient_affiliation }}`, remove the line if the field is blank.
- For `{{ appreciation_body }}` and `{{ participation_body }}`, allow multi-line wrapping.
- For batch certificate generation, use one row/record per recipient and render each certificate from the matching template.
