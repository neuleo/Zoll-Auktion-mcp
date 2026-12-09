# Roadmap Phase 2: „Approval-Only“-Bieten für `zoll-auktion-mcp`

Dieses Dokument hält die gemeinsam abgestimmte Architektur für **Phase 2 (optionales automatisches Bieten mit zwingender menschlicher Freigabe)** fest, damit beim späteren Ausbau direkt darauf aufgebaut werden kann.

---

## 1. Sicherheitsgrundsatz: Technische Erzwingung statt Prompt-Vertrauen

Eine bloße Anweisung im System-Prompt (*„Frag vor jedem Gebot den Nutzer“*) reicht nicht aus: Durch LLM-Halluzinationen oder **Prompt-Injection** in fremden Artikelbeschreibungen könnte ein Agent ein direktes Biet-Tool ungewollt auslösen.

Deshalb gilt für Phase 2:
> **Hermes erhält KEIN Tool, das ein Gebot eigenständig abschließen kann.** Die Freigabe wird technisch im MCP-Server über ein **2-Phasen-Protokoll (Out-of-Band Approval)** erzwungen.

---

## 2. Geplanter Ablauf (2-Phasen-Prinzip)

### Phase A – Gebot vorbereiten (MCP-Tool `zoll_prepare_bid`)
1. Hermes ruft `zoll_prepare_bid(auction_id, max_bid_eur, reason)` auf.
2. Der Server prüft harte serverseitige Guardrails:
   - `ZOLL_BIDDING_ENABLED=true` (Standard in Phase 1: `false`).
   - `max_bid_eur <= ZOLL_MAX_BID_LIMIT_EUR` (harter globaler Euro-Deckel).
   - Optionales Tages-/Monatsbudget prüfen.
   - Auktion läuft noch und `max_bid_eur >= aktuell erforderliches Minimalgebot`.
3. Der Server schreibt einen Antrag in die bereits vorbereitete SQLite-Tabelle `bid_approvals` (`src/cron_cache.py`):
   - `request_id`, `auction_id`, `title`, `max_bid_eur`, `approval_token_hash`, `status='PENDING'`, `created_at`, `expires_at` (z. B. +10 Min.), `reason`.
4. **Es wird noch KEIN Request an `zoll-auktion.de` gesendet.**

### Phase B – Menschliche Freigabe (Out-of-Band)

Zwei Optionen stehen zur Wahl (Variante A ist am sichersten):

* **Variante A (Empfohlen – Web-Freigabe per Out-of-Band-Link):**
  * Der MCP-Server sendet direkt an deinen Push-Kanal (z. B. Telegram-Bot-API / Home Assistant / Webhook – außerhalb des LLM-Kontexts) einen Link `http://<host>:8087/approve/<einmal-token>`.
  * Auf der Seite siehst du Titel, Foto, Endzeit, aktuelles Gebot, Versandkosten und den exakten Maximalbetrag.
  * Erst nach deinem Klick auf **„Gebot verbindlich ausführen“** (+ optionaler PIN) führt der Server das Gebot auf `zoll-auktion.de` aus und setzt den Eintrag auf `EXECUTED` (Token verfällt sofort).
* **Variante B (Einmal-PIN per Push + `zoll_confirm_bid`):**
  * Der Server erzeugt einen 6-stelligen Einmal-Code und schickt ihn **nur an dein Handy** (Hermes sieht den Code in der `zoll_prepare_bid`-Antwort nicht).
  * Du schickst Hermes den Code im Chat → Hermes ruft `zoll_confirm_bid(request_id, approval_code)` auf → der Server prüft Hash, Ablaufzeit und Betrag und sendet das Gebot ab.

---

## 3. Technische Punkte auf `zoll-auktion.de` (vor Umsetzung zu verifizieren)

Bei der Live-Inspektion in Phase 1 wurde beobachtet:
* Login-Formular unter `POST /bieterbereich/bieter_login.php` nutzt `mail`, `password`, `csrf_token`, `action=login`, `letzte_seite` sowie Session-Cookie (`AL_SESS-S`).
* **Offene Prüfungen mit echtem Bieter-Account in Phase 2:**
  1. Verifikation des eingeloggten Session-Handlings & CSRF-Tokens auf der Produktseite.
  2. Prüfung, ob `zoll-auktion.de` nach „Bieten“ eine zweite Bestätigungsseite („Gebot prüfen → verbindlich abgeben“) ausliefert.
  3. Prüfung auf eventuelle Sicherheitsabfragen (2FA / CAPTCHA): **Falls beim Login oder Bieten ein CAPTCHA oder 2FA verlangt wird, darf der Server dies niemals umgehen, sondern bricht sauber mit Hinweis ab.**
  4. Geheimhaltung der Zugangsdaten (`ZOLL_AUTH_EMAIL`, `ZOLL_AUTH_PASSWORD` nur als Docker-Secret / `.env`, niemals im Logging oder Tool-Output).
