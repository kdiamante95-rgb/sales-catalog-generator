import os
import configparser

from catalog_store import initialize_catalog_storage, replace_catalog
from woocommerce_client import Cache, get_data_with_cache


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(BASE_DIR, 'config.ini')
DATA_DIR = os.path.join(BASE_DIR, 'data')
CATALOG_DB = os.path.join(DATA_DIR, 'catalog.sqlite3')


def load_config():
    parser = configparser.ConfigParser(allow_no_value=True)
    parser.read(CONFIG_FILE)

    def get_section_options(section_name):
        return {key: parser.get(section_name, key) for key in parser.options(section_name)} if parser.has_section(section_name) else {}

    return {
        'cache_duration': 0,
        'price_lists': get_section_options('PriceLists'),
        'wc_url': parser.get('WooCommerce', 'api_url', fallback=''),
        'wc_key': parser.get('WooCommerce', 'consumer_key', fallback=''),
        'wc_secret': parser.get('WooCommerce', 'consumer_secret', fallback=''),
        'http_verify_ssl': parser.getboolean('WooCommerce', 'verify_ssl', fallback=True),
        'http_ca_bundle': parser.get('WooCommerce', 'ca_bundle_path', fallback='').strip() or None,
    }


def main():
    config = load_config()
    cache = Cache(config['cache_duration'])

    initialize_catalog_storage(CATALOG_DB)
    products, categories = get_data_with_cache(cache, config)
    if products is None or categories is None:
        raise SystemExit('Sync catalogo fallito.')

    replace_catalog(CATALOG_DB, products, categories)
    print(f'Sync completato: {len(products)} prodotti aggiornati.')


if __name__ == '__main__':
    main()