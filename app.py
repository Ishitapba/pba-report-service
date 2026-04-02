"""
PBA Paint Inspection Report Service
------------------------------------
Receives form data + photo URLs from GHL webhook,
calls Claude API to write the report,
generates a PDF and emails it to Tom.

Deploy on Railway.app — set these environment variables:
  ANTHROPIC_API_KEY   — your Anthropic API key
  SMTP_EMAIL          — your Gmail address (or GHL SMTP)
  SMTP_PASSWORD       — your Gmail app password
  RECIPIENT_EMAIL     — admin@paintbustersaustralia.com.au
  WEBHOOK_SECRET      — any random string, set same in GHL
"""

import os
import io
import json
import smtplib
import requests
import anthropic

from flask import Flask, request, jsonify
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email.mime.text import MIMEText
from email import encoders

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib import colors
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer,
    HRFlowable, PageBreak, Image as RLImage
)
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY

from PIL import Image as PILImage

app = Flask(__name__)

# ── Styles (defined once) ────────────────────────────────────────────────────

def get_styles():
    return {
        "header": ParagraphStyle("hdr", fontSize=10, leading=13,
            alignment=TA_CENTER, fontName="Helvetica-Bold", spaceAfter=2),
        "sub_header": ParagraphStyle("sub", fontSize=8, leading=11,
            alignment=TA_CENTER, fontName="Helvetica", spaceAfter=6),
        "title": ParagraphStyle("title", fontSize=15, leading=20,
            alignment=TA_CENTER, fontName="Helvetica-Bold",
            spaceBefore=10, spaceAfter=12),
        "body": ParagraphStyle("body", fontSize=10, leading=15,
            alignment=TA_JUSTIFY, fontName="Helvetica", spaceAfter=8),
        "appendix_heading": ParagraphStyle("app_hdr", fontSize=11, leading=14,
            fontName="Helvetica-Bold", spaceBefore=14, spaceAfter=6),
        "caption": ParagraphStyle("caption", fontSize=8, leading=11,
            alignment=TA_CENTER, fontName="Helvetica-Oblique",
            textColor=colors.grey, spaceAfter=10),
        "sign_off": ParagraphStyle("sign", fontSize=10, leading=15,
            fontName="Helvetica", spaceBefore=6, spaceAfter=4),
    }


# ── Step 1: Call Claude to write the report text ─────────────────────────────

def generate_report_text(form_data: dict) -> str:
    """Send form data to Claude and get back a structured report."""

    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])

    prompt = f"""You are writing a PBA Paint Inspection Report for Tom McCallum of PaintBusters Australia.

Use EXACTLY this style:
- First-person professional prose ("I conducted...", "I note the following...", "It is my conclusion that...")
- Chronological narrative — tell the story of the defect in the order it happened
- Technical painting terminology (delamination, adhesion loss, coating film, substrate, etc.)
- No bullet points — flowing paragraphs only
- Confident, direct conclusions — no hedging

Return your response as a JSON object with these exact keys:
{{
  "opening": "The opening paragraph stating who, what, where, when",
  "regarding": "One sentence summarising the core defect being investigated",
  "body_paragraphs": ["paragraph 1", "paragraph 2", "paragraph 3", "paragraph 4", "paragraph 5"],
  "conclusion": "The final conclusion paragraph",
  "appendix_labels": ["Appendix 1: description", "Appendix 2: description", "Appendix 3: description"]
}}

Here is the client information:

Client name: {form_data.get('client_name', 'Unknown')}
Property address: {form_data.get('property_address', 'Unknown')}
Inspection date: {form_data.get('inspection_date', 'Unknown')}
Commissioned by: {form_data.get('commissioned_by', 'The property owner')}
Paint issue: {form_data.get('paint_issue', 'paint failure')}
Affected areas: {form_data.get('affected_areas', 'not specified')}
When first noticed: {form_data.get('when_noticed', 'not specified')}
Timeline of events: {form_data.get('timeline', 'not provided')}
Prior works / contractor: {form_data.get('prior_works', 'not specified')}
Products used (if known): {form_data.get('products_used', 'unknown')}
Age of existing paint: {form_data.get('paint_age', 'unknown')}
Additional notes: {form_data.get('additional_notes', 'none')}

Write the report now. Return ONLY valid JSON, no markdown, no preamble."""

    message = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=2000,
        messages=[{"role": "user", "content": prompt}]
    )

    raw = message.content[0].text.strip()
    # Strip markdown code fences if present
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    return json.loads(raw.strip())


# ── Step 2: Download photos from GHL URLs ────────────────────────────────────

def download_photos(photo_urls: list) -> list:
    """Download photos from URLs, return list of (PIL Image, url) tuples."""
    photos = []
    for url in photo_urls:
        if not url:
            continue
        try:
            resp = requests.get(url, timeout=15)
            resp.raise_for_status()
            img = PILImage.open(io.BytesIO(resp.content)).convert("RGB")
            photos.append((img, url))
        except Exception as e:
            print(f"Could not download photo {url}: {e}")
    return photos


# ── Step 3: Build the PDF ────────────────────────────────────────────────────

def build_pdf(report: dict, photos: list, client_name: str) -> bytes:
    """Build the PDF and return as bytes."""

    buffer = io.BytesIO()
    styles = get_styles()
    PAGE_W = A4[0] - 40 * mm

    doc = SimpleDocTemplate(
        buffer, pagesize=A4,
        leftMargin=20*mm, rightMargin=20*mm,
        topMargin=18*mm, bottomMargin=18*mm,
    )

    story = []

    # Header
    story.append(Paragraph("PAINTBUSTERS AUSTRALIA", styles["header"]))
    story.append(Paragraph("ALL THINGS PAINTER &amp; PAINTING", styles["header"]))
    story.append(Paragraph(
        "Cert III PAINTING &amp; DECORATING. ABN #20880720259. Cert IV TAE TRAINING/ASSESSMENT.",
        styles["sub_header"]))
    story.append(Paragraph(
        "E: admin@paintbustersaustralia.com.au&nbsp;&nbsp;"
        "Web: www.paintbustersaustralia.com.au&nbsp;&nbsp;M: 0414249218",
        styles["sub_header"]))
    story.append(HRFlowable(width="100%", thickness=1,
                             color=colors.black, spaceAfter=8))

    # Title
    story.append(Paragraph("PBA Paint Inspection Report", styles["title"]))

    # Opening + regarding
    story.append(Paragraph(report["opening"], styles["body"]))
    story.append(Paragraph(report["regarding"], styles["body"]))
    story.append(Spacer(1, 4))

    # Body paragraphs
    for para in report["body_paragraphs"]:
        story.append(Paragraph(para, styles["body"]))

    # Conclusion
    story.append(HRFlowable(width="100%", thickness=0.5,
                              color=colors.grey, spaceBefore=6, spaceAfter=8))
    story.append(Paragraph(report["conclusion"], styles["body"]))

    # Sign-off
    story.append(Spacer(1, 10))
    story.append(Paragraph("Kind regards,", styles["sign_off"]))
    story.append(Spacer(1, 30))
    story.append(Paragraph("Tom McCallum", styles["sign_off"]))
    story.append(Paragraph("PaintBusters Australia (PBA)", styles["sign_off"]))
    story.append(Paragraph("All Things Painter &amp; Painting", styles["sign_off"]))

    # Appendices with photos
    if photos:
        # Split photos evenly across appendices (up to 3)
        appendix_labels = report.get("appendix_labels", [
            "Appendix 1: Photos of paint defect",
            "Appendix 2: Photos of affected areas",
            "Appendix 3: Additional photos",
        ])

        # Divide photos across appendices
        n = len(photos)
        chunks = []
        if n <= 3:
            chunks = [[p] for p in photos]
        elif n <= 6:
            mid = n // 2
            chunks = [photos[:mid], photos[mid:]]
        else:
            third = n // 3
            chunks = [photos[:third], photos[third:third*2], photos[third*2:]]

        for i, chunk in enumerate(chunks):
            story.append(PageBreak())
            label = appendix_labels[i] if i < len(appendix_labels) else f"Appendix {i+1}: Photos"
            story.append(Paragraph(label, styles["appendix_heading"]))
            story.append(HRFlowable(width="100%", thickness=0.5,
                                     color=colors.lightgrey, spaceAfter=8))

            for j, (pil_img, url) in enumerate(chunk):
                # Save PIL image to temp bytes buffer
                img_buffer = io.BytesIO()
                pil_img.save(img_buffer, format="JPEG", quality=85)
                img_buffer.seek(0)

                # Scale to page width
                w_px, h_px = pil_img.size
                w_pt = PAGE_W
                h_pt = w_pt * h_px / w_px

                # Cap height so it doesn't overflow a page
                max_h = 180 * mm
                if h_pt > max_h:
                    h_pt = max_h
                    w_pt = h_pt * w_px / h_px

                story.append(RLImage(img_buffer, width=w_pt, height=h_pt))
                story.append(Paragraph(
                    f"Photo {j+1}",
                    styles["caption"]))
                story.append(Spacer(1, 6))

    doc.build(story)
    buffer.seek(0)
    return buffer.read()


# ── Step 4: Email the PDF ─────────────────────────────────────────────────────

def send_email(pdf_bytes: bytes, client_name: str, property_address: str):
    """Email the PDF report to Tom."""

    sender = os.environ["SMTP_EMAIL"]
    password = os.environ["SMTP_PASSWORD"]
    recipient = os.environ.get("RECIPIENT_EMAIL", sender)

    safe_name = client_name.replace(" ", "_")
    filename = f"PBA_Inspection_Report_{safe_name}.pdf"

    msg = MIMEMultipart()
    msg["From"] = sender
    msg["To"] = recipient
    msg["Subject"] = f"PBA Inspection Report — {client_name} | {property_address}"

    body = (
        f"Hi Tom,\n\n"
        f"Your inspection report for {client_name} at {property_address} "
        f"is attached and ready to review.\n\n"
        f"Generated automatically by your PBA Report System.\n\n"
        f"Kind regards,\nPBA Report System"
    )
    msg.attach(MIMEText(body, "plain"))

    # Attach PDF
    part = MIMEBase("application", "octet-stream")
    part.set_payload(pdf_bytes)
    encoders.encode_base64(part)
    part.add_header("Content-Disposition", f'attachment; filename="{filename}"')
    msg.attach(part)

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(sender, password)
        server.sendmail(sender, recipient, msg.as_string())

    print(f"Email sent to {recipient}")


# ── Main webhook endpoint ─────────────────────────────────────────────────────

@app.route("/generate-report", methods=["POST"])
def generate_report():
    """
    GHL sends a POST with JSON body containing form fields.

    Expected fields:
      client_name, property_address, inspection_date, commissioned_by,
      paint_issue, affected_areas, when_noticed, timeline,
      prior_works, products_used, paint_age, additional_notes,
      photo_urls (list of strings)
    """

    # Optional secret check
    secret = os.environ.get("WEBHOOK_SECRET")
    if secret:
        incoming = request.headers.get("X-Webhook-Secret", "")
        if incoming != secret:
            return jsonify({"error": "Unauthorized"}), 401

    data = request.get_json(force=True)
    if not data:
        return jsonify({"error": "No JSON body received"}), 400

    client_name = data.get("client_name", "Unknown Client")
    property_address = data.get("property_address", "Unknown Address")
    photo_urls = data.get("photo_urls", [])

    try:
        # 1. Generate report text via Claude
        print(f"Generating report for {client_name}...")
        report = generate_report_text(data)

        # 2. Download photos
        print(f"Downloading {len(photo_urls)} photos...")
        photos = download_photos(photo_urls) if photo_urls else []

        # 3. Build PDF
        print("Building PDF...")
        pdf_bytes = build_pdf(report, photos, client_name)

        # 4. Email to Tom
        print("Sending email...")
        send_email(pdf_bytes, client_name, property_address)

        return jsonify({
            "status": "success",
            "message": f"Report generated and emailed for {client_name}"
        }), 200

    except Exception as e:
        print(f"ERROR: {e}")
        return jsonify({"error": str(e)}), 500


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok"}), 200


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
