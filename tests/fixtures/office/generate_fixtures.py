"""Regenerate visual fixtures; requires python-docx, python-pptx, openpyxl, Pillow."""
from pathlib import Path
import hashlib
import json

from PIL import Image, ImageDraw, ImageFont
from docx import Document
from docx.shared import Inches as WordInches
from pptx import Presentation
from pptx.util import Inches, Pt
from openpyxl import Workbook
from openpyxl.drawing.image import Image as SheetImage
from openpyxl.drawing.spreadsheet_drawing import (
    AbsoluteAnchor, AnchorMarker, OneCellAnchor, TwoCellAnchor,
)
from openpyxl.drawing.xdr import XDRPoint2D, XDRPositiveSize2D
from openpyxl.styles import Font, PatternFill
from openpyxl.utils.units import pixels_to_EMU

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / 'assets'
ASSETS.mkdir(exist_ok=True)
LABELS = {
    'A': ('#2563eb', 'BLUE CIRCLE', 'Start: collect documents'),
    'B': ('#dc2626', 'RED TRIANGLE', 'Review: check image content'),
    'C': ('#15803d', 'GREEN SQUARE', 'Done: publish Markdown'),
}
assets = {}
for key, (color, label, caption) in LABELS.items():
    canvas = Image.new('RGB', (640, 300), '#f8fafc')
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((3, 3, 636, 296), radius=18, outline=color, width=6)
    if key == 'A':
        draw.ellipse((35, 85, 165, 215), fill=color)
    elif key == 'B':
        draw.polygon([(100, 75), (30, 220), (170, 220)], fill=color)
    else:
        draw.rectangle((35, 85, 165, 215), fill=color)
    draw.text((195, 55), f'IMAGE {key}', font=ImageFont.load_default(size=36), fill=color)
    draw.text((195, 115), label, font=ImageFont.load_default(size=27), fill='#0f172a')
    draw.text((195, 175), caption, font=ImageFont.load_default(size=20), fill='#334155')
    path = ASSETS / f'image-{key.lower()}.png'
    canvas.save(path)
    assets[key] = path

manifest = {'assets': {}, 'documents': {}}
for key, path in assets.items():
    manifest['assets'][key] = {
        'path': str(path.relative_to(ROOT)),
        'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
        'mime': 'image/png',
        'stub_description': f'Image {key}: {LABELS[key][1].lower()}. {LABELS[key][2]}.',
    }

# DOCX: logical order is deliberate; no physical page numbering is assumed.
doc = Document()
doc.add_heading('Issue 9 — Word image extraction', 0)
doc.add_paragraph('Expected: five image occurrences, three unique assets. Images contain text that conversion must recover through descriptions.')
word_occurrences = []
def word_picture(paragraph, key, context, width=3.8):
    picture = paragraph.add_run().add_picture(str(assets[key]), width=WordInches(width))
    picture._inline.docPr.set('descr', f'Image {key}: {LABELS[key][1]}')
    word_occurrences.append({'asset': key, 'context': context, 'order': len(word_occurrences) + 1})

doc.add_heading('1. Ordinary images and repeated content', 1)
doc.add_paragraph('BEFORE-A: this sentence must remain before the first picture.')
word_picture(doc.add_paragraph(), 'A', 'paragraph')
doc.add_paragraph('BETWEEN-A-B: text between pictures must survive.')
word_picture(doc.add_paragraph(), 'B', 'paragraph')
doc.add_paragraph('REPEAT-A: the next picture is byte-identical to the first, but its position must remain.')
word_picture(doc.add_paragraph(), 'A', 'paragraph, repeated A')
doc.add_heading('2. Image inside a table cell', 1)
table = doc.add_table(rows=2, cols=2)
table.style = 'Table Grid'
table.cell(0, 0).text = 'Case'
table.cell(0, 1).text = 'Picture and surrounding text'
table.cell(1, 0).text = 'TABLE-C'
cell = table.cell(1, 1)
cell.text = 'Before table image.'
word_picture(cell.paragraphs[0], 'C', 'table cell', 2.3)
cell.paragraphs[0].add_run(' After table image.')
heading = doc.add_heading('3. HEADING-B: ', 2)
word_picture(heading, 'B', 'heading, repeated B', 1.6)
doc.add_paragraph('END-DOCX: final text must survive.')
doc.save(ROOT / 'embedded-images.docx')
manifest['documents']['embedded-images.docx'] = {'unique_assets': 3, 'occurrences': word_occurrences}

# PPTX: explicit group containing two real picture shapes.
prs = Presentation()
prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
ppt_occurrences = []
def textbox(slide, text, x, y, width=12, size=22):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(width), Inches(0.8))
    box.text_frame.paragraphs[0].text = text
    box.text_frame.paragraphs[0].font.size = Pt(size)

def slide_picture(shapes, key, x, y, slide, context, width=5.3):
    picture = shapes.add_picture(str(assets[key]), Inches(x), Inches(y), width=Inches(width))
    picture.name = f'Image {key}'
    picture._element.nvPicPr.cNvPr.set('descr', f'Image {key}: {LABELS[key][1]}')
    ppt_occurrences.append({'asset': key, 'slide': slide, 'context': context})

slide = prs.slides.add_slide(prs.slide_layouts[6])
textbox(slide, 'Issue 9 — PowerPoint image extraction', .6, .4, size=30)
textbox(slide, 'Slide 1: two distinct pictures. Text and slide boundaries must survive.', .6, 1.3)
slide_picture(slide.shapes, 'A', .6, 2.5, 1, 'picture')
slide_picture(slide.shapes, 'B', 7, 2.5, 1, 'picture')
textbox(slide, 'Six occurrences across three slides; only three unique image assets.', .6, 6.3)
slide = prs.slides.add_slide(prs.slide_layouts[6])
textbox(slide, 'Slide 2 — repeated A, grouped B and C', .6, .4, size=30)
slide_picture(slide.shapes, 'A', .6, 1.5, 2, 'repeated picture', 4)
group = slide.shapes.add_group_shape()
slide_picture(group.shapes, 'B', 6, 1.5, 2, 'grouped picture', 4.5)
slide_picture(group.shapes, 'C', 6, 4.2, 2, 'grouped picture', 4.5)
textbox(slide, 'The two pictures at right form one group.', .6, 5.5, width=5, size=18)
slide = prs.slides.add_slide(prs.slide_layouts[6])
slide_picture(slide.shapes, 'C', 2.4, 1.7, 3, 'image-only slide', 8.5)
prs.save(ROOT / 'embedded-images.pptx')
manifest['documents']['embedded-images.pptx'] = {'unique_assets': 3, 'occurrences': ppt_occurrences}

# XLSX: each anchor variant plus a genuinely image-only worksheet.
wb = Workbook()
wb.remove(wb.active)
sheet_occurrences = []
def worksheet(name, rows):
    ws = wb.create_sheet(name)
    for row in rows:
        ws.append(row)
    for col in 'ABCDEFGHIJ':
        ws.column_dimensions[col].width = 12
    for row in range(1, 40):
        ws.row_dimensions[row].height = 20
    if rows:
        for cell in ws[1]:
            cell.font = Font(bold=True, color='FFFFFF')
            cell.fill = PatternFill('solid', fgColor='1E3A5F')
    return ws

def sheet_picture(ws, key, anchor, kind, cell=None):
    pic = SheetImage(str(assets[key]))
    pic.width, pic.height = 384, 180
    pic.anchor = anchor
    ws.add_image(pic)
    sheet_occurrences.append({'asset': key, 'worksheet': ws.title, 'anchor_type': kind, 'cell': cell})

extent = lambda: XDRPositiveSize2D(pixels_to_EMU(384), pixels_to_EMU(180))
ws = worksheet('Overview', [('Case', 'Expected'), ('TABLE', 'Keep these cells and both pictures')])
sheet_picture(ws, 'A', OneCellAnchor(_from=AnchorMarker(col=2, row=3), ext=extent()), 'oneCellAnchor', 'C4')
sheet_picture(ws, 'B', TwoCellAnchor(_from=AnchorMarker(col=2, row=17), to=AnchorMarker(col=7, row=26)), 'twoCellAnchor', 'C18')
ws = worksheet('Repeated assets', [('Case', 'Expected'), ('REPEAT', 'A repeats from Overview; C uses an absolute anchor')])
sheet_picture(ws, 'A', OneCellAnchor(_from=AnchorMarker(col=2, row=3), ext=extent()), 'oneCellAnchor', 'C4')
sheet_picture(ws, 'C', AbsoluteAnchor(pos=XDRPoint2D(pixels_to_EMU(190), pixels_to_EMU(455)), ext=extent()), 'absoluteAnchor')
ws = worksheet('Image only', [])
sheet_picture(ws, 'C', OneCellAnchor(_from=AnchorMarker(col=2, row=3), ext=extent()), 'oneCellAnchor', 'C4')
wb.save(ROOT / 'embedded-images.xlsx')
manifest['documents']['embedded-images.xlsx'] = {'unique_assets': 3, 'occurrences': sheet_occurrences}
(ROOT / 'expected-images.json').write_text(json.dumps(manifest, indent=2) + '\n')
print('Created three Office fixtures, three PNG assets, and expected-images.json')
