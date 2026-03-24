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
from PIL import ImageChops
from bs4 import BeautifulSoup


BRAND_BLUE = colors.HexColor('#084b8f')
BRAND_YELLOW = colors.HexColor('#efe319')
DEEP_BLUE = colors.HexColor('#052c54')
SOFT_BG = colors.HexColor('#f5f7fa')
TEXT_DARK = colors.HexColor('#243447')


THEME_PALETTES = {
    'brand': {
        'primary': BRAND_BLUE,
        'accent': BRAND_YELLOW,
        'background': colors.white,
        'surface': SOFT_BG,
        'title_text': colors.white,
        'body_text': TEXT_DARK,
        'muted_text': colors.HexColor('#5f6b7a'),
        'line': BRAND_BLUE,
        'section_bg': BRAND_BLUE,
        'section_text': colors.white,
        'price_bg': BRAND_YELLOW,
        'price_text': DEEP_BLUE,
    },
    'classic': {
        'primary': colors.HexColor('#2f4858'),
        'accent': colors.HexColor('#d9e2ec'),
        'background': colors.white,
        'surface': colors.HexColor('#f8fafc'),
        'title_text': colors.white,
        'body_text': colors.HexColor('#1f2933'),
        'muted_text': colors.HexColor('#52606d'),
        'line': colors.HexColor('#9fb3c8'),
        'section_bg': colors.HexColor('#2f4858'),
        'section_text': colors.white,
        'price_bg': colors.HexColor('#d9e2ec'),
        'price_text': colors.HexColor('#102a43'),
    },
    'premium': {
        'primary': DEEP_BLUE,
        'accent': BRAND_YELLOW,
        'background': colors.HexColor('#fffdf6'),
        'surface': colors.HexColor('#f4f0e6'),
        'title_text': colors.white,
        'body_text': colors.HexColor('#17212b'),
        'muted_text': colors.HexColor('#6b7280'),
        'line': colors.HexColor('#c8b56a'),
        'section_bg': DEEP_BLUE,
        'section_text': colors.white,
        'price_bg': BRAND_YELLOW,
        'price_text': DEEP_BLUE,
    },
    'compact': {
        'primary': BRAND_BLUE,
        'accent': colors.HexColor('#c9d8e8'),
        'background': colors.white,
        'surface': colors.HexColor('#f6f8fb'),
        'title_text': colors.white,
        'body_text': TEXT_DARK,
        'muted_text': colors.HexColor('#64748b'),
        'line': colors.HexColor('#9db6d3'),
        'section_bg': BRAND_BLUE,
        'section_text': colors.white,
        'price_bg': BRAND_YELLOW,
        'price_text': DEEP_BLUE,
    },
}


DENSITY_SETTINGS = {
    'compact': {
        'cover_title': 22,
        'cover_subtitle': 13,
        'cover_note': 10,
        'cover_box_height': 8.8 * cm,
        'section_title': 22,
        'product_name': 10,
        'product_body': 8,
        'product_leading': 10,
        'description': 7,
        'description_leading': 8.5,
        'product_spacing': 0.3 * cm,
        'cell_padding': 4,
        'image_height_factor': 0.15,
    },
    'balanced': {
        'cover_title': 26,
        'cover_subtitle': 15,
        'cover_note': 10.5,
        'cover_box_height': 10.6 * cm,
        'section_title': 28,
        'product_name': 11,
        'product_body': 8.5,
        'product_leading': 11,
        'description': 8,
        'description_leading': 9.5,
        'product_spacing': 0.5 * cm,
        'cell_padding': 6,
        'image_height_factor': 0.19,
    },
    'premium': {
        'cover_title': 30,
        'cover_subtitle': 17,
        'cover_note': 11,
        'cover_box_height': 11.6 * cm,
        'section_title': 30,
        'product_name': 12,
        'product_body': 9,
        'product_leading': 12,
        'description': 8.5,
        'description_leading': 10,
        'product_spacing': 0.7 * cm,
        'cell_padding': 8,
        'image_height_factor': 0.22,
    },
}


COLOR_MAP = {
    'white': colors.white,
    'lightgrey': colors.lightgrey,
    'lightblue': colors.lightblue,
}


# --- FUNZIONI HELPER ---

def _get_verify_value(config):
    ca_bundle = config.get('http_ca_bundle')
    if ca_bundle:
        return ca_bundle
    return bool(config.get('http_verify_ssl', True))


def _theme_palette(pdf_options):
    return THEME_PALETTES.get(pdf_options.get('theme', 'brand'), THEME_PALETTES['brand'])


def _density_config(pdf_options):
    return DENSITY_SETTINGS.get(pdf_options.get('density', 'balanced'), DENSITY_SETTINGS['balanced'])


def download_image(url, verify=True):
    if not url:
        return None
    try:
        response = requests.get(url, timeout=10, verify=verify)
        response.raise_for_status()
        return BytesIO(response.content)
    except requests.exceptions.RequestException as e:
        logging.error(f"Errore download immagine {url}: {e}")
        return None


def get_image_dimensions(image_data):
    if not image_data:
        return None, None, None
    try:
        image_data.seek(0)
        img = PILImage.open(image_data)
        width, height = img.size
        return width, height, width / height
    except Exception as e:
        logging.error(f"Errore calcolo dimensioni immagine: {e}")
        return None, None, None


def prepare_logo_image(image_data, padding=10):
    if not image_data:
        return None

    try:
        image_data.seek(0)
        img = PILImage.open(image_data).convert('RGBA')
        width, height = img.size
        if width == 0 or height == 0:
            return BytesIO(image_data.getvalue())

        corners = [
            img.getpixel((0, 0)),
            img.getpixel((max(width - 1, 0), 0)),
            img.getpixel((0, max(height - 1, 0))),
            img.getpixel((max(width - 1, 0), max(height - 1, 0))),
        ]
        background = tuple(sum(channel_values) // len(channel_values) for channel_values in zip(*corners))
        pixels = img.load()
        tolerance = 22
        for y in range(height):
            for x in range(width):
                red, green, blue, alpha = pixels[x, y]
                if alpha == 0:
                    continue
                if (
                    abs(red - background[0]) <= tolerance
                    and abs(green - background[1]) <= tolerance
                    and abs(blue - background[2]) <= tolerance
                ):
                    pixels[x, y] = (red, green, blue, 0)

        bg_image = PILImage.new('RGBA', img.size, (0, 0, 0, 0))
        diff = ImageChops.difference(img, bg_image)
        bbox = diff.getbbox()
        if bbox:
            left, top, right, bottom = bbox
            left = max(left - padding, 0)
            top = max(top - padding, 0)
            right = min(right + padding, width)
            bottom = min(bottom + padding, height)
            img = img.crop((left, top, right, bottom))

        output = BytesIO()
        img.save(output, format='PNG')
        output.seek(0)
        return output
    except Exception as e:
        logging.error(f"Errore preparazione logo: {e}")
        return BytesIO(image_data.getvalue())


def clean_html(text):
    if not text:
        return ""
    soup = BeautifulSoup(text, 'html.parser')
    for br in soup.find_all('br'):
        br.replace_with('\n')
    return soup.get_text()


def sanitize_pdf_text(text):
    cleaned = clean_html(text)
    return re.sub(r'[\x00-\x08\x0B\x0C\x0E-\x1F]', ' ', cleaned)


def normalize_product_description(text):
    sanitized = sanitize_pdf_text(text or '')
    if not sanitized:
        return ''

    sanitized = sanitized.replace('\xa0', ' ')
    sanitized = re.sub(r'\s+', ' ', sanitized)
    return sanitized.strip()


def normalize_section_title_start(text):
    normalized = (text or '').strip()
    if not normalized:
        return ''

    for index, character in enumerate(normalized):
        if character.isalpha():
            return normalized[:index] + character.upper() + normalized[index + 1:]
    return normalized


def parse_title_marker(raw_title):
    match = re.match(r'^\[CAT:(\d+)\]\s+(.*)$', raw_title)
    if match:
        return {
            'kind': 'category',
            'category_id': match.group(1),
            'title': normalize_section_title_start(match.group(2)),
        }
    return {
        'kind': 'manual',
        'category_id': None,
        'title': normalize_section_title_start(raw_title),
    }


def send_manual_price_alert_email(alert_products, contact_info, quote_info, config):
    smtp_server = config.get('smtp_server')
    smtp_port = config.get('smtp_port')
    smtp_user = config.get('smtp_user')
    smtp_password = config.get('smtp_password')
    alert_email = config.get('alert_email')

    if not all([smtp_server, smtp_port, smtp_user, smtp_password, alert_email]):
        logging.info('Configurazione SMTP incompleta: alert email non inviata.')
        return

    message_lines = [
        'Sono stati confermati prezzi manuali sotto la soglia minima consentita.',
        '',
        f"Agente: {contact_info.get('name', '')}",
        f"Telefono: {contact_info.get('phone', '')}",
        f"Email: {contact_info.get('email', '')}",
        f"Cliente: {quote_info.get('client_name', '')}",
        f"Data preventivo: {quote_info.get('client_date', '')}",
        '',
        'Prodotti segnalati:',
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
        logging.info('Alert email inviata a %s', alert_email)
    except Exception as e:
        logging.error('Errore invio alert email: %s', e)


def _draw_page_footer(canvas, palette, pdf_options, margins_cm, page_number, footer_text=''):
    canvas.saveState()
    margini = margins_cm * cm
    footer_y = margini - (0.6 * cm)
    canvas.setStrokeColor(palette['line'])
    canvas.setLineWidth(0.8)
    canvas.line(margini, footer_y + (0.45 * cm), A4[0] - margini, footer_y + (0.45 * cm))

    canvas.setFillColor(palette['muted_text'])
    canvas.setFont('Helvetica', 8.5)
    if footer_text:
        canvas.drawString(margini, footer_y, footer_text)
    if pdf_options.get('show_page_numbers', True):
        canvas.drawRightString(A4[0] - margini, footer_y, f'Pagina {page_number}')
    canvas.restoreState()


def _draw_logo_badge(
    canvas,
    logo_data,
    badge_x,
    badge_y,
    max_logo_width,
    max_logo_height,
    padding_x,
    padding_y,
    rounded=True,
    border_color='#d9e2ec',
    line_width=0.6,
    shadow=False,
):
    if not logo_data:
        return False

    logo_copy = BytesIO(logo_data.getvalue())
    _, _, aspect_ratio = get_image_dimensions(logo_copy)
    if not aspect_ratio:
        return False

    logo_width = min(max_logo_width, max_logo_height * aspect_ratio)
    logo_height = logo_width / aspect_ratio
    if logo_height > max_logo_height:
        logo_height = max_logo_height
        logo_width = logo_height * aspect_ratio

    badge_width = logo_width + (padding_x * 2)
    badge_height = logo_height + (padding_y * 2)
    if shadow:
        canvas.setFillColor(colors.Color(0, 0, 0, alpha=0.12))
        if rounded:
            canvas.roundRect(badge_x + (0.08 * cm), badge_y - (0.08 * cm), badge_width, badge_height, 0.14 * cm, fill=1, stroke=0)
        else:
            canvas.rect(badge_x + (0.08 * cm), badge_y - (0.08 * cm), badge_width, badge_height, fill=1, stroke=0)
    if rounded:
        canvas.setFillColor(colors.white)
        canvas.roundRect(badge_x, badge_y, badge_width, badge_height, 0.14 * cm, fill=1, stroke=0)
        canvas.setStrokeColor(colors.HexColor(border_color))
        canvas.setLineWidth(line_width)
        canvas.roundRect(badge_x, badge_y, badge_width, badge_height, 0.14 * cm, fill=0, stroke=1)
    else:
        canvas.setFillColor(colors.white)
        canvas.rect(badge_x, badge_y, badge_width, badge_height, fill=1, stroke=0)
        canvas.setStrokeColor(colors.HexColor(border_color))
        canvas.setLineWidth(line_width)
        canvas.rect(badge_x, badge_y, badge_width, badge_height, fill=0, stroke=1)

    canvas.drawImage(
        ImageReader(BytesIO(logo_data.getvalue())),
        badge_x + padding_x,
        badge_y + padding_y,
        width=logo_width,
        height=logo_height,
        preserveAspectRatio=True,
        mask='auto',
    )
    return True


def header_pdf(canvas, doc, logo_data, contact_info, margins_cm, pdf_options, palette):
    canvas.saveState()
    margini = margins_cm * cm

    canvas.setFillColor(palette['primary'])
    header_height = 2.05 * cm
    accent_height = 0.22 * cm
    canvas.rect(0, A4[1] - header_height, A4[0], header_height, fill=1, stroke=0)
    canvas.setFillColor(palette['accent'])
    canvas.rect(0, A4[1] - (header_height + accent_height), A4[0], accent_height, fill=1, stroke=0)

    if logo_data and pdf_options.get('show_header_logo', True):
        _draw_logo_badge(
            canvas,
            logo_data,
            badge_x=margini,
            badge_y=A4[1] - header_height + ((header_height - ((1.18 * cm) + (0.18 * cm * 2))) / 2),
            max_logo_width=6.2 * cm,
            max_logo_height=1.18 * cm,
            padding_x=0.28 * cm,
            padding_y=0.18 * cm,
            rounded=True,
        )

    canvas.setFillColor(colors.white)
    canvas.setFont('Helvetica-Bold', 9)
    right_x = A4[0] - margini
    header_lines = [
        contact_info.get('name', ''),
        f"Tel: {contact_info.get('phone', '')}",
        f"Email: {contact_info.get('email', '')}",
    ]
    for index, line in enumerate([line for line in header_lines if line]):
        canvas.drawRightString(right_x, A4[1] - (0.55 * cm) - (index * 0.45 * cm), line)

    canvas.restoreState()
    _draw_page_footer(canvas, palette, pdf_options, margins_cm, canvas.getPageNumber(), pdf_options.get('footer_text', ''))


def draw_cover_background(canvas, palette):
    canvas.saveState()
    canvas.setFillColor(palette['background'])
    canvas.rect(0, 0, A4[0], A4[1], fill=1, stroke=0)

    top_band_height = 3.75 * cm
    accent_height = 0.28 * cm
    canvas.setFillColor(palette['primary'])
    canvas.rect(0, A4[1] - top_band_height, A4[0], top_band_height, fill=1, stroke=0)
    canvas.setFillColor(palette['accent'])
    canvas.rect(0, A4[1] - (top_band_height + accent_height), A4[0], accent_height, fill=1, stroke=0)
    canvas.setFillColor(palette['surface'])
    canvas.rect(0, 0, A4[0], 5.0 * cm, fill=1, stroke=0)
    canvas.restoreState()


def _split_cover_header_text(value):
    if not value:
        return []
    return [sanitize_pdf_text(line) for line in str(value).splitlines() if sanitize_pdf_text(line)]


def draw_cover_header(canvas, logo_data, contact_info, margins_cm, pdf_options):
    header_lines = _split_cover_header_text(pdf_options.get('cover_header_text', ''))

    if not header_lines:
        fallback_lines = [
            contact_info.get('email', ''),
            contact_info.get('phone', ''),
        ]
        header_lines = [sanitize_pdf_text(line) for line in fallback_lines if sanitize_pdf_text(line)]

    if not (header_lines or (logo_data and pdf_options.get('show_cover_logo', True))):
        return

    canvas.saveState()
    margini = margins_cm * cm
    top_y = A4[1] - (0.78 * cm)
    max_logo_width = 8.2 * cm
    max_logo_height = 1.55 * cm
    padding_x = 0.55 * cm
    padding_y = 0.28 * cm
    badge_width = max_logo_width + (padding_x * 2)
    badge_height = max_logo_height + (padding_y * 2)
    badge_x = (A4[0] - badge_width) / 2
    badge_y = top_y - badge_height

    if logo_data and pdf_options.get('show_cover_logo', True):
        logo_copy = BytesIO(logo_data.getvalue())
        _, _, aspect_ratio = get_image_dimensions(logo_copy)
        if aspect_ratio:
            logo_width = min(max_logo_width, max_logo_height * aspect_ratio)
            logo_height = logo_width / aspect_ratio
            if logo_height > max_logo_height:
                logo_height = max_logo_height
                logo_width = logo_height * aspect_ratio

            badge_width = logo_width + (padding_x * 2)
            badge_height = logo_height + (padding_y * 2)
            badge_x = (A4[0] - badge_width) / 2
            badge_y = top_y - badge_height
            _draw_logo_badge(
                canvas,
                logo_data,
                badge_x=badge_x,
                badge_y=badge_y,
                max_logo_width=max_logo_width,
                max_logo_height=max_logo_height,
                padding_x=padding_x,
                padding_y=padding_y,
                rounded=True,
                border_color='#d9e2ec',
                line_width=0.6,
                shadow=False,
            )

    canvas.setFillColor(colors.white)
    canvas.setFont('Helvetica', 8.8)
    line_gap = 0.42 * cm
    visible_lines = header_lines[:4]
    text_start_y = badge_y - (0.7 * cm)

    for index, line in enumerate(visible_lines):
        canvas.drawCentredString(A4[0] / 2, text_start_y - (index * line_gap), line)

    canvas.restoreState()


def _build_cover_flowables(client_name, client_header, client_date, pdf_options, styles):
    flowables = []
    document_title = sanitize_pdf_text(pdf_options.get('document_title') or 'Catalogo Prodotti')
    cover_subtitle = sanitize_pdf_text(pdf_options.get('cover_subtitle') or '')
    intro_message = sanitize_pdf_text(pdf_options.get('intro_message') or '')
    client_label = sanitize_pdf_text(client_name or '')
    client_note = sanitize_pdf_text(client_header or '')

    flowables.append(Paragraph(document_title.replace('\n', '<br/>'), styles['CoverTitle']))
    if cover_subtitle:
        flowables.append(Paragraph(cover_subtitle.replace('\n', '<br/>'), styles['CoverSubtitle']))
    if client_label:
        flowables.append(Paragraph(client_label.replace('\n', '<br/>'), styles['CoverClient']))
    if client_note:
        flowables.append(Paragraph(client_note.replace('\n', '<br/>'), styles['CoverNote']))
    if intro_message:
        flowables.append(Spacer(1, 0.2 * cm))
        flowables.append(Paragraph(intro_message.replace('\n', '<br/>'), styles['CoverIntro']))
    if pdf_options.get('show_cover_date', True) and client_date:
        flowables.append(Spacer(1, 0.35 * cm))
        flowables.append(Paragraph(f"Data: {sanitize_pdf_text(client_date)}", styles['CoverDate']))

    if len(flowables) == 1:
        flowables.append(Paragraph('&nbsp;', styles['CoverSubtitle']))
    return flowables


def draw_cover_content_box(canvas, client_name, client_header, client_date, styles, margins_cm, pdf_options, palette):
    density = _density_config(pdf_options)
    box_width = A4[0] - ((margins_cm * cm) * 2) - (1.0 * cm)
    box_height = density['cover_box_height']
    box_x = (A4[0] - box_width) / 2
    box_y = (A4[1] - box_height) / 2 - (0.85 * cm)

    cover_content = _build_cover_flowables(client_name, client_header, client_date, pdf_options, styles)
    cover_inner = KeepInFrame(
        box_width - (1.2 * cm),
        box_height - (1.2 * cm),
        cover_content,
        mode='shrink',
        hAlign='CENTER',
        vAlign='MIDDLE',
    )

    cover_table = Table([[cover_inner]], colWidths=[box_width], rowHeights=[box_height], hAlign='CENTER')
    cover_table.setStyle([
        ('BOX', (0, 0), (-1, -1), 1.1, palette['line']),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('LEFTPADDING', (0, 0), (-1, -1), 18),
        ('RIGHTPADDING', (0, 0), (-1, -1), 18),
        ('TOPPADDING', (0, 0), (-1, -1), 18),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 18),
        ('BACKGROUND', (0, 0), (-1, -1), colors.white),
    ])

    available_width, available_height = cover_table.wrap(box_width, box_height)
    cover_table.drawOn(canvas, box_x, box_y + (box_height - available_height) / 2)


def draw_cover_footer(canvas, contact_info, margins_cm, pdf_options, palette):
    canvas.saveState()
    margini = margins_cm * cm
    footer_y = margini + (0.65 * cm)

    if pdf_options.get('show_cover_contacts', True):
        footer_lines = [
            contact_info.get('name', ''),
            f"Tel: {contact_info.get('phone', '')}",
            f"Email: {contact_info.get('email', '')}",
        ]
        canvas.setFillColor(palette['body_text'])
        canvas.setFont('Helvetica', 9.5)
        page_center_x = A4[0] / 2
        visible_lines = [line for line in footer_lines if line]
        for index, line in enumerate(visible_lines):
            canvas.drawCentredString(page_center_x, footer_y + ((len(visible_lines) - 1 - index) * 0.46 * cm), line)

    _draw_page_footer(canvas, palette, pdf_options, margins_cm, 1, pdf_options.get('footer_text', ''))
    canvas.restoreState()


def render_cover_page(canvas, client_name, client_header, client_date, contact_info, logo_data, styles, margins_cm, pdf_options, palette):
    draw_cover_background(canvas, palette)
    draw_cover_content_box(canvas, client_name, client_header, client_date, styles, margins_cm, pdf_options, palette)
    draw_cover_footer(canvas, contact_info, margins_cm, pdf_options, palette)
    draw_cover_header(canvas, logo_data, contact_info, margins_cm, pdf_options)


def _create_styles(pdf_options, palette):
    density = _density_config(pdf_options)
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(
        name='ProductName',
        fontSize=density['product_name'],
        leading=density['product_name'] + 2,
        textColor=palette['body_text'],
        spaceAfter=4,
    ))
    styles.add(ParagraphStyle(
        name='ProductMeta',
        fontSize=density['product_body'],
        leading=density['product_leading'],
        textColor=palette['muted_text'],
    ))
    styles.add(ParagraphStyle(
        name='ProductDescription',
        fontSize=density['description'],
        leading=density['description_leading'],
        textColor=palette['body_text'],
    ))
    styles.add(ParagraphStyle(
        name='SectionTitle',
        fontSize=density['section_title'],
        leading=density['section_title'] + 4,
        alignment=1,
        textColor=palette['section_text'],
        spaceAfter=14,
    ))
    styles.add(ParagraphStyle(
        name='InlineSectionTitle',
        fontSize=max(density['section_title'] - 8, 16),
        leading=max(density['section_title'] - 2, 20),
        textColor=palette['primary'],
        spaceBefore=10,
        spaceAfter=8,
    ))
    styles.add(ParagraphStyle(
        name='PriceTag',
        fontSize=density['product_body'] + 1,
        leading=density['product_leading'],
        alignment=1,
        textColor=palette['price_text'],
    ))
    styles.add(ParagraphStyle(
        name='CoverTitle',
        fontSize=density['cover_title'],
        leading=density['cover_title'] + 6,
        alignment=1,
        textColor=palette['primary'],
        spaceAfter=10,
    ))
    styles.add(ParagraphStyle(
        name='CoverSubtitle',
        fontSize=density['cover_subtitle'],
        leading=density['cover_subtitle'] + 5,
        alignment=1,
        textColor=palette['body_text'],
        spaceAfter=10,
    ))
    styles.add(ParagraphStyle(
        name='CoverClient',
        fontSize=density['cover_note'] + 1,
        leading=density['cover_note'] + 4,
        alignment=1,
        textColor=palette['body_text'],
        spaceAfter=8,
    ))
    styles.add(ParagraphStyle(
        name='CoverNote',
        fontSize=density['cover_note'],
        leading=density['cover_note'] + 4,
        alignment=1,
        textColor=palette['muted_text'],
        spaceAfter=8,
    ))
    styles.add(ParagraphStyle(
        name='CoverIntro',
        fontSize=density['cover_note'],
        leading=density['cover_note'] + 4,
        alignment=1,
        textColor=palette['body_text'],
        spaceAfter=8,
    ))
    styles.add(ParagraphStyle(
        name='CoverDate',
        fontSize=density['cover_note'],
        leading=density['cover_note'] + 4,
        alignment=1,
        textColor=palette['primary'],
    ))
    styles.add(ParagraphStyle(
        name='Badge',
        fontSize=max(density['product_body'] - 0.5, 7),
        leading=density['product_leading'],
        textColor=palette['primary'],
    ))
    return styles


def _price_table(price, styles, palette):
    if price is None:
        return None
    table = Table([[Paragraph(f'<b>Prezzo: {price:.2f} €</b><br/>iva escl.', styles['PriceTag'])]], colWidths=[4.2 * cm])
    table.setStyle([
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('BACKGROUND', (0, 0), (-1, -1), palette['price_bg']),
        ('BOX', (0, 0), (-1, -1), 0.8, palette['line']),
        ('LEFTPADDING', (0, 0), (-1, -1), 8),
        ('RIGHTPADDING', (0, 0), (-1, -1), 8),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
    ])
    return table


def _format_product_price(price):
    if price is None:
        return None
    return f"Prezzo: {price:.2f} € iva escl."


def _product_image_flowable(img_data, max_width, max_height, pdf_options):
    if not img_data or not pdf_options.get('show_image', True):
        return None

    density = _density_config(pdf_options)
    img_copy = BytesIO(img_data.getvalue())
    width, height, aspect_ratio = get_image_dimensions(img_copy)
    if not width or not height:
        return None

    available_width = max(float(max_width), 1.0)
    available_height = max(float(max_height), 1.0)
    preferred_height = min(available_height, max(available_height * 0.92, (available_width * density['image_height_factor'] * 3.2)))
    target_width = min(available_width, preferred_height * aspect_ratio)
    target_height = target_width / aspect_ratio
    if target_height > available_height:
        scale_ratio = available_height / target_height
        target_width *= scale_ratio
        target_height = available_height

    product_image = Image(BytesIO(img_data.getvalue()), width=target_width, height=target_height)
    product_image.hAlign = 'CENTER'
    return product_image


def _product_main_text(prod, styles, pdf_options, price=None):
    parts = []
    if prod.get('item_type') == 'manual' and pdf_options.get('show_manual_badge', True):
        parts.append(Paragraph('<b>Prodotto fuori catalogo</b>', styles['Badge']))
    parts.append(Paragraph(f"<b>{sanitize_pdf_text(prod.get('nome', ''))}</b>", styles['ProductName']))

    meta_lines = []
    if pdf_options.get('show_sku', True):
        meta_lines.append(f"Codice: {sanitize_pdf_text(prod.get('codice') or 'FUORI CATALOGO')}")
    if pdf_options.get('show_prices', True):
        formatted_price = _format_product_price(price)
        if formatted_price:
            meta_lines.append(formatted_price)
    if meta_lines:
        parts.append(Paragraph('<br/>'.join(meta_lines), styles['ProductMeta']))
    return parts


def _product_description_flowable(prod, styles, pdf_options):
    if not pdf_options.get('show_description', True):
        return None
    description = normalize_product_description(prod.get('descr') or '')
    if not description:
        return None
    return Paragraph(description, styles['ProductDescription'])


def _build_product_table(prod, page_width, max_block_height, styles, pdf_options, palette, img_data, layout_settings, color_settings, border_settings):
    price = prod.get('final_price')
    if price is None:
        price = prod.get('custom_price') if prod.get('custom_price') is not None else (prod.get('prices') or {}).get(prod.get('selected_listino'))
    main_parts = _product_main_text(prod, styles, pdf_options, price=price)
    description = _product_description_flowable(prod, styles, pdf_options)

    if description is not None:
        main_parts.append(Spacer(1, 0.12 * cm))
        main_parts.append(description)

    density = _density_config(pdf_options)
    layout_mode = pdf_options.get('product_layout', 'standard')
    image_position = layout_settings.get('image_position', 'left')
    image_ratio = layout_settings.get('image_width', 0.25)
    safe_block_height = max(float(max_block_height), 2.8 * cm)
    base_image_max_height = 9.8 * cm if layout_mode == 'compact' else (12.2 * cm if layout_mode == 'focus' else 11.4 * cm)
    image_height_factor = 0.54 if layout_mode == 'compact' else (0.72 if layout_mode == 'focus' else 0.64)
    image_max_height = min(base_image_max_height, max(safe_block_height * image_height_factor, 2.2 * cm))
    text_col_width = page_width

    if layout_mode == 'compact':
        image_col_width = page_width * min(max(image_ratio, 0.14), 0.22)
        text_col_width = page_width - image_col_width
        col_widths = [image_col_width, text_col_width] if image_position == 'left' else [text_col_width, image_col_width]
    elif layout_mode == 'focus':
        image_col_width = page_width * min(max(image_ratio + 0.05, 0.24), 0.35)
        text_col_width = page_width - image_col_width
        col_widths = [image_col_width, text_col_width] if image_position == 'left' else [text_col_width, image_col_width]
    else:
        image_col_width = page_width * min(max(image_ratio, 0.15), 0.3)
        text_col_width = page_width - image_col_width
        col_widths = [image_col_width, text_col_width] if image_position == 'left' else [text_col_width, image_col_width]

    image_padding = density['cell_padding'] * 2
    product_image = _product_image_flowable(
        img_data,
        max_width=max(image_col_width - image_padding, 1.0),
        max_height=image_max_height,
        pdf_options=pdf_options,
    )
    text_frame_max_width = page_width if not product_image else max(text_col_width - image_padding, 1.0)
    text_frame = KeepInFrame(text_frame_max_width, max(safe_block_height - (density['cell_padding'] * 2), 2.2 * cm), main_parts, mode='shrink')

    if not product_image:
        table_data = [[text_frame]]
        col_widths = [page_width]
        image_col = None
        text_cols = [0]
    elif image_position == 'left':
        table_data = [[product_image, text_frame]]
        image_col = 0
        text_cols = [1]
    else:
        table_data = [[text_frame, product_image]]
        image_col = 1
        text_cols = [0]

    table = Table(table_data, colWidths=col_widths, hAlign='LEFT')
    main_bg = COLOR_MAP.get(color_settings.get('main_bg', 'white'), colors.white)
    image_bg = COLOR_MAP.get(color_settings.get('image_bg', 'white'), palette['surface'])
    text_bg = COLOR_MAP.get(color_settings.get('text_bg', 'white'), colors.white)

    table_style = [
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('BACKGROUND', (0, 0), (-1, -1), main_bg),
        ('LEFTPADDING', (0, 0), (-1, -1), density['cell_padding']),
        ('RIGHTPADDING', (0, 0), (-1, -1), density['cell_padding']),
        ('TOPPADDING', (0, 0), (-1, -1), density['cell_padding']),
        ('BOTTOMPADDING', (0, 0), (-1, -1), density['cell_padding']),
    ]

    if image_col is not None:
        table_style.append(('BACKGROUND', (image_col, 0), (image_col, 0), image_bg))
        table_style.append(('VALIGN', (image_col, 0), (image_col, 0), 'MIDDLE'))
    for text_col in text_cols:
        table_style.append(('BACKGROUND', (text_col, 0), (text_col, 0), text_bg))

    if border_settings.get('all', False):
        table_style.append(('GRID', (0, 0), (-1, -1), 0.5, palette['line']))
    else:
        if border_settings.get('top', False):
            table_style.append(('LINEABOVE', (0, 0), (-1, 0), 0.7, palette['line']))
        if border_settings.get('bottom', False):
            table_style.append(('LINEBELOW', (0, -1), (-1, -1), 0.7, palette['line']))
        if border_settings.get('inner_v', False) and len(col_widths) > 1:
            table_style.append(('LINEAFTER', (0, 0), (0, -1), 0.5, palette['line']))

    table.setStyle(table_style)
    return table


def _build_section_break(title, styles, palette):
    title_box = Table([[Paragraph(sanitize_pdf_text(title), styles['SectionTitle'])]], colWidths=[A4[0] - (4 * cm)])
    title_box.setStyle([
        ('BACKGROUND', (0, 0), (-1, -1), palette['section_bg']),
        ('BOX', (0, 0), (-1, -1), 1.2, palette['line']),
        ('LEFTPADDING', (0, 0), (-1, -1), 18),
        ('RIGHTPADDING', (0, 0), (-1, -1), 18),
        ('TOPPADDING', (0, 0), (-1, -1), 16),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 16),
    ])
    return [Spacer(1, 7.2 * cm), title_box]


def _build_inline_section(title, styles, palette):
    underline = Table([['']], colWidths=[5.5 * cm], rowHeights=[0.12 * cm])
    underline.setStyle([('BACKGROUND', (0, 0), (-1, -1), palette['accent'])])
    return [Paragraph(sanitize_pdf_text(title), styles['InlineSectionTitle']), underline, Spacer(1, 0.35 * cm)]


def _has_remaining_products(custom_order, start_index):
    for item_name in custom_order[start_index + 1:]:
        if not item_name:
            continue
        if item_name.startswith('--- ') and item_name.endswith(' ---'):
            continue
        return True
    return False


# --- FUNZIONE PRINCIPALE DI GENERAZIONE PDF ---

def create_catalogue_pdf(output_path, products, pdf_data, config):
    logging.info('Inizio generazione PDF con opzioni avanzate.')

    margins_cm = config.get('margins', 2.0)
    margini = margins_cm * cm
    doc = SimpleDocTemplate(
        output_path,
        pagesize=A4,
        leftMargin=margini,
        rightMargin=margini,
        topMargin=4 * cm,
        bottomMargin=2.3 * cm,
    )

    pdf_options = pdf_data.get('pdf_options', {})
    palette = _theme_palette(pdf_options)
    styles = _create_styles(pdf_options, palette)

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

    product_by_name = {product.get('order_key') or product['nome']: product for product in products}
    image_cache = {}
    density = _density_config(pdf_options)
    products_per_page = max(int(pdf_options.get('products_per_page', 4) or 4), 1)
    product_spacing = density['product_spacing']
    if products_per_page >= 4:
        product_spacing = 0.18 * cm
    if products_per_page >= 6:
        product_spacing = 0.12 * cm
    usable_page_height = A4[1] - doc.topMargin - doc.bottomMargin
    max_block_height = max((usable_page_height - (product_spacing * max(products_per_page - 1, 0))) / products_per_page, 2.8 * cm)
    products_on_current_page = 0

    elementi.append(Spacer(1, 0.1 * cm))
    elementi.append(PageBreak())
    last_flowable_was_page_break = True
    page_width = A4[0] - (margini * 2)

    for item_index, item_name in enumerate(custom_order):
        if item_name.startswith('--- ') and item_name.endswith(' ---'):
            marker = parse_title_marker(item_name[4:-4])
            title = marker['title']
            if pdf_options.get('section_page_mode', 'separate') == 'separate':
                if not last_flowable_was_page_break:
                    elementi.append(PageBreak())
                elementi.extend(_build_section_break(title, styles, palette))
                if _has_remaining_products(custom_order, item_index):
                    elementi.append(PageBreak())
                    last_flowable_was_page_break = True
                else:
                    last_flowable_was_page_break = False
                products_on_current_page = 0
            else:
                elementi.extend(_build_inline_section(title, styles, palette))
                last_flowable_was_page_break = False
            continue

        prod = product_by_name.get(item_name)
        if not prod:
            continue

        image_url = prod.get('url_img', '')
        if image_url not in image_cache:
            image_cache[image_url] = download_image(image_url, verify=verify) if image_url else None
        img_data = image_cache[image_url]

        table = _build_product_table(
            prod,
            page_width,
            max_block_height,
            styles,
            pdf_options,
            palette,
            img_data,
            layout_settings,
            color_settings,
            border_settings,
        )
        elementi.append(table)
        products_on_current_page += 1
        if products_on_current_page >= products_per_page and _has_remaining_products(custom_order, item_index):
            elementi.append(PageBreak())
            last_flowable_was_page_break = True
            products_on_current_page = 0
            continue

        elementi.append(Spacer(1, product_spacing))
        last_flowable_was_page_break = False

    def on_first_page(canvas, doc):
        render_cover_page(canvas, client_name, client_header, client_date, contact_info, logo_data, styles, margins_cm, pdf_options, palette)

    def on_later_pages(canvas, doc):
        logo_copy = BytesIO(logo_data.getvalue()) if logo_data else None
        header_pdf(canvas, doc, logo_copy, contact_info, margins_cm, pdf_options, palette)

    while elementi and isinstance(elementi[-1], (Spacer, PageBreak)):
        elementi.pop()

    doc.build(elementi, onFirstPage=on_first_page, onLaterPages=on_later_pages)
    logging.info('Generazione PDF completata.')
