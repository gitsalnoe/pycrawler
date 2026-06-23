import re
import time
import threading
from pathlib import Path
from urllib.parse import urljoin
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
from bs4 import BeautifulSoup

BASE        = "https://www.agenziaentrate.gov.it"
START_URL   = f"{BASE}/portale/normativa-e-prassi/risposte-agli-interpelli/interpelli/archivio-interpelli"
OUTPUT_FILE = Path(r"C:\Users\salno\Desktop\crawler\pdf_links.txt")  # Pfad zur Index-Datei
DOWNLOAD_DIR = Path(r"C:\Users\salno\OneDrive\test")          # lokaler Ordner für heruntergeladene PDFs
MAX_WORKERS = 8

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "it-IT,it;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

SESSION = requests.Session()
SESSION.headers.update(HEADERS)

write_lock = threading.Lock()


# ── helpers ───────────────────────────────────────────────────────────────────

def get(url: str, retries: int = 3) -> requests.Response | None:
    for attempt in range(retries):
        try:
            r = SESSION.get(url, timeout=20)
            if r.status_code == 200:
                return r
        except Exception:
            pass
        time.sleep(1.5 * (attempt + 1))
    return None


def links_from(url: str, pattern: re.Pattern) -> list[str]:
    r = get(url)
    if not r:
        return []
    soup = BeautifulSoup(r.text, "html.parser")
    found = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        full = href if href.startswith("http") else urljoin(BASE, href)
        if pattern.search(full):
            found.append(full)
    return list(dict.fromkeys(found))


def pdf_links_from(url: str) -> list[str]:
    r = get(url)
    if not r:
        return []
    soup = BeautifulSoup(r.text, "html.parser")
    pdfs = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if ".pdf" in href.lower() and "/documents/" in href:
            full = href if href.startswith("http") else urljoin(BASE, href)
            pdfs.append(full)
    return list(dict.fromkeys(pdfs))


def remote_size_bytes(url: str) -> int | None:
    """Content-Length per HEAD-Request in Bytes."""
    try:
        r = SESSION.head(url, timeout=10, allow_redirects=True)
        length = r.headers.get("Content-Length")
        if length:
            return int(length)
    except Exception:
        pass
    return None


def load_existing() -> dict[str, float]:
    """
    Liest pdf_links.txt und gibt ein Dict zurück:
      { pdf_url: size_kb }
    """
    result: dict[str, float] = {}
    if not OUTPUT_FILE.exists():
        return result
    with OUTPUT_FILE.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line.startswith("http") and "|" in line:
                parts = line.split("|")
                url = parts[0].strip()
                size_str = parts[1].strip().replace(" KB", "")
                try:
                    result[url] = float(size_str)
                except ValueError:
                    result[url] = 0.0
    return result


def url_to_filename(url: str) -> str:
    from urllib.parse import unquote
    path = url.split("?")[0]
    # Suche den PDF-Dateinamen irgendwo im Pfad (endet auf .pdf)
    for part in reversed(path.split("/")):
        part = unquote(part)
        if part.lower().endswith(".pdf"):
            name = part
            break
    else:
        name = unquote(path.split("/")[-1]) + ".pdf"
    # Bereinigen: Leerzeichen und Punkte (außer vor .pdf) durch _ ersetzen
    stem = name[:-4]                          # ohne .pdf
    stem = stem.replace(" ", "_").replace(".", "_").replace("+", "_")
    stem = re.sub(r"_+", "_", stem)           # mehrfache _ zusammenfassen
    return stem + ".pdf"


def month_folder(month_url: str) -> Path:
    """
    Leitet den lokalen Unterordner aus der Monats-URL ab.
    z.B. /portale/dicembre-2025-interpelli  →  pdfs/2025/dicembre/
         /portale/interpelli-2024/gennaio   →  pdfs/2024/gennaio/
    """
    slug = month_url.rstrip("/").split("/")[-1]  # z.B. "dicembre-2025-interpelli"
    # Jahr extrahieren
    year_match = re.search(r"\b(\d{4})\b", slug)
    year = year_match.group(1) if year_match else "unbekannt"
    # Monatsname: alles vor dem Jahr oder nach dem Jahr entfernen
    month = re.sub(r"[-_]?\d{4}[-_]?", "", slug)   # Jahr entfernen
    month = re.sub(r"[-_]?interpell[io][-_]?", "", month, flags=re.IGNORECASE)  # "interpelli" entfernen
    month = month.strip("-_") or "unbekannt"
    folder = DOWNLOAD_DIR / year / month
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def download_pdf(url: str, dest: Path) -> bool:
    """Lädt PDF herunter und speichert es lokal. Gibt True bei Erfolg zurück."""
    try:
        r = SESSION.get(url, timeout=30, stream=True)
        if r.status_code != 200:
            return False
        dest.write_bytes(r.content)
        return True
    except Exception:
        return False


# ── crawl + download logic ────────────────────────────────────────────────────

YEAR_PAT  = re.compile(r"/portale/interpelli-\d{4}$")
MONTH_PAT = re.compile(r"/portale/[\w-]+-interpelli", re.IGNORECASE)


def get_year_links() -> list[str]:
    return links_from(START_URL, YEAR_PAT)


def get_month_links(year_url: str) -> list[str]:
    return links_from(year_url, MONTH_PAT)


def process_month(
    month_url: str,
    existing: dict[str, float],
) -> tuple[int, int, int]:
    """
    Crawlt eine Monats-Seite.
    Für jedes PDF:
      - Neu         → herunterladen + in .txt schreiben
      - Größe geändert → erneut herunterladen + .txt aktualisieren
      - Unverändert → überspringen

    Returns (new_count, updated_count, skipped_count)
    """
    pdfs      = pdf_links_from(month_url)
    folder    = month_folder(month_url)
    new_count     = 0
    updated_count = 0
    skipped       = 0

    for pdf_url in pdfs:
        remote_bytes = remote_size_bytes(pdf_url)
        remote_kb    = round(remote_bytes / 1024, 1) if remote_bytes else 0.0
        filename     = url_to_filename(pdf_url)
        local_path   = folder / filename

        with write_lock:
            known_kb = existing.get(pdf_url)

        # ── Entscheidung ──────────────────────────────────────────────────────
        if known_kb is not None:
            # Bereits bekannt — Größe vergleichen
            if remote_kb and abs(remote_kb - known_kb) < 0.5:
                skipped += 1
                continue
            # Größe hat sich geändert → neu herunterladen
            action = "update"
        else:
            action = "new"

        # ── Herunterladen ─────────────────────────────────────────────────────
        success = download_pdf(pdf_url, local_path)
        if not success:
            continue

        actual_kb = round(local_path.stat().st_size / 1024, 1)
        size_str  = f"{actual_kb} KB"

        with write_lock:
            existing[pdf_url] = actual_kb

            if action == "new":
                new_count += 1
                with OUTPUT_FILE.open("a", encoding="utf-8") as f:
                    f.write(f"{pdf_url} | {size_str}\n")
            else:
                updated_count += 1
                # Zeile in .txt aktualisieren
                lines = OUTPUT_FILE.read_text(encoding="utf-8").splitlines()
                new_lines = []
                for line in lines:
                    if line.startswith(pdf_url):
                        new_lines.append(f"{pdf_url} | {size_str}")
                    else:
                        new_lines.append(line)
                OUTPUT_FILE.write_text("\n".join(new_lines) + "\n", encoding="utf-8")

    return new_count, updated_count, skipped


# ── main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    DOWNLOAD_DIR.mkdir(exist_ok=True)

    existing      = load_existing()
    already_known = len(existing)
    print(f"Bereits bekannte PDFs : {already_known}")
    print(f"Download-Ordner       : {DOWNLOAD_DIR.resolve()}")
    print("Sammle Jahr- und Monats-Links ...\n")

    year_links = get_year_links()
    if not year_links:
        print("FEHLER: Keine Jahr-Links gefunden.")
        return
    print(f"Jahre gefunden: {len(year_links)}  →  {[l.split('/')[-1] for l in year_links]}")

    month_links: list[str] = []
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        futures = {ex.submit(get_month_links, y): y for y in year_links}
        for f in as_completed(futures):
            month_links.extend(f.result())
    month_links = list(dict.fromkeys(month_links))
    print(f"Monats-Seiten gefunden: {len(month_links)}\n")
    print("Crawle und lade PDFs herunter ...\n")

    total_new     = 0
    total_updated = 0
    total_skipped = 0
    done          = 0

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        futures = {ex.submit(process_month, m, existing): m for m in month_links}
        for f in as_completed(futures):
            new, updated, skipped = f.result()
            total_new     += new
            total_updated += updated
            total_skipped += skipped
            done          += 1
            if new or updated:
                label = futures[f].split("/")[-1]
                print(f"  [{done}/{len(month_links)}] {label:40s}  +{new} neu  ~{updated} aktualisiert")

    # ── Gesamtgröße aller lokalen PDFs ───────────────────────────────────────
    total_kb = sum(p.stat().st_size for p in DOWNLOAD_DIR.rglob("*.pdf")) / 1024

    print()
    print("=" * 55)
    print(f"  Neue PDFs heruntergeladen   : {total_new}")
    print(f"  Aktualisierte PDFs          : {total_updated}")
    print(f"  Bereits vorhanden (gleich)  : {already_known}")
    print(f"  Gesamtgröße aller PDFs      : {round(total_kb/1024, 2)} MB")
    print("=" * 55)
    print(f"PDFs gespeichert in : {DOWNLOAD_DIR.resolve()}")
    print(f"Index gespeichert in: {OUTPUT_FILE.resolve()}")


if __name__ == "__main__":
    main()
