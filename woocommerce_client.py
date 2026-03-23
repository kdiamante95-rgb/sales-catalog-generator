# woocommerce_client.py

import logging
import requests
import html
from time import time


def _chunked(items, chunk_size):
    for index in range(0, len(items), chunk_size):
        yield items[index:index + chunk_size]


def _get_verify_value(config):
    ca_bundle = config.get('http_ca_bundle')
    if ca_bundle:
        return ca_bundle
    return bool(config.get('http_verify_ssl', True))

class Cache:
    def __init__(self, duration):
        self.products, self.category_hierarchy, self._last_load_time, self._duration = None, None, 0, duration
    def is_valid(self): return self.products is not None and (time() - self._last_load_time) < self._duration
    def get_data(self): return self.products, self.category_hierarchy
    def set_data(self, products, category_hierarchy):
        self.products, self.category_hierarchy, self._last_load_time = products, category_hierarchy, time()
        logging.info(f"Cache aggiornata con {len(products)} prodotti.")

def _fetch_all_from_woocommerce(endpoint_url, auth_keys, verify):
    items, page = [], 1
    while True:
        try:
            response = requests.get(endpoint_url, auth=auth_keys, params={"per_page": 100, "page": page}, timeout=20, verify=verify)
            response.raise_for_status()
            data = response.json()
            if not data: break
            items.extend(data)
            page += 1
        except requests.RequestException as e:
            logging.error(f"Errore API WooCommerce per {endpoint_url}: {e}")
            return None
    return items

def _safe_price(value):
    try:
        return float(value) if value and str(value).strip() != '' else None
    except (ValueError, TypeError):
        return None

def _parse_products(products_data, price_lists_config):
    products = []
    config_roles_map = {str(role).strip().lower(): listino_key for listino_key, role in price_lists_config.items()}

    for item in products_data:
        prices = {key: None for key in price_lists_config}
        
        # Gestione prezzo regular
        regular_price = _safe_price(item.get("regular_price"))
        if regular_price is not None:
            if 'regular' in config_roles_map:
                prices[config_roles_map['regular']] = regular_price
        
        meta_data = {meta['key']: meta['value'] for meta in item.get("meta_data", [])}
        role_prices_list = meta_data.get('mrbp_role', [])

        if isinstance(role_prices_list, list):
            for price_entry in role_prices_list:
                if not isinstance(price_entry, dict): continue
                
                price_value = _safe_price(price_entry.get('mrbp_regular_price'))
                if price_value is None: continue

                role_slug = None
                for key in price_entry.keys():
                    if key not in ['mrbp_regular_price', 'mrbp_sale_price']:
                        role_slug = str(key).strip().lower()
                        break

                if role_slug in config_roles_map:
                    listino_key = config_roles_map[role_slug]
                    prices[listino_key] = price_value

        images_list = item.get("images", [])
        image_url = images_list[0].get("src", "") if images_list else ""
        
        product = {
            'nome': html.unescape(item.get("name", "")),
            'descr': item.get("description", ""),
            'url_img': image_url,
            'codice': item.get("sku", ""),
            'category_ids': [cat["id"] for cat in item.get("categories", [])],
            'prices': prices,
            'selected_listino': None,
            'custom_price': None
        }
        products.append(product)
        
    return products

def _build_category_hierarchy(categories_data):
    if not categories_data: return {}
    categories = {cat['id']: {'id': cat['id'], 'name': cat['name'], 'parent': cat['parent'], 'children': []} for cat in categories_data}
    hierarchy = {}
    for cat_id, cat in categories.items():
        if cat['parent'] == 0: hierarchy[cat_id] = cat
        elif cat['parent'] in categories: categories[cat['parent']]['children'].append(cat)
    return hierarchy

def get_data_with_cache(cache, config):
    if cache.is_valid():
        logging.info("Dati caricati dalla cache.")
        return cache.get_data()

    logging.info("Cache scaduta. Recupero dati da WooCommerce...")
    auth_keys = (config.get('wc_key'), config.get('wc_secret'))
    wc_products_url = config.get('wc_url')
    verify = _get_verify_value(config)
    
    if not all(auth_keys) or not wc_products_url:
        logging.error("Credenziali o URL WooCommerce mancanti.")
        return None, None
        
    wc_categories_url = wc_products_url.replace('/products', '/products/categories')
    products_data = _fetch_all_from_woocommerce(wc_products_url, auth_keys, verify)
    categories_data = _fetch_all_from_woocommerce(wc_categories_url, auth_keys, verify)

    if products_data is None:
        logging.error("Fallito il recupero dei prodotti da WooCommerce.")
        return None, None

    products = _parse_products(products_data, config.get('price_lists', {}))
    category_hierarchy = _build_category_hierarchy(categories_data)
    
    cache.set_data(products, category_hierarchy)
    return products, category_hierarchy


def get_current_prices_by_codes(config, codes, chunk_size=50):
    unique_codes = [code for code in dict.fromkeys(code for code in codes if code)]
    if not unique_codes:
        return {}

    auth_keys = (config.get('wc_key'), config.get('wc_secret'))
    wc_products_url = config.get('wc_url')
    verify = _get_verify_value(config)
    if not all(auth_keys) or not wc_products_url:
        raise RuntimeError('Credenziali o URL WooCommerce mancanti.')

    prices_by_code = {}
    for chunk in _chunked(unique_codes, chunk_size):
        try:
            response = requests.get(
                wc_products_url,
                auth=auth_keys,
                params={"per_page": min(len(chunk), 100), "sku": ",".join(chunk)},
                timeout=20,
                verify=verify,
            )
            response.raise_for_status()
        except requests.RequestException as e:
            raise RuntimeError(f"Errore nel controllo prezzi WooCommerce: {e}") from e

        for product in _parse_products(response.json(), config.get('price_lists', {})):
            code = product.get('codice')
            if code:
                prices_by_code[code] = product.get('prices', {})

    return prices_by_code
