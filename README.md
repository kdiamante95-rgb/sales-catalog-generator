# Catalog Generator

Applicazione Flask per creare cataloghi PDF partendo da prodotti WooCommerce, con dashboard web per ordinamento prodotti, personalizzazione del layout e generazione del PDF finale.

## Funzionalita principali

- Import prodotti da catalogo WooCommerce
- Aggiunta di prodotti manuali fuori catalogo
- Ordinamento personalizzato di prodotti e sezioni
- Configurazione del layout PDF dalla dashboard
- Copertina con logo e intestazione aziendale globale
- Bootstrap del primo amministratore da `config.ini`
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

Template principali:

- `templates/login.html`: login applicativo
- `templates/first_admin_setup.html`: primo accesso obbligatorio per sostituire l'admin bootstrap
- `templates/users_admin.html`: gestione utenti e intestazione PDF globale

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
- bootstrap del primo admin
- credenziali database
- parametri WooCommerce
- URL del logo
- SMTP per notifiche
- mapping dei listini

Il file `config.example.ini` contiene solo placeholder sicuri.

## Primo accesso

Se il database utenti e vuoto, l'app puo creare automaticamente il primo amministratore usando i valori della sezione `Bootstrap` nel file `config.ini`.

Configurazione esempio:

```ini
[Bootstrap]
admin_username = admin
admin_password = admin
agent_name = Amministratore
pending_user_id = 0
```

Flusso:

1. fai login con le credenziali bootstrap
2. l'app crea l'utente admin temporaneo nel database
3. vieni reindirizzato alla pagina di primo accesso
4. sei obbligato a impostare username e password definitivi
5. il bootstrap viene disattivato e l'app aggiorna l'admin reale

Nota:

- il bootstrap viene usato solo se la tabella `users` e vuota
- dopo il primo accesso, la password bootstrap viene rimossa dalla config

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
- Se vuoi pubblicare il progetto, valuta di cambiare il bootstrap di default `admin/admin` con valori piu sicuri prima del deploy.