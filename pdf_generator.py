# pdf_generator.py

import logging
import re
import requests
import smtplib
from email.mime.text import MIMEText
from io import BytesIO

from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, Image, PageBreak, KeepInFrame
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import cm
from reportlab.lib.utils import ImageReader
from PIL import Image as PILImage
from bs4 import BeautifulSoup

# --- FUNZIONI HELPER ---

def _get_verify_value(config):
    ca_bundle = config.get('http_ca_bundle')
    if ca_bundle:
        return ca_bundle
    return bool(config.get('http_verify_ssl', True))


def download_image(url, verify=True):
    if not url: return None
    try:
        response = requests.get(url, timeout=10, verify=verify)
        response.raise_for_status()
        return BytesIO(response.content)
    except requests.exceptions.RequestException as e:
        logging.error(f"Errore download immagine {url}: {e}")
        return None

def get_image_dimensions(image_data):
    if not image_data: return None, None, None
    try:
        image_data.seek(0)
        img = PILImage.open(image_data)
        width, height = img.size
        return width, height, width / height
    except Exception as e:
        logging.error(f"Errore calcolo dimensioni immagine: {e}")
        return None, None, None

def clean_html(text):
    if not text: return ""
    soup = BeautifulSoup(text, 'html.parser')
    for br in soup.find_all("br"):
        br.replace_with("\n")
    return soup.get_text()


def sanitize_pdf_text(text):
    cleaned = clean_html(text)
    return re.sub(r'[\x00-\x08\x0B\x0C\x0E-\x1F]', ' ', cleaned)


def extract_display_title(raw_title):
    match = re.match(r'^\[CAT:\d+\]\s+(.*)$', raw_title)
    if match:
        return match.group(1)
    return raw_title


def parse_title_marker(raw_title):
    match = re.match(r'^\[CAT:(\d+)\]\s+(.*)$', raw_title)
    if match:
        return {
            'kind': 'category',
            'category_id': match.group(1),
            'title': match.group(2),
        }
    return {
        'kind': 'manual',
        'category_id': None,
        'title': raw_title,
    }

def send_manual_price_alert_email(alert_products, contact_info, quote_info, config):
    smtp_server = config.get('smtp_server')
    smtp_port = config.get('smtp_port')
    smtp_user = config.get('smtp_user')
    smtp_password = config.get('smtp_password')
    alert_email = config.get('alert_email')

    if not all([smtp_server, smtp_port, smtp_user, smtp_password, alert_email]):
        logging.info("Configurazione SMTP incompleta: alert email non inviata.")
        return

    message_lines = [
        "Sono stati confermati prezzi manuali sotto la soglia minima consentita.",
        "",
        f"Agente: {contact_info.get('name', '')}",
        f"Telefono: {contact_info.get('phone', '')}",
        f"Email: {contact_info.get('email', '')}",
        f"Cliente: {quote_info.get('client_name', '')}",
        f"Data preventivo: {quote_info.get('client_date', '')}",
        "",
        "Prodotti segnalati:",
    ]
    for product in alert_products:
        message_lines.append(
            f"- {product['nome']} ({product['codice']}): prezzo manuale {product['manual_price']:.2f} EUR, soglia listino_6 {product['listino_6_price']:.2f} EUR"
        )

    message = MIMEText('\n'.join(message_lines), 'plain', 'utf-8')
    message['Subject'] = 'Alert direzione: prezzo manuale sotto soglia'
    message['From'] = smtp_user
    message['To'] = alert_email

    try:
        if int(smtp_port) == 465:
            with smtplib.SMTP_SSL(smtp_server, int(smtp_port), timeout=15) as server:
                server.login(smtp_user, smtp_password)
                server.send_message(message)
        else:
            with smtplib.SMTP(smtp_server, int(smtp_port), timeout=15) as server:
                server.starttls()
                server.login(smtp_user, smtp_password)
                server.send_message(message)
        logging.info("Alert email inviata a %s", alert_email)
    except Exception as e:
        logging.error("Errore invio alert email: %s", e)

def header_pdf(canvas, doc, logo_data, contact_info, margins_cm):
    canvas.saveState()
    margini = margins_cm * cm
    
    if logo_data:
        logo_data.seek(0)
        logo_width = 7 * cm
        _, _, aspect_ratio = get_image_dimensions(BytesIO(logo_data.getvalue()))
        if aspect_ratio:
            logo_height = logo_width / aspect_ratio
            logo_img = Image(logo_data, width=logo_width, height=logo_height)
            logo_img.drawOn(canvas, margini, A4[1] - 2.5 * cm)

    canvas.setFont("Helvetica", 9)
    x_contacts = A4[0] - margini
    start_y = A4[1] - 2 * cm
    canvas.drawRightString(x_contacts, start_y, contact_info.get('name', ''))
    canvas.drawRightString(x_contacts, start_y - 0.5 * cm, f"Tel: {contact_info.get('phone', '')}")
    canvas.drawRightString(x_contacts, start_y - 1.0 * cm, f"Email: {contact_info.get('email', '')}")
    
    canvas.restoreState()


def draw_cover_footer(canvas, contact_info, margins_cm):
    canvas.saveState()
    margini = margins_cm * cm
    footer_y = margini + (0.35 * cm)
    footer_lines = [
        contact_info.get('name', ''),
        f"Tel: {contact_info.get('phone', '')}",
        f"Email: {contact_info.get('email', '')}",
    ]

    canvas.setFont("Helvetica", 10)
    page_center_x = A4[0] / 2
    for index, line in enumerate(footer_lines):
        canvas.drawCentredString(page_center_x, footer_y + ((2 - index) * 0.45 * cm), line)
    canvas.restoreState()


def draw_cover_header(canvas, logo_data, margins_cm):
    if not logo_data:
        return

    canvas.saveState()
    logo_copy = BytesIO(logo_data.getvalue())
    _, _, aspect_ratio = get_image_dimensions(logo_copy)
    if aspect_ratio:
        logo_width = 11 * cm
        logo_height = logo_width / aspect_ratio
        logo_x = (A4[0] - logo_width) / 2
        logo_y = A4[1] - (2.2 * cm) - logo_height
        canvas.drawImage(ImageReader(BytesIO(logo_data.getvalue())), logo_x, logo_y, width=logo_width, height=logo_height, preserveAspectRatio=True, mask='auto')
    canvas.restoreState()


def draw_cover_content_box(canvas, client_name, client_header, client_date, styles, margins_cm):
    box_width = A4[0] - ((margins_cm * cm) * 2) - (1.4 * cm)
    box_height = 11.2 * cm
    box_x = (A4[0] - box_width) / 2
    box_y = (A4[1] - box_height) / 2 - (0.6 * cm)

    cover_content = []
    if client_name:
        cover_content.append(Paragraph(sanitize_pdf_text(client_name).replace('\n', '<br/>'), styles['CoverClientName']))
    if client_header:
        cover_content.append(Paragraph(sanitize_pdf_text(client_header).replace('\n', '<br/>'), styles['CoverHeader']))
    if (client_name or client_header) and client_date:
        cover_content.append(Spacer(1, 0.6 * cm))
    if client_date:
        cover_content.append(Paragraph(f"Data: {client_date}", styles['CoverDate']))
    if not cover_content:
        cover_content.append(Paragraph("&nbsp;", styles['CoverHeader']))

    cover_inner = KeepInFrame(
        box_width - (1.2 * cm),
        box_height - (1.0 * cm),
        cover_content,
        mode='shrink',
        hAlign='CENTER',
        vAlign='MIDDLE',
    )

    cover_table = Table([[cover_inner]], colWidths=[box_width], rowHeights=[box_height], hAlign='CENTER')
    cover_table.setStyle([
        ('BOX', (0, 0), (-1, -1), 1, colors.black),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('LEFTPADDING', (0, 0), (-1, -1), 16),
        ('RIGHTPADDING', (0, 0), (-1, -1), 16),
        ('TOPPADDING', (0, 0), (-1, -1), 16),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 16),
        ('BACKGROUND', (0, 0), (-1, -1), colors.white),
    ])

    available_width, available_height = cover_table.wrap(box_width, box_height)
    cover_table.drawOn(canvas, box_x, box_y + (box_height - available_height) / 2)

# --- FUNZIONE PRINCIPALE DI GENERAZIONE PDF ---

def create_catalogue_pdf(output_path, products, pdf_data, config):
    logging.info("Inizio generazione PDF con layout avanzato e corretto.")
    
    margini = config.get('margins', 2.0) * cm
    doc = SimpleDocTemplate(output_path, pagesize=A4, leftMargin=margini, rightMargin=margini, topMargin=4*cm, bottomMargin=2*cm)
    
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name='ProductInfo', fontSize=10, leading=12))
    styles.add(ParagraphStyle(name='ProductDescription', fontSize=8, leading=8))
    styles.add(ParagraphStyle(name='CoverClientName', fontSize=24, leading=30, alignment=1, spaceBefore=20, spaceAfter=12))
    styles.add(ParagraphStyle(name='CoverHeader', fontSize=18, leading=24, alignment=1, spaceBefore=6, spaceAfter=14))
    styles.add(ParagraphStyle(name='CoverDate', fontSize=12, leading=16, alignment=1, spaceAfter=40))
    # --- STILE MODIFICATO PER I TITOLI ---
    styles.add(ParagraphStyle(name='CustomSectionTitle', fontSize=28, alignment=1, spaceBefore=20, spaceAfter=20, textColor=colors.black))

    elementi = []
    verify = _get_verify_value(config)
    logo_data = download_image(config.get('logo_url'), verify=verify)
    
    contact_info = pdf_data.get('contact_info', {})
    custom_order = pdf_data.get('custom_order', [])
    layout_settings = pdf_data.get('layout_settings', {})
    color_settings = pdf_data.get('color_settings', {})
    border_settings = pdf_data.get('border_settings', {})
    client_name = pdf_data.get('client_name', '')
    client_header = pdf_data.get('client_header', '')
    client_date = pdf_data.get('client_date', '')

    COLOR_MAP = {"white": colors.white, "lightgrey": colors.lightgrey, "lightblue": colors.lightblue}
    product_by_name = {product.get('order_key') or product['nome']: product for product in products}
    image_cache = {}

    # Pagina di Copertina completamente statica
    elementi.append(Spacer(1, 0.1 * cm))
    elementi.append(PageBreak())
    last_flowable_was_page_break = True

    # Pagine Prodotti
    page_width = A4[0] - (margini * 2)

    for item_name in custom_order:
        if item_name.startswith("--- ") and item_name.endswith(" ---"):
            marker = parse_title_marker(item_name[4:-4])
            title = marker['title']
            if not last_flowable_was_page_break:
                elementi.append(PageBreak())
            elementi.append(Spacer(1, 8*cm))
            elementi.append(Paragraph(title, styles['CustomSectionTitle']))
            elementi.append(PageBreak())
            last_flowable_was_page_break = True
        else:
            prod = product_by_name.get(item_name)
            if not prod: continue

            image_url = prod.get('url_img', '')
            if image_url not in image_cache:
                image_cache[image_url] = download_image(image_url, verify=verify) if image_url else None
            img_data = image_cache[image_url]
            product_image = Image(img_data, width=page_width * 0.2, height=page_width * 0.2) if img_data else Paragraph("N/A", styles['Normal'])

            price = prod.get('final_price')
            if price is None:
                price = prod.get('custom_price') if prod.get('custom_price') is not None else prod['prices'].get(prod.get('selected_listino'))

            price_text = f"<br/><br/>Prezzo: {price:.2f} €" if price is not None else ""
            product_code = sanitize_pdf_text(prod.get('codice') or 'FUORI CATALOGO')
            product_info = Paragraph(f"<b>{sanitize_pdf_text(prod['nome'])}</b><br/><br/>Codice: {product_code}{price_text}", styles['ProductInfo'])
            product_desc = Paragraph(sanitize_pdf_text(prod['descr']), styles['ProductDescription'])

            img_width_ratio = layout_settings.get('image_width', 0.25)
            info_width_ratio = 0.30
            desc_width_ratio = 1.0 - img_width_ratio - info_width_ratio
            
            if layout_settings.get('image_position') == 'left':
                table_data = [[product_image, product_info, product_desc]]
                col_widths = [page_width * img_width_ratio, page_width * info_width_ratio, page_width * desc_width_ratio]
                img_col, info_col, desc_col = 0, 1, 2
            else:
                table_data = [[product_info, product_desc, product_image]]
                col_widths = [page_width * info_width_ratio, page_width * desc_width_ratio, page_width * img_width_ratio]
                info_col, desc_col, img_col = 0, 1, 2

            table = Table(table_data, colWidths=col_widths, hAlign='LEFT')
            
            main_bg = COLOR_MAP.get(color_settings.get('main_bg', 'white'), colors.white)
            image_bg = COLOR_MAP.get(color_settings.get('image_bg', 'white'), colors.white)
            text_bg = COLOR_MAP.get(color_settings.get('text_bg', 'white'), colors.white)
            
            table_style = [
                ('VALIGN', (0, 0), (-1, -1), 'TOP'), ('PADDING', (0,0), (-1,-1), 6),
                ('BACKGROUND', (0, 0), (-1, -1), main_bg),
                ('BACKGROUND', (img_col, 0), (img_col, 0), image_bg),
                ('BACKGROUND', (info_col, 0), (info_col, 0), text_bg),
                ('BACKGROUND', (desc_col, 0), (desc_col, 0), text_bg),
            ]
            
            if border_settings.get('all', False): 
                table_style.append(('GRID', (0,0), (-1,-1), 0.5, colors.grey))
            else:
                if border_settings.get('top', False): 
                    table_style.append(('LINEABOVE', (0,0), (-1,0), 0.5, colors.black))
                if border_settings.get('bottom', False): 
                    table_style.append(('LINEBELOW', (0,-1), (-1,-1), 0.5, colors.black))
                if border_settings.get('inner_v', False):
                    if layout_settings.get('image_position') == 'left':
                        table_style.append(('LINEAFTER', (0,0), (0,-1), 0.5, colors.black))
                        table_style.append(('LINEAFTER', (1,0), (1,-1), 0.5, colors.black))
                    else:
                        table_style.append(('LINEAFTER', (0,0), (0,-1), 0.5, colors.black))
                        table_style.append(('LINEAFTER', (1,0), (1,-1), 0.5, colors.black))

            table.setStyle(table_style)
            elementi.append(table)
            elementi.append(Spacer(1, 0.5 * cm))
            last_flowable_was_page_break = False

    def on_first_page(canvas, doc):
        draw_cover_header(canvas, logo_data, config.get('margins', 2.0))
        draw_cover_content_box(canvas, client_name, client_header, client_date, styles, config.get('margins', 2.0))
        draw_cover_footer(canvas, contact_info, config.get('margins', 2.0))

    def on_later_pages(canvas, doc):
        logo_copy = BytesIO(logo_data.getvalue()) if logo_data else None
        header_pdf(canvas, doc, logo_copy, contact_info, config.get('margins', 2.0))

    doc.build(elementi, onFirstPage=on_first_page, onLaterPages=on_later_pages)
    logging.info("Generazione PDF completata.")
