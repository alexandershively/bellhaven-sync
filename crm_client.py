import time
import requests
from config import API_BASE_URL, API_TOKEN

class CRMClient:
    def __init__(self, base_url: str = API_BASE_URL, token: str = API_TOKEN):
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            }
        )

    def _request(self, method: str, path: str, **kwargs):
        url = f"{self.base_url}{path}"
        for attempt in range(3):
            resp = self.session.request(method, url, timeout=20, **kwargs)
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(1.5 * (attempt + 1))
                continue
            resp.raise_for_status()
            return resp.json() if resp.text else {}

    def list_accounts(self, **params) -> list[dict]:
        all_items: list[dict] = []
        page = 1
        while True:
            query = {**params, "page": page, "page_size": 100}
            data = self._request("GET", "/accounts", params=query)

            if isinstance(data, list):
                items = data
            elif isinstance(data, dict):
                items = next((v for v in data.values() if isinstance(v, list)), [])
            else:
                items = []

            if not items:
                break
            all_items.extend(items)
            if isinstance(data, dict) and len(all_items) >= data.get("total", len(all_items)):
                break
            if len(items) < 100:
                break
            page += 1
        return all_items

    def get_all_relevant_accounts(self, parent_id: str) -> list[dict]:
        return self.list_accounts()

    def create_account(self, payload: dict) -> dict:
        return self._request("POST", "/accounts", json=payload)

    def update_account(self, account_id: str, payload: dict) -> dict:
        return self._request("PATCH", f"/accounts/{account_id}", json=payload)
