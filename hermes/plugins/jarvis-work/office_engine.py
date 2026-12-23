"""Render and re-open a native file in the dedicated office environment."""
from pathlib import Path
import hashlib
import json
import math
import sys
import textwrap
from io import BytesIO
from xml.sax.saxutils import escape

NAVY="142E47"
TEAL="087B76"
LIGHT="EDF6F5"
INK="243C4E"
MUTED="526C7D"


def parse(d):
    def line(x,n):
        if not isinstance(x,str) or not x.strip() or len(x)>n:
            raise ValueError("Missing or oversized text")
        return " ".join(x.split())
    title=line(d["title"],90)
    subtitle=line(d.get("subtitle","Prepared by Q"),140)
    sections=[(line(s["heading"],85),line(s["text"],3000)) for s in d.get("sections",[])]
    sources=[line(x,340) for x in d.get("sources",[])]
    if not sections or len(sections)>50 or len(sources)>60:
        raise ValueError("Provide 1–50 sections")
    return title,subtitle,sections,sources


def xlsx(d):
    from openpyxl import Workbook,load_workbook
    from openpyxl.styles import Font,PatternFill,Alignment
    from openpyxl.utils import get_column_letter as col
    from openpyxl.worksheet.table import Table,TableStyleInfo
    title,sub,parts,sources=parse(d)
    heads=d["headers"]
    rows=d["rows"]
    if not 1<=len(rows)<=5000 or not 1<=len(heads)<=36 or any(len(r)!=len(heads) for r in rows):
        raise ValueError("Table dimensions")
    if not all(isinstance(h,str) and h.strip() for h in heads) or len(set(h.strip().lower() for h in heads))!=len(heads):
        raise ValueError("Headers must be unique")
    if d.get("expected_rows",len(rows))!=len(rows):
        raise ValueError("Row count mismatch")
    book=Workbook()
    note=book.active
    note.title="Brief"
    table=book.create_sheet("Data")
    for sheet in book:
        sheet.sheet_view.showGridLines=False
        sheet.sheet_properties.pageSetUpPr.fitToPage=True
        sheet.page_setup.fitToWidth=1
        sheet.page_setup.fitToHeight=0
        sheet.sheet_properties.tabColor=TEAL if sheet==note else NAVY
    def put(sheet,r,c,v,color=INK,bold=False,size=11,bg=None):
        if not isinstance(v,(str,int,float,type(None))) or isinstance(v,float) and not math.isfinite(v):
            raise ValueError("Cell type")
        if isinstance(v,str) and len(v)>4000:
            raise ValueError("Cell too long")
        cell=sheet.cell(r,c,v)
        if isinstance(v,str):
            cell.data_type="s"
        cell.font=Font(name="Calibri",size=size,color=color,bold=bold)
        cell.alignment=Alignment(vertical="center",wrap_text=True,indent=1)
        if bg:
            cell.fill=PatternFill("solid",fgColor=bg)
    note.column_dimensions["A"].width=105
    put(note,1,1,title,"FFFFFF",True,20,NAVY)
    note.row_dimensions[1].height=70
    put(note,2,1,sub,TEAL,True)
    note.row_dimensions[2].height=45
    put(note,3,1,f"{len(rows):,} records    /    {len(heads)} columns    /    See Data for the complete table",MUTED)
    note.row_dimensions[3].height=30
    k=5
    for head,body in parts+[("Sources",s) for s in sources]:
        put(note,k,1,head,NAVY,True,13,LIGHT)
        note.row_dimensions[k].height=42
        for chunk in textwrap.wrap(body,900):
            k+=1
            put(note,k,1,chunk)
            note.row_dimensions[k].height=22*(1+len(textwrap.wrap(chunk,85)))
        k+=2
    table.freeze_panes="B2"
    table.print_title_rows="1:1"
    widths=[max(16,min(52,max(len(str(r[i])) for r in [heads,*rows])+6)) for i in range(len(heads))]
    for i,width in enumerate(widths,1):
        table.column_dimensions[col(i)].width=width
    for ri,row in enumerate([heads,*rows],1):
        table.row_dimensions[ri].height=min(405,20+16*max(len(textwrap.wrap(str(x),max(8,widths[i]-5))) for i,x in enumerate(row)))
        for ci,v in enumerate(row,1):
            put(table,ri,ci,v,"FFFFFF" if ri==1 else INK,ri==1,11,NAVY if ri==1 else LIGHT if ri%2==0 else "FFFFFF")
    t=Table(displayName="Records",ref=f"A1:{col(len(heads))}{len(rows)+1}")
    t.tableStyleInfo=TableStyleInfo(name="TableStyleMedium2",showRowStripes=True)
    table.add_table(t)
    buf=BytesIO()
    book.save(buf)
    test=load_workbook(BytesIO(buf.getvalue()),read_only=True)
    for before,after in zip([heads,*rows],test["Data"].iter_rows(),strict=True):
        if any(c.data_type=="f" or c.value!=(None if v=="" else v) for v,c in zip(before,after,strict=True)):
            raise ValueError("Workbook round trip failed")
    return buf.getvalue(),len(rows)


def docx(d):
    from docx import Document
    from docx.shared import RGBColor,Pt,Inches
    title,sub,parts,sources=parse(d)
    doc=Document()
    sec=doc.sections[0]
    sec.left_margin=sec.right_margin=Inches(.92)
    sec.top_margin=sec.bottom_margin=Inches(.9)
    for name,color,size in [("Title",NAVY,28),("Heading 1",TEAL,16),("Normal",INK,11)]:
        font=doc.styles[name].font
        font.name="Calibri"
        font.size=Pt(size)
        font.color.rgb=RGBColor.from_string(color)
    normal=doc.styles["Normal"].paragraph_format
    normal.line_spacing=1.16
    normal.space_after=Pt(8)
    sec.header.paragraphs[0].text="Q     /     BRIEF"
    sec.footer.paragraphs[0].text=title
    doc.add_heading(title,0)
    doc.add_paragraph(sub)
    for heading,text in parts:
        doc.add_heading(heading,1)
        doc.add_paragraph(text)
    if sources:
        doc.add_heading("Sources",1)
        for s in sources:
            doc.add_paragraph(s,style="List Number")
    buf=BytesIO()
    doc.save(buf)
    reread=Document(BytesIO(buf.getvalue()))
    if [p.text for p in doc.paragraphs]!=[p.text for p in reread.paragraphs]:
        raise ValueError("Document text mismatch")
    return buf.getvalue(),len(reread.paragraphs)


def pptx(d):
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.util import Inches,Pt
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_AUTO_SIZE
    title,sub,parts,sources=parse(d)
    deck=Presentation()
    deck.slide_width,deck.slide_height=Inches(13.333),Inches(7.5)
    expected=[]
    def page(top,head,body,cover=False):
        slide=deck.slides.add_slide(deck.slide_layouts[6])
        fill=slide.background.fill
        fill.solid()
        fill.fore_color.rgb=RGBColor.from_string(NAVY if cover else "F8FBFC")
        bar=slide.shapes.add_shape(MSO_SHAPE.RECTANGLE,0,0,Inches(.16),deck.slide_height)
        bar.fill.solid()
        bar.fill.fore_color.rgb=RGBColor.from_string("21B6A6")
        bar.line.fill.background()
        def box(x,y,w,h,s,size,color,bold=False):
            tf=slide.shapes.add_textbox(*map(Inches,[x,y,w,h])).text_frame
            tf.word_wrap=True
            tf.auto_size=MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
            tf.text=s
            for p in tf.paragraphs:
                p.font.name="Calibri"
                p.font.size=Pt(size)
                p.font.bold=bold
                p.font.color.rgb=RGBColor.from_string(color)
            expected.append(s)
        box(.85,.58,11.7,.47,top,14,"7BE6D5" if cover else TEAL,True)
        box(.83,1.25,11.55,1.97,head,38 if cover else 32,"FFFFFF" if cover else NAVY,True)
        box(.85,3.34,11.4,2.95,body,21 if cover else 20,"DAE7EB" if cover else INK)
        box(.85,6.77,11.5,.4,f"Q     /     {len(deck.slides):02}",12,"B5D3DA" if cover else MUTED)
    page("Q    /    BRIEF",title,sub,True)
    for i,(head,body) in enumerate(parts,1):
        for k,chunk in enumerate(textwrap.wrap(body,310)):
            page(f"{i:02}   /   {len(parts):02}"+("     CONTINUED" if k else ""),head,chunk)
    for i,s in enumerate(sources,1):
        page("REFERENCES",f"Source {i}",s)
    buf=BytesIO()
    deck.save(buf)
    test=Presentation(BytesIO(buf.getvalue()))
    actual=[s.text for slide in test.slides for s in slide.shapes if s.has_text_frame and s.text]
    if expected!=actual:
        raise ValueError("Slide content mismatch")
    return buf.getvalue(),len(test.slides)


def pdf(d):
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.colors import HexColor
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from pypdf import PdfReader
    title,sub,parts,sources=parse(d)
    buf=BytesIO()
    fonts=Path("/usr/share/fonts/truetype/dejavu")
    regular,bold="Helvetica","Helvetica-Bold"
    if fonts.exists():
        for n in ("DejaVuSans","DejaVuSans-Bold"):
            pdfmetrics.registerFont(TTFont(n,str(fonts/(n+".ttf"))))
        regular,bold="DejaVuSans","DejaVuSans-Bold"
    elif Path("/System/Library/Fonts/Supplemental/Arial.ttf").exists():
        for n in ("Arial","Arial Bold"):
            pdfmetrics.registerFont(TTFont(n,"/System/Library/Fonts/Supplemental/"+n+".ttf"))
        regular,bold="Arial","Arial Bold"
    def para(s,size,color,b=False):
        return Paragraph(escape(s),ParagraphStyle("q",fontName=bold if b else regular,fontSize=size,
                textColor=HexColor("#"+color),leading=size*1.42,spaceAfter=10,keepWithNext=b))
    items=[para(title,24,NAVY,True),para(sub,12,TEAL),Spacer(1,10)]
    for head,body in parts:
        items.extend([para(head,15,TEAL,True),para(body,11,INK)])
    if sources:
        items.append(para("Sources",14,NAVY,True))
        items.extend(para(s,9,MUTED) for s in sources)
    def decorate(canvas:Canvas,doc):
        canvas.setFillColor(HexColor("#"+TEAL))
        canvas.rect(54,A4[1]-43,A4[0]-108,3,fill=1,stroke=0)
        canvas.setFont(bold,9)
        canvas.drawString(54,34,"Q   /   BRIEF")
        canvas.drawRightString(A4[0]-54,34,str(doc.page))
    SimpleDocTemplate(buf,pagesize=A4,title=title,leftMargin=54,rightMargin=54,topMargin=62,
        bottomMargin=57).build(items,onFirstPage=decorate,onLaterPages=decorate)
    test=PdfReader(BytesIO(buf.getvalue()))
    import re
    body="".join("".join(re.sub(r"Q\s*/\s*BRIEF\s*\d+\s*","",p.extract_text(),count=1).split()) for p in test.pages)
    if any("".join(x.split()) not in body for x in [title,sub,*[v for pair in parts for v in pair],*sources]):
        raise ValueError("PDF content missing")
    return buf.getvalue(),len(test.pages)


if __name__=="__main__":
    request=json.load(sys.stdin)
    data,count={"xlsx":xlsx,"docx":docx,"pptx":pptx,"pdf":pdf}[request["format"]](request)
    file=Path(sys.argv[1])
    file.write_bytes(data)
    if file.read_bytes()!=data:
        raise ValueError("File readback failed")
    print(json.dumps(dict(count=count,digest=hashlib.sha256(data).hexdigest())))
