import requests
from bs4 import BeautifulSoup

START_URL = (
    "https://www.agenziaentrate.gov.it/portale/normativa-e-prassi/"
    "risposte-agli-interpelli/interpelli/archivio-interpelli"
)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "it-IT,it;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

s = requests.Session()
s.headers.update(HEADERS)


def fetch(url):
    r = s.get(url, timeout=20)
    print(f"\nStatus: {r.status_code}  URL: {r.url}")
    return r


def show_pdf_structure(soup, label):
    pdfs = [a for a in soup.find_all("a", href=True) if ".pdf" in a["href"].lower()]
    print(f"\n{'='*60}")
    print(f"{label} — PDF links found: {len(pdfs)}")
    for a in pdfs[:3]:
        print(f"\n  href: {a['href']}")
        print(f"  text: {a.get_text(strip=True)[:60]}")
        parents = []
        el = a.parent
        for _ in range(6):
            if el is None or el.name == "[document]":
                break
            if el.name in ("div", "ul", "li", "section", "article"):
                parents.append(f"<{el.name} class='{' '.join(el.get('class', []))}'> ")
            el = el.parent
        print(f"  parents: {parents}")


# Step 1: main archive page
r = fetch(START_URL)
soup = BeautifulSoup(r.text, "html.parser")
show_pdf_structure(soup, "MAIN PAGE")

# Collect all internal links
print("\n=== Internal links on main page ===")
links = []
for a in soup.find_all("a", href=True):
    href = a["href"]
    if "agenziaentrate" in href or href.startswith("/portale"):
        text = a.get_text(strip=True)
        print(f"  {text[:50]:50s} -> {href[:80]}")
        links.append(href if href.startswith("http") else "https://www.agenziaentrate.gov.it" + href)

# Step 2: follow first year link and first month link to find PDFs
year_links = [l for l in links if "interpell" in l.lower() and ("2025" in l or "2024" in l)]
if year_links:
    r2 = fetch(year_links[0])
    soup2 = BeautifulSoup(r2.text, "html.parser")
    show_pdf_structure(soup2, f"YEAR PAGE: {year_links[0]}")

    month_links = []
    for a in soup2.find_all("a", href=True):
        href = a["href"]
        full = href if href.startswith("http") else "https://www.agenziaentrate.gov.it" + href
        if "interpell" in full.lower():
            month_links.append(full)
    print(f"\n  Sub-links found: {len(month_links)}")
    for l in month_links[:5]:
        print(f"    {l}")

    if month_links:
        r3 = fetch(month_links[0])
        soup3 = BeautifulSoup(r3.text, "html.parser")
        show_pdf_structure(soup3, f"MONTH/LIST PAGE: {month_links[0]}")

        # Print raw HTML snippet of first PDF link
        pdfs3 = [a for a in soup3.find_all("a", href=True) if ".pdf" in a["href"].lower()]
        if pdfs3:
            print("\n=== RAW HTML around first PDF ===")
            el = pdfs3[0]
            for _ in range(4):
                if el.parent:
                    el = el.parent
            print(str(el)[:2000])
