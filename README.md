# 🔨 Zoll-Auktion MCP Server (`zoll-auktion-mcp`)

Ein nativer **Model Context Protocol (MCP) Server** für **[zoll-auktion.de](https://www.zoll-auktion.de/auktion/auktionsuebersicht.php?n0=search)** – optimiert für **Docker**, **MCPHub** (`streamable-http` auf Port `8087`) und **Hermes** zur Erkennung von Schnäppchen, Reselling-Deals und kurz vor Ende stehenden Auktionen (inkl. Galerie-Bildern für Visual Tools).

> **Hinweis zu Phase 2 (Approval-Only Bieten):** Dieser Server ist in Phase 1 bewusst **Read-Only**. Das abgestimmte Konzept für spätere Gebote mit menschlicher Freigabe ist in [ROADMAP_PHASE2_BIDDING.md](./ROADMAP_PHASE2_BIDDING.md) dokumentiert.

---

## ✨ Features

* **Schnelles HTML-Scraping ohne Browser-Overhead:** Nutzt `httpx` + `BeautifulSoup` + `lxml` mit persistenter Cookie-Session (`AL_SESS-S`), Browser-`User-Agent` (ohne `HEAD`-Requests, da die WAF diese abweist) und fairem Rate-Limiting.
* **Alle nativen Suchfilter:** 84 Kategorien (`n1[]`) inkl. Kurz-Aliasen, Preisspanne (`min_price`/`max_price`), serverseitiger PLZ-Umkreis (`20`–`500 km`), Versand/Abholung (`shipping_de`, `pickup_only`), Sortierung (`ending_soon`, `newest`, `price_asc`/`desc`) sowie KFZ-Filter (Marke, Modell, Kraftstoff, Getriebe).
* **Schnäppchen- & Snipe-Filter (`max_bids`, `max_hours_remaining`):** Findet gezielt bald auslaufende Auktionen mit wenigen Geboten.
* **Hochauflösende Galerie-Bilder (`zoll_get_images`):** Lädt bis zu `1800x1350` Galerie-JPEGs (`data-za-orgsrc`) über die geschützte Browser-Session in den lokalen Cache und liefert sie als MCP **`ImageContent`** + HTTP-Route (`/images/<auction_id>/<file>.jpg`).
* **SQLite Deal-Tracker (`zoll_check_deals`):** Verhindert Doppelmeldungen bei neuen (`new`) und bald endenden (`ending_soon`) Auktionen.
* **Optionaler PDF-Reader (`zoll_read_pdf`):** Liest gelegentlich verlinkte KFZ-/Maschinen-Gutachten via `pymupdf`.

---

## 🛠 Verfügbare MCP-Tools

| Tool | Beschreibung |
| :--- | :--- |
| `zoll_search` | Suche mit Kategorie/Alias, PLZ-Umkreis, Preisspanne, Versand, KFZ-Filtern, Sortierung, `max_bids` & `max_hours_remaining`. |
| `zoll_get_details` | Vollständige Auktionsdetails (aktuelles Gebot, Minimalgebot, Aufrufe, Restzeit, Versandkosten, Beschreibung/Mängel, Bild- & PDF-Links). |
| `zoll_get_images` | Cached Galerie-JPEGs lokal und liefert HTTP-URLs + native MCP `ImageContent`-Blöcke für Visual Tools. |
| `zoll_check_deals` | Cronjob-Monitoring (`mode='new'`, `'ending_soon'` oder `'both'`) ohne doppelte Benachrichtigungen. |
| `zoll_read_pdf` | Extrahiert Text aus verlinkten PDF-Dokumenten. |
| `zoll_list_categories` | Listet alle 84 Kategorien, Aliase, Umkreis-, Versand- und Sortieroptionen. |
| `zoll_list_vehicle_filters` | Listet alle KFZ-Filter (Marken, Karosserie, Kraftstoff, Getriebe, Euro-Norm). |
| `zoll_reset_cron_job` | Setzt den Cache einer `job_id` zurück. |

---

## 🚀 Installation & Inbetriebnahme (Docker + MCPHub)

### 1. Repository klonen

```bash
git clone https://github.com/neuleo/Zoll-Auktion-mcp.git /home/docker/zoll-auktion-mcp
cd /home/docker/zoll-auktion-mcp
```

### 2. Umgebungsvariablen (`docker-compose.yml`)

| Variable | Standard | Bedeutung |
| :--- | :--- | :--- |
| `ZOLL_CACHE_DIR` | `/data/cache` | Speicherort für `cron_cache.db`, gecachte Galerie-JPEGs und PDFs. |
| `ZOLL_PUBLIC_BASE_URL` | `http://localhost:8087` | Öffentliche/LAN-URL (z. B. `http://<host-ip>:8087` oder `http://zoll-auktion-mcp:8087`), unter der Hermes' Visual Tool `/images/...` lädt. |
| `ZOLL_ALLOWED_HOSTS` | *(leer = deaktiviert)* | Optional erlaubte `Host`-Header für DNS-Rebinding-Schutz. |

### 3. Container starten & testen

```bash
cd /home/docker/zoll-auktion-mcp
docker compose up -d --build
```

Rauchtest auf Port `8087`:
```bash
curl -sS -i -X POST http://localhost:8087/mcp \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"healthcheck","version":"1.0"}}}'
```

### 4. In MCPHub einhängen

* **Transport:** `streamable-http`
* **URL:** `http://<host-ip>:8087/mcp` (oder `http://zoll-auktion-mcp:8087/mcp` im selben Docker-Netzwerk)

```json
{
  "mcpServers": {
    "zoll-auktion-mcp": {
      "type": "streamable-http",
      "url": "http://<host-ip>:8087/mcp"
    }
  }
}
```

### 5. Lokal mit `uv` (ohne Docker)

```bash
cd /home/docker/zoll-auktion-mcp
uv sync
uv run python3 -m src.server --transport streamable-http --host 0.0.0.0 --port 8087
```

---

## 🧪 Tests

```bash
cd /home/docker/zoll-auktion-mcp
uv sync --extra dev
uv run pytest -v
```
