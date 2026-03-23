# Catalog Creator

Catalog Creator is a Flask application for building branded PDF product catalogs starting from WooCommerce data, with support for manual products, quote memory, custom section ordering, and a small admin backend for user management.

It was designed for internal sales workflows where collaborators need to quickly assemble offers, reorganize products, add non-catalog items, and export a presentation-ready PDF.

## Main Capabilities

- Import products from WooCommerce categories
- Reorder sections and products before export
- Add manual non-catalog products with custom image, description, and price
- Save recent and pinned quote sessions
- Generate PDF catalogs with a branded presentation page and category title pages
- Validate live prices before export
- Manage collaborator accounts from an admin-only backend
- Apply exponential login backoff after repeated failed attempts (testing)

## Stack

- Python 3
- Flask
- Flask-Login
- Flask-WTF
- MySQL for users
- SQLite for cached catalog and recent sessions
- ReportLab for PDF generation

## Architecture

- MySQL stores user accounts
- SQLite stores:
   - cached WooCommerce catalog data
   - recent and saved sessions
- WooCommerce is queried both for sync and for live validation before PDF export
- ReportLab handles final PDF rendering

## Project Files

- `app.py`: main Flask application
- `wsgi.py`: WSGI entry point
- `woocommerce_client.py`: WooCommerce fetching and price lookup
- `catalog_store.py`: local SQLite catalog store
- `recent_sessions.py`: saved/recent quote persistence
- `pdf_generator.py`: PDF generation and email alerts
- `sync_catalog.py`: full catalog sync script
- `templates/users_admin.html`: admin panel for managing users

## Configuration

1. Copy `config.ini.example` to `config.ini`
2. Fill in your real values for:
   - `secret_key`
   - database credentials
   - WooCommerce API credentials
   - SMTP credentials
   - logo URL
3. Set `admin_username` in `[App]` to the username allowed to manage users
4. In `[PriceLists]`, map each listino key to the corresponding Ultimate Member role/group slug

Example:

```ini
[App]
secret_key = CHANGE_ME_WITH_A_LONG_RANDOM_SECRET
admin_username = admin
cache_duration_seconds = 1800
```

## Run Locally

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

On Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

## Production Notes

- Run behind Gunicorn
- Prefer a dedicated service user
- Keep `config.ini`, `data/`, and `logs/` out of public web access
- Do not commit real credentials, SQLite files, or logs
- If deployed publicly, review image URL handling and login hardening according to your exposure model

## Security Notes

This repository is prepared for public sharing without live secrets, but you should still review all configuration and deployment values before publishing.

## Public Repository Checklist

Before pushing to GitHub, verify that you are not including:

- `config.ini` with real credentials
- `data/` and `*.sqlite3`
- logs
- virtual environments
- customer-specific values, email addresses, or internal domains you do not want to expose

## License

See `LICENSE`.
