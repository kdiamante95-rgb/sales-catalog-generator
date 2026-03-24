# Catalog Generator

Applicazione Flask per creare cataloghi PDF partendo da prodotti WooCommerce, con dashboard web per ordinamento prodotti, personalizzazione del layout e generazione del PDF finale.

## Funzionalita principali

- Import prodotti da catalogo WooCommerce
- Aggiunta di prodotti manuali fuori catalogo
- Ordinamento personalizzato di prodotti e sezioni
- Configurazione del layout PDF dalla dashboard
- Copertina con logo e intestazione aziendale globale
- Gestione utenti amministratore e utenti operativi
- Memoria bozze e sessioni recenti

## Struttura del progetto

- `app.py`: applicazione Flask e route principali
- `pdf_generator.py`: generazione del PDF con ReportLab
- `woocommerce_client.py`: recupero dati e prezzi da WooCommerce
- `catalog_store.py`: persistenza locale del catalogo sincronizzato
- `recent_sessions.py`: salvataggio bozze e sessioni recenti
- `templates/`: dashboard, login e pannello admin
- `static/`: asset frontend

## Requisiti

- Python 3.10+
- Accesso a un database MySQL per utenti e autenticazione
- Accesso alle API WooCommerce

## Installazione

1. Crea un ambiente virtuale.
2. Installa le dipendenze:

```bash
pip install -r requirements.txt
```

3. Copia il file di esempio configurazione:

```bash
cp config.example.ini config.ini
```

Su Windows PowerShell:

```powershell
Copy-Item .\config.example.ini .\config.ini
```

4. Compila `config.ini` con i tuoi valori reali.

## Avvio

Con Flask:

```bash
flask --app app run
```

Oppure tramite entrypoint WSGI:

```bash
python wsgi.py
```

## Configurazione

Il progetto usa `config.ini` per:

- chiave segreta Flask
- credenziali database
- parametri WooCommerce
- URL del logo
- SMTP per notifiche
- mapping dei listini

Il file `config.example.ini` contiene solo placeholder sicuri.

## Dati locali

Le seguenti risorse vengono create o usate localmente e non vanno versionate:

- `data/`
- `logs/`
- `config.ini`
- database SQLite locali

## Note di pubblicazione

- Questa copia e sanitizzata e non include credenziali reali.
- Prima dell'uso vanno configurati WooCommerce, database e SMTP.
- Le impostazioni globali dell'intestazione PDF vengono salvate a runtime dentro `data/`.