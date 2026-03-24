# app.py

import os
import json
import logging
import configparser
import re
import tempfile
import secrets
import hmac
import time
import threading
from logging.handlers import RotatingFileHandler
from datetime import datetime, timedelta, timezone
from functools import wraps

import scrypt
from flask import Flask, request, jsonify, send_file, render_template, redirect, url_for, abort, session
from flask_wtf.csrf import CSRFProtect, generate_csrf
import mysql.connector
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user

# Importa dai moduli custom
from woocommerce_client import Cache, get_current_prices_by_codes, get_data_with_cache
from pdf_generator import create_catalogue_pdf, send_manual_price_alert_email
from catalog_store import (
    get_products_by_codes as get_catalog_products_by_codes,
    get_sync_info as get_catalog_sync_info,
    initialize_catalog_storage,
    list_all_catalog_data,
    replace_catalog,
)
from recent_sessions import (
    get_recent_session,
    initialize_storage,
    list_recent_sessions,
    save_recent_session,
    set_session_persistent,
)

# --- CONFIGURAZIONE ---
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, 'data')
LOG_DIR = os.path.join(BASE_DIR, 'logs')
CONFIG_FILE = os.path.join(BASE_DIR, 'config.ini')
RECENT_SESSIONS_DB = os.path.join(DATA_DIR, 'recent_sessions.sqlite3')
CATALOG_DB = os.path.join(DATA_DIR, 'catalog.sqlite3')
COMPANY_PDF_SETTINGS_FILE = os.path.join(DATA_DIR, 'company_pdf_settings.json')
MAX_RECENT_SESSIONS = 10
MAX_PERSISTENT_SESSIONS = 3
ALLOWED_COLORS = {'white', 'lightgrey', 'lightblue'}
ALLOWED_IMAGE_POSITIONS = {'left', 'right'}
ALLOWED_PDF_THEMES = {'brand', 'classic', 'premium', 'compact'}
ALLOWED_PDF_DENSITIES = {'compact', 'balanced', 'premium'}
ALLOWED_PRODUCT_LAYOUTS = {'standard', 'focus', 'compact'}
ALLOWED_SECTION_PAGE_MODES = {'separate', 'inline'}
LISTINO_6_KEY = 'listino_6'
CATALOG_SYNC_MAX_AGE = timedelta(hours=18)
LOGIN_FAILURE_THRESHOLD = 5
LOGIN_BACKOFF_BASE_SECONDS = 5
_LOGIN_ATTEMPTS_LOCK = threading.Lock()
_LOGIN_ATTEMPTS = {}


def configure_logging():
    os.makedirs(LOG_DIR, exist_ok=True)

    formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)

    log_path = os.path.join(LOG_DIR, 'app.log')
    if not any(isinstance(handler, RotatingFileHandler) and getattr(handler, 'baseFilename', None) == log_path for handler in root_logger.handlers):
        file_handler = RotatingFileHandler(log_path, maxBytes=1_048_576, backupCount=3, encoding='utf-8')
        file_handler.setFormatter(formatter)
        root_logger.addHandler(file_handler)

    if not any(isinstance(handler, logging.StreamHandler) and not isinstance(handler, RotatingFileHandler) for handler in root_logger.handlers):
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        root_logger.addHandler(stream_handler)


configure_logging()
os.makedirs(DATA_DIR, exist_ok=True)


def get_default_company_pdf_settings():
    return {
        'cover_header_text': '',
    }


def load_company_pdf_settings():
    defaults = get_default_company_pdf_settings()
    if not os.path.exists(COMPANY_PDF_SETTINGS_FILE):
        return defaults

    try:
        with open(COMPANY_PDF_SETTINGS_FILE, 'r', encoding='utf-8') as settings_file:
            raw_settings = json.load(settings_file)
    except (OSError, ValueError, TypeError):
        logging.warning('Impossibile leggere le impostazioni PDF aziendali globali, uso i default.', exc_info=True)
        return defaults

    if not isinstance(raw_settings, dict):
        return defaults

    legacy_lines = []
    for key in ('cover_header_left', 'cover_header_right'):
        value = sanitize_text(raw_settings.get(key), max_length=500)
        if value:
            legacy_lines.extend([line for line in value.splitlines() if line.strip()])

    cover_header_text = sanitize_text(raw_settings.get('cover_header_text'), max_length=1000)
    if not cover_header_text and legacy_lines:
        cover_header_text = '\n'.join(legacy_lines)

    return {
        'cover_header_text': cover_header_text,
    }


def save_company_pdf_settings(settings):
    normalized_settings = {
        'cover_header_text': sanitize_text(settings.get('cover_header_text'), max_length=1000),
    }
    with open(COMPANY_PDF_SETTINGS_FILE, 'w', encoding='utf-8') as settings_file:
        json.dump(normalized_settings, settings_file, ensure_ascii=False, indent=2)
    return normalized_settings

def load_config():
    """Carica la configurazione in modo sicuro, con valori di default."""
    parser = configparser.ConfigParser(allow_no_value=True)
    if not os.path.exists(CONFIG_FILE):
        raise FileNotFoundError(f"ERRORE CRITICO: Il file '{CONFIG_FILE}' non è stato trovato.")
    parser.read(CONFIG_FILE)
    
    if not parser.has_section('App') or not parser.has_section('Database'):
        raise ValueError("Le sezioni [App] e [Database] sono obbligatorie nel file config.ini")

    def get_section_options(section_name):
        return {key: parser.get(section_name, key) for key in parser.options(section_name)} if parser.has_section(section_name) else {}

    http_verify_ssl = parser.getboolean('WooCommerce', 'verify_ssl', fallback=True)
    http_ca_bundle = parser.get('WooCommerce', 'ca_bundle_path', fallback='').strip() or None

    return {
        'secret_key': parser.get('App', 'secret_key'),
        'admin_username': parser.get('App', 'admin_username', fallback='').strip(),
        'cache_duration': parser.getint('App', 'cache_duration_seconds', fallback=1800),
        'bootstrap_admin_username': parser.get('Bootstrap', 'admin_username', fallback='admin').strip() or 'admin',
        'bootstrap_admin_password': parser.get('Bootstrap', 'admin_password', fallback='admin').strip(),
        'bootstrap_admin_agent_name': parser.get('Bootstrap', 'agent_name', fallback='Amministratore').strip() or 'Amministratore',
        'bootstrap_pending_user_id': parser.getint('Bootstrap', 'pending_user_id', fallback=0),
        'db_config': get_section_options('Database'),
        'price_lists': get_section_options('PriceLists'),
        'wc_url': parser.get('WooCommerce', 'api_url', fallback=''),
        'wc_key': parser.get('WooCommerce', 'consumer_key', fallback=''),
        'wc_secret': parser.get('WooCommerce', 'consumer_secret', fallback=''),
        'http_verify_ssl': http_verify_ssl,
        'http_ca_bundle': http_ca_bundle,
        'logo_url': parser.get('Logo', 'url', fallback=''),
        'margins': parser.getfloat('Layout', 'margins', fallback=2.0),
        'smtp_server': parser.get('SMTP', 'server', fallback=None),
        'smtp_port': parser.getint('SMTP', 'port', fallback=465),
        'smtp_user': parser.get('SMTP', 'user', fallback=None),
        'smtp_password': parser.get('SMTP', 'password', fallback=None),
        'alert_email': parser.get('SMTP', 'alert_email', fallback=None),
    }

config = load_config()
app = Flask(__name__, static_folder='static', template_folder='templates')
app.secret_key = config['secret_key']
app.config['WTF_CSRF_TIME_LIMIT'] = None
csrf = CSRFProtect(app)
cache = Cache(config['cache_duration'])
initialize_storage(RECENT_SESSIONS_DB)
initialize_catalog_storage(CATALOG_DB)

# --- GESTIONE LOGIN UTENTE ---
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'


@app.context_processor
def inject_csrf_token():
    return {'csrf_token': generate_csrf, 'can_manage_users': is_admin_user(current_user)}

class User(UserMixin):
    def __init__(self, id, username, phone, agent_name, email):
        self.id, self.username, self.phone, self.agent_name, self.email = id, username, phone, agent_name, email


def sanitize_text(value, max_length=255):
    if value is None:
        return ''
    if not isinstance(value, str):
        raise ValueError('Formato testo non valido.')
    return value.strip()[:max_length]


def sanitize_optional_email(value):
    email = sanitize_text(value, max_length=255)
    if email and not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email):
        raise ValueError('Email non valida.')
    return email


def sanitize_optional_url(value):
    url = sanitize_text(value, max_length=1000)
    if url and not re.match(r'^https?://', url, re.IGNORECASE):
        raise ValueError('URL immagine non valido.')
    return url


def sanitize_required_password(value, min_length=8):
    if value is None or not isinstance(value, str):
        raise ValueError('Password non valida.')
    password = value.strip()
    if len(password) < min_length:
        raise ValueError(f'La password deve contenere almeno {min_length} caratteri.')
    return password


def build_password_hash(password, salt=None, n=16384, r=8, p=1):
    plain_password = sanitize_required_password(password)
    salt = salt or secrets.token_hex(16)
    hashed = scrypt.hash(plain_password.encode('utf-8'), salt.encode('utf-8'), N=n, r=r, p=p, buflen=64)
    return f'scrypt:{n}:{r}:{p}${salt}${hashed.hex()}'


def verify_password_hash(password, stored_hash):
    parts = stored_hash.split('$')
    if len(parts) != 3:
        raise ValueError('Formato hash password non valido.')

    method_params, salt, hashval = parts
    _, n_str, r_str, p_str = method_params.split(':')
    computed_hash = scrypt.hash(password.encode('utf-8'), salt.encode('utf-8'), N=int(n_str), r=int(r_str), p=int(p_str), buflen=64)
    return hmac.compare_digest(computed_hash, bytes.fromhex(hashval))


def is_admin_user(user):
    admin_username = config.get('admin_username', '')
    return bool(admin_username and user and getattr(user, 'username', None) == admin_username)


def admin_required(view_func):
    @wraps(view_func)
    def wrapped_view(*args, **kwargs):
        if not is_admin_user(current_user):
            abort(403)
        return view_func(*args, **kwargs)

    return wrapped_view


def get_db_connection():
    return mysql.connector.connect(**config['db_config'])


def fetch_all_users():
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT id, username, phone, agent_name, email
        FROM users
        ORDER BY username ASC
        """
    )
    rows = cursor.fetchall()
    conn.close()
    return rows


def _build_login_attempt_key(username, remote_addr):
    return f'{(username or "").strip().lower()}|{remote_addr or "unknown"}'


def get_login_backoff_delay(username, remote_addr):
    key = _build_login_attempt_key(username, remote_addr)
    now = time.monotonic()
    with _LOGIN_ATTEMPTS_LOCK:
        attempt_data = _LOGIN_ATTEMPTS.get(key)
        if not attempt_data:
            return 0

        blocked_until = attempt_data.get('blocked_until', 0)
        if blocked_until <= now:
            return 0

        return int(blocked_until - now) + 1


def register_failed_login(username, remote_addr):
    key = _build_login_attempt_key(username, remote_addr)
    now = time.monotonic()
    with _LOGIN_ATTEMPTS_LOCK:
        attempt_data = _LOGIN_ATTEMPTS.setdefault(key, {'failures': 0, 'blocked_until': 0})
        attempt_data['failures'] += 1
        if attempt_data['failures'] >= LOGIN_FAILURE_THRESHOLD:
            exponent = attempt_data['failures'] - LOGIN_FAILURE_THRESHOLD
            delay = LOGIN_BACKOFF_BASE_SECONDS * (2 ** exponent)
            attempt_data['blocked_until'] = now + delay
            return delay
        return 0


def clear_failed_login(username, remote_addr):
    key = _build_login_attempt_key(username, remote_addr)
    with _LOGIN_ATTEMPTS_LOCK:
        _LOGIN_ATTEMPTS.pop(key, None)


def count_users():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT COUNT(*) FROM users')
    user_count = cursor.fetchone()[0]
    conn.close()
    return int(user_count or 0)


def save_config_values(section, updates):
    parser = configparser.ConfigParser(allow_no_value=True)
    parser.read(CONFIG_FILE)
    if not parser.has_section(section):
        parser.add_section(section)

    for key, value in updates.items():
        parser.set(section, key, '' if value is None else str(value))

    with open(CONFIG_FILE, 'w', encoding='utf-8') as config_file:
        parser.write(config_file)

    config.update(load_config())


def create_bootstrap_admin_user():
    bootstrap_username = config.get('bootstrap_admin_username', 'admin')
    bootstrap_password = config.get('bootstrap_admin_password', 'admin')
    bootstrap_agent_name = config.get('bootstrap_admin_agent_name', 'Amministratore')
    password_hash = build_password_hash(bootstrap_password)

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO users (username, password, phone, agent_name, email)
        VALUES (%s, %s, %s, %s, %s)
        """,
        (bootstrap_username, password_hash, '', bootstrap_agent_name, ''),
    )
    conn.commit()
    user_id = cursor.lastrowid
    conn.close()

    save_config_values('Bootstrap', {
        'admin_password': '',
        'pending_user_id': user_id,
    })

    return User(user_id, bootstrap_username, '', bootstrap_agent_name, '')


def is_bootstrap_setup_pending_for_user(user):
    if not user:
        return False
    pending_user_id = int(config.get('bootstrap_pending_user_id') or 0)
    return bool(pending_user_id and getattr(user, 'id', None) == pending_user_id)


def normalize_pdf_request(payload):
    if not isinstance(payload, dict):
        raise ValueError('Payload non valido.')

    custom_order = []
    for item in payload.get('custom_order', []):
        normalized_item = sanitize_text(item, max_length=150)
        if normalized_item:
            custom_order.append(normalized_item)

    products = []
    for product in payload.get('products', []):
        if not isinstance(product, dict):
            continue

        item_type = sanitize_text(product.get('item_type') or 'catalog', max_length=20).lower()
        order_key = sanitize_text(product.get('order_key'), max_length=180)

        custom_price = product.get('custom_price')
        if custom_price in ('', None):
            custom_price = None
        else:
            custom_price = round(float(custom_price), 2)
            if custom_price < 0:
                raise ValueError('Il prezzo non può essere negativo.')

        selected_listino = sanitize_text(product.get('selected_listino'), max_length=80)
        resolved_price = product.get('resolved_price')
        if resolved_price in ('', None):
            resolved_price = None
        else:
            resolved_price = round(float(resolved_price), 2)

        if item_type == 'manual':
            manual_id = sanitize_text(product.get('manual_id'), max_length=80)
            name = sanitize_text(product.get('nome'), max_length=150)
            if not manual_id or not name:
                raise ValueError('I prodotti fuori catalogo devono avere almeno ID e nome.')

            products.append(
                {
                    'item_type': 'manual',
                    'manual_id': manual_id,
                    'order_key': order_key or f'[[MANUAL:{manual_id}]]',
                    'codice': '',
                    'nome': name,
                    'descr': sanitize_text(product.get('descr'), max_length=5000),
                    'url_img': sanitize_optional_url(product.get('url_img')),
                    'selected_listino': None,
                    'custom_price': custom_price,
                    'resolved_price': resolved_price,
                }
            )
            continue

        code = sanitize_text(product.get('codice'), max_length=80)
        if not code:
            continue

        products.append(
            {
                'item_type': 'catalog',
                'order_key': order_key or code,
                'codice': code,
                'selected_listino': selected_listino or None,
                'custom_price': custom_price,
                'resolved_price': resolved_price,
            }
        )

    image_position = sanitize_text(payload.get('layout_settings', {}).get('image_position', 'left'), max_length=10)
    if image_position not in ALLOWED_IMAGE_POSITIONS:
        image_position = 'left'

    image_width = payload.get('layout_settings', {}).get('image_width', 0.25)
    image_width = min(max(float(image_width), 0.10), 0.50)

    color_settings = {
        'main_bg': payload.get('color_settings', {}).get('main_bg', 'white'),
        'image_bg': payload.get('color_settings', {}).get('image_bg', 'white'),
        'text_bg': payload.get('color_settings', {}).get('text_bg', 'white'),
    }
    for key, value in list(color_settings.items()):
        color_settings[key] = value if value in ALLOWED_COLORS else 'white'

    border_settings = {
        'all': bool(payload.get('border_settings', {}).get('all', False)),
        'top': bool(payload.get('border_settings', {}).get('top', False)),
        'bottom': bool(payload.get('border_settings', {}).get('bottom', False)),
        'inner_v': bool(payload.get('border_settings', {}).get('inner_v', False)),
    }

    raw_pdf_options = payload.get('pdf_options') if isinstance(payload.get('pdf_options'), dict) else {}

    pdf_theme = sanitize_text(raw_pdf_options.get('theme', 'brand'), max_length=20).lower() or 'brand'
    if pdf_theme not in ALLOWED_PDF_THEMES:
        pdf_theme = 'brand'

    density = sanitize_text(raw_pdf_options.get('density', 'balanced'), max_length=20).lower() or 'balanced'
    if density not in ALLOWED_PDF_DENSITIES:
        density = 'balanced'

    product_layout = sanitize_text(raw_pdf_options.get('product_layout', 'standard'), max_length=20).lower() or 'standard'
    if product_layout not in ALLOWED_PRODUCT_LAYOUTS:
        product_layout = 'standard'

    section_page_mode = sanitize_text(raw_pdf_options.get('section_page_mode', 'separate'), max_length=20).lower() or 'separate'
    if section_page_mode not in ALLOWED_SECTION_PAGE_MODES:
        section_page_mode = 'separate'

    products_per_page = raw_pdf_options.get('products_per_page', 4)
    try:
        products_per_page = int(products_per_page)
    except (TypeError, ValueError):
        products_per_page = 4
    products_per_page = min(max(products_per_page, 1), 8)
    company_pdf_settings = load_company_pdf_settings()

    pdf_options = {
        'theme': pdf_theme,
        'density': density,
        'product_layout': product_layout,
        'section_page_mode': section_page_mode,
        'products_per_page': products_per_page,
        'document_title': sanitize_text(raw_pdf_options.get('document_title'), max_length=150),
        'cover_subtitle': sanitize_text(raw_pdf_options.get('cover_subtitle'), max_length=200),
        'cover_header_text': company_pdf_settings.get('cover_header_text', ''),
        'intro_message': sanitize_text(raw_pdf_options.get('intro_message'), max_length=1500),
        'footer_text': sanitize_text(raw_pdf_options.get('footer_text'), max_length=180),
        'show_cover_logo': bool(raw_pdf_options.get('show_cover_logo', True)),
        'show_cover_contacts': bool(raw_pdf_options.get('show_cover_contacts', True)),
        'show_cover_date': bool(raw_pdf_options.get('show_cover_date', True)),
        'show_header_logo': bool(raw_pdf_options.get('show_header_logo', True)),
        'show_prices': bool(raw_pdf_options.get('show_prices', True)),
        'show_sku': bool(raw_pdf_options.get('show_sku', True)),
        'show_description': bool(raw_pdf_options.get('show_description', True)),
        'show_image': bool(raw_pdf_options.get('show_image', True)),
        'show_page_numbers': bool(raw_pdf_options.get('show_page_numbers', True)),
        'show_manual_badge': bool(raw_pdf_options.get('show_manual_badge', True)),
    }

    return {
        'client_name': sanitize_text(payload.get('client_name'), max_length=120),
        'client_header': sanitize_text(payload.get('client_header'), max_length=600),
        'client_date': sanitize_text(payload.get('client_date'), max_length=40),
        'is_persistent': bool(payload.get('is_persistent', False)),
        'custom_order': custom_order,
        'products': products,
        'layout_settings': {'image_position': image_position, 'image_width': image_width},
        'color_settings': color_settings,
        'border_settings': border_settings,
        'pdf_options': pdf_options,
    }


def build_download_name(client_name, client_date):
    base_name = client_name or 'catalogo'
    safe_name = re.sub(r'[^A-Za-z0-9_-]+', '-', base_name).strip('-').lower() or 'catalogo'
    safe_date = re.sub(r'[^0-9-]+', '-', client_date).strip('-') if client_date else ''
    if safe_date:
        return f'{safe_name}-{safe_date}.pdf'
    return f'{safe_name}.pdf'


def build_product_index(products):
    return {product['codice']: dict(product) for product in products if product.get('codice')}


def ensure_catalog_data(force_sync=False):
    sync_info = get_catalog_sync_info(CATALOG_DB)
    should_sync = force_sync or sync_info['product_count'] == 0

    if not should_sync and sync_info['last_full_sync']:
        try:
            last_sync = datetime.fromisoformat(sync_info['last_full_sync'])
            if last_sync.tzinfo is None:
                last_sync = last_sync.replace(tzinfo=timezone.utc)
            should_sync = datetime.now(timezone.utc) - last_sync > CATALOG_SYNC_MAX_AGE
        except ValueError:
            should_sync = True

    if should_sync:
        products, categories = get_data_with_cache(cache, config)
        if products is None or categories is None:
            raise RuntimeError('Errore nel recupero dati da WooCommerce')
        replace_catalog(CATALOG_DB, products, categories)


def get_catalog_snapshot():
    ensure_catalog_data()
    return list_all_catalog_data(CATALOG_DB)


def get_quote_codes(pdf_data):
    return [
        product['codice']
        for product in pdf_data.get('products', [])
        if product.get('item_type') != 'manual' and product.get('codice')
    ]


def get_live_price_index(pdf_data):
    if not get_quote_codes(pdf_data):
        return {}
    return get_current_prices_by_codes(config, get_quote_codes(pdf_data))


def collect_price_validation(pdf_data, cached_products, live_price_index):
    cached_index = build_product_index(cached_products)
    price_updates = []
    manual_price_alerts = []

    for product in pdf_data.get('products', []):
        if product.get('item_type') == 'manual':
            continue

        code = product.get('codice')
        cached_product = cached_index.get(code)
        if cached_product is None:
            continue

        product_name = cached_product.get('nome', code)
        live_prices = live_price_index.get(code) or {}

        if product.get('custom_price') is not None:
            listino_6_price = live_prices.get(LISTINO_6_KEY)
            if listino_6_price is None:
                listino_6_price = (cached_product.get('prices') or {}).get(LISTINO_6_KEY)

            manual_price = round(product['custom_price'], 2)
            if listino_6_price is not None:
                listino_6_price = round(float(listino_6_price), 2)
                if manual_price < listino_6_price:
                    manual_price_alerts.append(
                        {
                            'codice': code,
                            'nome': product_name,
                            'manual_price': manual_price,
                            'listino_6_price': listino_6_price,
                        }
                    )
            continue

        selected_listino = product.get('selected_listino')
        if not selected_listino:
            continue

        current_live_price = live_prices.get(selected_listino)
        if current_live_price is None:
            continue

        quote_price = product.get('resolved_price')
        if quote_price is None:
            quote_price = (cached_product.get('prices') or {}).get(selected_listino)
        if quote_price is None:
            continue

        current_live_price = round(float(current_live_price), 2)
        quote_price = round(float(quote_price), 2)

        if current_live_price != quote_price:
            price_updates.append(
                {
                    'codice': code,
                    'nome': product_name,
                    'selected_listino': selected_listino,
                    'listino_label': config['price_lists'].get(selected_listino, selected_listino),
                    'quote_price': quote_price,
                    'current_price': current_live_price,
                }
            )

    return {'price_updates': price_updates, 'manual_price_alerts': manual_price_alerts}


def apply_final_prices(pdf_data, product_index, live_price_index, apply_price_updates):
    for product in pdf_data.get('products', []):
        if product.get('item_type') == 'manual':
            continue

        code = product.get('codice')
        target_product = product_index.get(code)
        if target_product is None:
            continue

        target_product['selected_listino'] = product.get('selected_listino')
        target_product['custom_price'] = product.get('custom_price')
        target_product['resolved_price'] = product.get('resolved_price')

        final_price = None
        if product.get('custom_price') is not None:
            final_price = round(float(product['custom_price']), 2)
        elif product.get('selected_listino'):
            if apply_price_updates:
                final_price = (live_price_index.get(code) or {}).get(product['selected_listino'])
            if final_price is None:
                final_price = product.get('resolved_price')
            if final_price is None:
                final_price = (target_product.get('prices') or {}).get(product['selected_listino'])

        if final_price is not None:
            final_price = round(float(final_price), 2)

        if apply_price_updates and code in live_price_index:
            target_product['prices'] = {**target_product.get('prices', {}), **live_price_index[code]}

        target_product['final_price'] = final_price
        product['resolved_price'] = final_price


def build_pdf_products(pdf_data, catalog_products):
    product_map = build_product_index(catalog_products)
    manual_products = []

    for product in pdf_data.get('products', []):
        if product.get('item_type') != 'manual':
            continue

        final_price = product.get('custom_price')
        if final_price is None:
            final_price = product.get('resolved_price')
        if final_price is not None:
            final_price = round(float(final_price), 2)

        manual_products.append(
            {
                'item_type': 'manual',
                'order_key': product.get('order_key') or f"[[MANUAL:{product.get('manual_id', '')}]]",
                'codice': 'FUORI CATALOGO',
                'nome': product.get('nome', ''),
                'descr': product.get('descr', ''),
                'url_img': product.get('url_img', ''),
                'prices': {},
                'selected_listino': None,
                'custom_price': final_price,
                'resolved_price': final_price,
                'final_price': final_price,
            }
        )

    return list(product_map.values()) + manual_products

@login_manager.user_loader
def load_user(user_id):
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT id, username, phone, agent_name, email FROM users WHERE id = %s", (user_id,))
        user_data = cursor.fetchone()
        conn.close()
        return User(*user_data) if user_data else None
    except Exception as e:
        logging.error(f"Errore in load_user: {e}")
        return None


@app.before_request
def enforce_bootstrap_password_change():
    if not current_user.is_authenticated:
        return None

    if not is_bootstrap_setup_pending_for_user(current_user):
        session.pop('force_admin_setup', None)
        return None

    session['force_admin_setup'] = True
    allowed_endpoints = {'first_admin_setup', 'logout', 'static'}
    if request.endpoint in allowed_endpoints or (request.endpoint or '').startswith('static'):
        return None
    return redirect(url_for('first_admin_setup'))

# --- ROTTE ---
@app.route('/health')
def health():
    sync_info = get_catalog_sync_info(CATALOG_DB)
    return jsonify({'status': 'ok', 'catalog': sync_info})


@app.route('/login', methods=['GET', 'POST'])
def login():
    bootstrap_available = False
    try:
        bootstrap_available = count_users() == 0 and bool(config.get('bootstrap_admin_password'))
    except Exception:
        bootstrap_available = False

    if request.method == 'POST':
        username, password = request.form.get('username'), request.form.get('password')
        if not username or not password: return render_template('login.html', error="Inserire credenziali.", bootstrap_available=bootstrap_available, bootstrap_username=config.get('bootstrap_admin_username', 'admin'))
        remaining_delay = get_login_backoff_delay(username, request.remote_addr)
        if remaining_delay > 0:
            return render_template('login.html', error=f"Troppi tentativi falliti. Attendi circa {remaining_delay} secondi e riprova.", bootstrap_available=bootstrap_available, bootstrap_username=config.get('bootstrap_admin_username', 'admin'))
        try:
            if count_users() == 0:
                bootstrap_username = config.get('bootstrap_admin_username', 'admin')
                bootstrap_password = config.get('bootstrap_admin_password', 'admin')

                if not bootstrap_password:
                    return render_template('login.html', error='Nessun utente presente. Configura le credenziali bootstrap nel file config.ini.', bootstrap_available=False, bootstrap_username=bootstrap_username)

                if username == bootstrap_username and password == bootstrap_password:
                    user_obj = create_bootstrap_admin_user()
                    clear_failed_login(username, request.remote_addr)
                    login_user(user_obj)
                    session['force_admin_setup'] = True
                    return redirect(url_for('first_admin_setup'))

                enforced_delay = register_failed_login(username, request.remote_addr)
                if enforced_delay > 0:
                    return render_template('login.html', error=f"Credenziali bootstrap non valide. Attendi {enforced_delay} secondi prima del prossimo tentativo.", bootstrap_available=True, bootstrap_username=bootstrap_username)
                return render_template('login.html', error='Nessun utente presente. Usa le credenziali bootstrap configurate nel file config.ini.', bootstrap_available=True, bootstrap_username=bootstrap_username)

            conn = get_db_connection()
            cursor = conn.cursor()
            cursor.execute("SELECT id, username, password, phone, agent_name, email FROM users WHERE username = %s", (username,))
            user_data = cursor.fetchone()
            conn.close()
            if user_data:
                user_id, db_username, stored_hash, phone, agent_name, email = user_data
                if verify_password_hash(password, stored_hash):
                    clear_failed_login(username, request.remote_addr)
                    user_obj = User(user_id, db_username, phone, agent_name, email)
                    login_user(user_obj)
                    if is_bootstrap_setup_pending_for_user(user_obj):
                        session['force_admin_setup'] = True
                        return redirect(url_for('first_admin_setup'))
                    return redirect(url_for('dashboard'))
            enforced_delay = register_failed_login(username, request.remote_addr)
            if enforced_delay > 0:
                return render_template('login.html', error=f"Credenziali non valide. Attendi {enforced_delay} secondi prima del prossimo tentativo.", bootstrap_available=bootstrap_available, bootstrap_username=config.get('bootstrap_admin_username', 'admin'))
            return render_template('login.html', error="Credenziali non valide.", bootstrap_available=bootstrap_available, bootstrap_username=config.get('bootstrap_admin_username', 'admin'))
        except Exception as e:
            logging.error(f"Errore critico nel login: {e}", exc_info=True)
            return render_template('login.html', error="Errore del server.", bootstrap_available=bootstrap_available, bootstrap_username=config.get('bootstrap_admin_username', 'admin'))
    return render_template('login.html', bootstrap_available=bootstrap_available, bootstrap_username=config.get('bootstrap_admin_username', 'admin'))


@app.route('/first-admin-setup', methods=['GET', 'POST'])
@login_required
def first_admin_setup():
    if not is_bootstrap_setup_pending_for_user(current_user):
        session.pop('force_admin_setup', None)
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        try:
            username = sanitize_text(request.form.get('username'), max_length=80)
            agent_name = sanitize_text(request.form.get('agent_name'), max_length=120)
            phone = sanitize_text(request.form.get('phone'), max_length=60)
            email = sanitize_optional_email(request.form.get('email'))
            password = sanitize_required_password(request.form.get('password'))
            password_confirm = sanitize_required_password(request.form.get('password_confirm'))

            if password != password_confirm:
                raise ValueError('Le password non coincidono.')
            if not username or not agent_name:
                raise ValueError('Username e nome amministratore sono obbligatori.')

            conn = get_db_connection()
            cursor = conn.cursor()
            cursor.execute('SELECT id FROM users WHERE username = %s AND id != %s', (username, current_user.id))
            if cursor.fetchone():
                conn.close()
                raise ValueError('Esiste gia un utente con questo username.')

            password_hash = build_password_hash(password)
            cursor.execute(
                """
                UPDATE users
                SET username = %s, password = %s, phone = %s, agent_name = %s, email = %s
                WHERE id = %s
                """,
                (username, password_hash, phone, agent_name, email, current_user.id),
            )
            conn.commit()
            conn.close()

            save_config_values('App', {'admin_username': username})
            save_config_values('Bootstrap', {'pending_user_id': 0})

            current_user.username = username
            current_user.agent_name = agent_name
            current_user.phone = phone
            current_user.email = email
            session.pop('force_admin_setup', None)

            return redirect(url_for('dashboard'))
        except ValueError as e:
            return render_template('first_admin_setup.html', error=str(e), bootstrap_username=config.get('bootstrap_admin_username', 'admin'), user=current_user)
        except Exception as e:
            logging.error('Errore setup primo admin: %s', e, exc_info=True)
            return render_template('first_admin_setup.html', error='Errore durante il salvataggio del primo amministratore.', bootstrap_username=config.get('bootstrap_admin_username', 'admin'), user=current_user)

    return render_template('first_admin_setup.html', bootstrap_username=config.get('bootstrap_admin_username', 'admin'), user=current_user)

@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('login'))

@app.route('/')
@login_required
def dashboard():
    # Passa l'intero oggetto utente al template per popolare i campi del form
    return render_template('dashboard.html', user=current_user, company_pdf_settings=load_company_pdf_settings())


@app.route('/admin/users', methods=['GET'])
@login_required
@admin_required
def admin_users():
    return render_template(
        'users_admin.html',
        user=current_user,
        users=fetch_all_users(),
        admin_username=config.get('admin_username', ''),
        company_pdf_settings=load_company_pdf_settings(),
        success=request.args.get('success', ''),
        error=request.args.get('error', ''),
    )


@app.route('/admin/company-pdf-settings', methods=['POST'])
@login_required
@admin_required
def update_company_pdf_settings_route():
    try:
        save_company_pdf_settings({
            'cover_header_text': request.form.get('cover_header_text'),
        })
        return redirect(url_for('admin_users', success='Intestazione PDF globale aggiornata con successo.'))
    except ValueError as e:
        return redirect(url_for('admin_users', error=str(e)))
    except Exception as e:
        logging.error('Errore aggiornamento impostazioni PDF globali: %s', e, exc_info=True)
        return redirect(url_for('admin_users', error='Errore durante il salvataggio delle impostazioni PDF globali.'))


@app.route('/admin/users', methods=['POST'])
@login_required
@admin_required
def create_user_route():
    try:
        username = sanitize_text(request.form.get('username'), max_length=80)
        agent_name = sanitize_text(request.form.get('agent_name'), max_length=120)
        phone = sanitize_text(request.form.get('phone'), max_length=60)
        email = sanitize_optional_email(request.form.get('email'))
        password_hash = build_password_hash(request.form.get('password'))

        if not username or not agent_name:
            raise ValueError('Username e nome agente sono obbligatori.')

        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT id FROM users WHERE username = %s', (username,))
        if cursor.fetchone():
            conn.close()
            raise ValueError('Esiste gia un utente con questo username.')

        cursor.execute(
            """
            INSERT INTO users (username, password, phone, agent_name, email)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (username, password_hash, phone, agent_name, email),
        )
        conn.commit()
        conn.close()
        return redirect(url_for('admin_users', success='Utente creato con successo.'))
    except ValueError as e:
        return redirect(url_for('admin_users', error=str(e)))
    except Exception as e:
        logging.error('Errore creazione utente: %s', e, exc_info=True)
        return redirect(url_for('admin_users', error='Errore durante la creazione utente.'))


@app.route('/admin/users/<int:user_id>/update', methods=['POST'])
@login_required
@admin_required
def update_user_route(user_id):
    try:
        username = sanitize_text(request.form.get('username'), max_length=80)
        agent_name = sanitize_text(request.form.get('agent_name'), max_length=120)
        phone = sanitize_text(request.form.get('phone'), max_length=60)
        email = sanitize_optional_email(request.form.get('email'))
        new_password = request.form.get('password', '').strip()

        if not username or not agent_name:
            raise ValueError('Username e nome agente sono obbligatori.')

        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT id FROM users WHERE username = %s AND id != %s', (username, user_id))
        if cursor.fetchone():
            conn.close()
            raise ValueError('Esiste gia un altro utente con questo username.')

        if new_password:
            password_hash = build_password_hash(new_password)
            cursor.execute(
                """
                UPDATE users
                SET username = %s, password = %s, phone = %s, agent_name = %s, email = %s
                WHERE id = %s
                """,
                (username, password_hash, phone, agent_name, email, user_id),
            )
        else:
            cursor.execute(
                """
                UPDATE users
                SET username = %s, phone = %s, agent_name = %s, email = %s
                WHERE id = %s
                """,
                (username, phone, agent_name, email, user_id),
            )

        conn.commit()
        conn.close()
        return redirect(url_for('admin_users', success='Utente aggiornato con successo.'))
    except ValueError as e:
        return redirect(url_for('admin_users', error=str(e)))
    except Exception as e:
        logging.error('Errore aggiornamento utente: %s', e, exc_info=True)
        return redirect(url_for('admin_users', error='Errore durante l\'aggiornamento utente.'))


@app.route('/admin/users/<int:user_id>/delete', methods=['POST'])
@login_required
@admin_required
def delete_user_route(user_id):
    if user_id == current_user.id:
        return redirect(url_for('admin_users', error='Non puoi eliminare il tuo utente amministratore.'))

    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('DELETE FROM users WHERE id = %s', (user_id,))
        conn.commit()
        conn.close()
        return redirect(url_for('admin_users', success='Utente eliminato con successo.'))
    except Exception as e:
        logging.error('Errore eliminazione utente: %s', e, exc_info=True)
        return redirect(url_for('admin_users', error='Errore durante l\'eliminazione utente.'))


@app.route('/recent_sessions', methods=['GET'])
@login_required
def recent_sessions_index():
    sessions = list_recent_sessions(RECENT_SESSIONS_DB, current_user.id, limit=MAX_RECENT_SESSIONS)
    return jsonify({'sessions': sessions})


@app.route('/recent_sessions', methods=['POST'])
@login_required
def save_recent_session_route():
    try:
        payload = normalize_pdf_request(request.get_json(silent=True) or {})
    except ValueError as e:
        return jsonify({'message': str(e)}), 400

    if not payload['custom_order']:
        return jsonify({'message': 'La lista dei prodotti è vuota.'}), 400

    try:
        session_id = save_recent_session(
            RECENT_SESSIONS_DB,
            current_user.id,
            payload,
            limit=MAX_RECENT_SESSIONS,
            persistent_limit=MAX_PERSISTENT_SESSIONS,
        )
    except ValueError as e:
        return jsonify({'message': str(e)}), 400

    return jsonify({'message': 'Bozza salvata con successo.', 'session_id': session_id})


@app.route('/recent_sessions/<session_id>', methods=['GET'])
@login_required
def recent_session_detail(session_id):
    recent_session = get_recent_session(RECENT_SESSIONS_DB, current_user.id, session_id)
    if recent_session is None:
        return jsonify({'message': 'Sessione non trovata.'}), 404
    return jsonify(recent_session)


@app.route('/recent_sessions/<session_id>/persistent', methods=['PATCH'])
@login_required
def update_recent_session_persistent(session_id):
    data = request.get_json(silent=True) or {}
    is_persistent = bool(data.get('is_persistent', False))

    try:
        updated = set_session_persistent(
            RECENT_SESSIONS_DB,
            current_user.id,
            session_id,
            is_persistent,
            limit=MAX_RECENT_SESSIONS,
            persistent_limit=MAX_PERSISTENT_SESSIONS,
        )
    except ValueError as e:
        return jsonify({'message': str(e)}), 400

    if not updated:
        return jsonify({'message': 'Sessione non trovata.'}), 404

    return jsonify({'message': 'Stato salvato aggiornato.'})


@app.route('/validate_pdf', methods=['POST'])
@login_required
def validate_pdf_route():
    raw_payload = request.get_json(silent=True) or {}

    try:
        pdf_data = normalize_pdf_request(raw_payload)
    except ValueError as e:
        return jsonify({'message': str(e)}), 400

    if not pdf_data['custom_order']:
        return jsonify({'message': 'La lista dei prodotti è vuota.'}), 400

    try:
        ensure_catalog_data()
    except RuntimeError as e:
        return jsonify({'message': str(e)}), 500

    quote_codes = get_quote_codes(pdf_data)
    products = get_catalog_products_by_codes(CATALOG_DB, quote_codes)
    if quote_codes and len(products) < len(set(quote_codes)):
        return jsonify({'message': 'Dati prodotti non disponibili'}), 500

    try:
        live_price_index = get_live_price_index(pdf_data)
    except RuntimeError as e:
        return jsonify({'message': str(e)}), 502

    return jsonify(collect_price_validation(pdf_data, products, live_price_index))

@app.route('/data', methods=['GET'])
@login_required
def get_all_data():
    try:
        products, categories = get_catalog_snapshot()
    except RuntimeError as e:
        return jsonify({"message": str(e)}), 500
    return jsonify({"products": products, "categories": categories, "price_lists": config['price_lists']})

@app.route('/update_contact', methods=['POST'])
@login_required
def update_contact():
    """
    Aggiorna i dati di contatto dell'utente loggato nel database.
    """
    try:
        data = request.get_json(silent=True) or {}
        new_name = sanitize_text(data.get('agent_name'), max_length=120)
        new_phone = sanitize_text(data.get('phone'), max_length=60)
        new_email = sanitize_optional_email(data.get('email'))

        conn = get_db_connection()
        cursor = conn.cursor()
        
        query = "UPDATE users SET agent_name = %s, phone = %s, email = %s WHERE id = %s"
        cursor.execute(query, (new_name, new_phone, new_email, current_user.id))
        
        conn.commit()
        conn.close()

        current_user.agent_name = new_name
        current_user.phone = new_phone
        current_user.email = new_email
        
        logging.info(f"Dati di contatto aggiornati per l'utente ID: {current_user.id}")
        return jsonify({"message": "Dati di contatto aggiornati con successo!"})

    except ValueError as e:
        return jsonify({"message": str(e)}), 400
    except Exception as e:
        logging.error(f"Errore durante l'aggiornamento dei contatti: {e}", exc_info=True)
        return jsonify({"message": "Errore durante il salvataggio."}), 500

@app.route('/generate_pdf', methods=['POST'])
@login_required
def create_pdf_route():
    raw_payload = request.get_json(silent=True) or {}
    try:
        ensure_catalog_data()
    except RuntimeError as e:
        return jsonify({"message": str(e)}), 500

    try:
        pdf_data = normalize_pdf_request(raw_payload)
    except ValueError as e:
        return jsonify({"message": str(e)}), 400

    if not pdf_data['custom_order']:
        return jsonify({"message": "La lista dei prodotti è vuota."}), 400

    quote_codes = get_quote_codes(pdf_data)
    products = get_catalog_products_by_codes(CATALOG_DB, quote_codes)
    if quote_codes and len(products) < len(set(quote_codes)):
        return jsonify({"message": "Dati prodotti non disponibili"}), 500

    reviewed_price_updates = bool(raw_payload.get('reviewed_price_updates', False))
    apply_price_updates = bool(raw_payload.get('apply_price_updates', False))
    confirm_manual_price_alerts = bool(raw_payload.get('confirm_manual_price_alerts', False))

    try:
        live_price_index = get_live_price_index(pdf_data)
    except RuntimeError as e:
        return jsonify({"message": str(e)}), 502

    validation = collect_price_validation(pdf_data, products, live_price_index)
    if validation['price_updates'] and not reviewed_price_updates:
        return jsonify({
            "message": "Alcuni prodotti hanno un prezzo aggiornato su WooCommerce.",
            **validation,
        }), 409

    if validation['manual_price_alerts'] and not confirm_manual_price_alerts:
        return jsonify({
            "message": "Sono presenti prezzi manuali sotto listino 6: serve conferma prima di generare il PDF.",
            **validation,
        }), 409

    # I dati di contatto vengono presi dall'utente loggato, non più dal form di layout
    pdf_data['contact_info'] = {'name': current_user.agent_name, 'phone': current_user.phone, 'email': current_user.email}

    product_map = build_product_index(products)
    apply_final_prices(pdf_data, product_map, live_price_index, apply_price_updates)
    pdf_products = build_pdf_products(pdf_data, list(product_map.values()))

    output_pdf_path = None
    try:
        if validation['manual_price_alerts']:
            send_manual_price_alert_email(
                validation['manual_price_alerts'],
                pdf_data['contact_info'],
                {'client_name': pdf_data.get('client_name', ''), 'client_date': pdf_data.get('client_date', '')},
                config,
            )
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp: output_pdf_path = tmp.name
        create_catalogue_pdf(output_pdf_path, pdf_products, pdf_data, config)
        save_recent_session(
            RECENT_SESSIONS_DB,
            current_user.id,
            pdf_data,
            limit=MAX_RECENT_SESSIONS,
            persistent_limit=MAX_PERSISTENT_SESSIONS,
        )
        download_name = build_download_name(pdf_data.get('client_name'), pdf_data.get('client_date'))
        return send_file(output_pdf_path, as_attachment=True, download_name=download_name)
    except ValueError as e:
        return jsonify({"message": str(e)}), 400
    except Exception as e:
        logging.error(f"Errore generazione PDF: {e}", exc_info=True)
        return jsonify({"message": "Errore interno"}), 500
    finally:
        if output_pdf_path and os.path.exists(output_pdf_path): os.remove(output_pdf_path)

if __name__ == "__main__":
    app.run(host='0.0.0.0', port=5000, debug=False)
