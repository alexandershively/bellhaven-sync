import re
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup
from config import WEB_BASE_URL

def parse_address_block(dd_tag) -> tuple[str, str, str, str]:
    raw_lines = [line.strip() for line in dd_tag.stripped_strings if line.strip()]
    street = raw_lines[0] if len(raw_lines) >= 1 else ""
    city_state_zip = raw_lines[1] if len(raw_lines) >= 2 else ""
    m = re.match(r"^([^,]+),\s*([A-Z]{2})\s+(\d{5}(?:-\d{4})?)$", city_state_zip)
    if m:
        return street, m.group(1).strip(), m.group(2).strip(), m.group(3).strip()
    return street, city_state_zip, "", ""

def scrape_communities() -> list[dict]:
    session = requests.Session()
    detail_urls: list[str] = []
    next_url: str | None = f"{WEB_BASE_URL}/communities"

    while next_url:
        resp = session.get(next_url, timeout=20)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")

        for a in soup.select(".card h3 a[href]"):
            full_url = urljoin(WEB_BASE_URL, a["href"])
            if full_url not in detail_urls:
                detail_urls.append(full_url)

        next_link = next((a for a in soup.select(".pager a[href]") if "Next" in a.get_text()), None)
        next_url = urljoin(WEB_BASE_URL, next_link["href"]) if next_link else None

    locations: list[dict] = []
    for url in detail_urls:
        resp = session.get(url, timeout=20)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")

        name_tag = soup.select_one("h1")
        name = name_tag.get_text(strip=True) if name_tag else ""

        dt_map: dict[str, any] = {}
        for dt in soup.select("dl.detail dt"):
            dd = dt.find_next_sibling("dd")
            if dd:
                dt_map[dt.get_text(strip=True).lower()] = dd

        street, city, state, postal_code = ("", "", "", "")
        if "address" in dt_map:
            street, city, state, postal_code = parse_address_block(dt_map["address"])

        care_offerings = []
        if "care offerings" in dt_map:
            care_offerings = [b.get_text(strip=True) for b in dt_map["care offerings"].select(".badge")]
            if not care_offerings:
                care_offerings = [dt_map["care offerings"].get_text(strip=True)]

        administrator = dt_map["administrator"].get_text(strip=True) if "administrator" in dt_map else ""
        phone = dt_map["phone"].get_text(strip=True) if "phone" in dt_map else ""

        locations.append(
            {
                "slug": url.rstrip("/").split("/")[-1],
                "source_url": url,
                "name": name,
                "street": street,
                "city": city,
                "state": state,
                "zip": postal_code,
                "care_offerings": care_offerings,
                "administrator": administrator,
                "phone": phone,
            }
        )

    return locations
