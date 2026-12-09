"""
Client for the eHospital database API (the course's shared MySQL database,
schema DEV01). See ../../database/README.md for the tables this project uses.

Copied from cdss-scheduling/backend/ehospital.py: keep the two in step.

The API has no authentication and no transactions: every call is a single
read (SQL SELECT) or a single-row write. Datetimes are stored as UTC.
"""
import os
from datetime import datetime, timezone

import httpx
from dotenv import load_dotenv

load_dotenv()

# Kept out of the repository on purpose: the API has no authentication, so
# anyone with the address could change the shared course database. Set it in
# .env (the course provides it).
API_URL = (os.getenv("EHOSPITAL_API_URL") or "").rstrip("/")
_client = httpx.Client(base_url=API_URL or "http://ehospital-api-url-not-set.invalid", timeout=20)


class EHospitalError(Exception):
    """The API refused a request or failed. `detail` is its error text."""

    def __init__(self, status: int, detail: str):
        super().__init__(f"eHospital API {status}: {detail}")
        self.status = status
        self.detail = detail


def _send(method: str, path: str, **kwargs) -> httpx.Response:
    # Network failures (timeouts, refused connections) become EHospitalError
    # too. They used to escape as raw httpx errors: the apps answered with a
    # 500, and the care agent dropped an urgent case it had already marked as
    # handled instead of retrying it.
    if not API_URL:
        raise EHospitalError(503, "EHOSPITAL_API_URL is not set in .env (ask the course for the eHospital API address)")
    try:
        return _client.request(method, path, **kwargs)
    except httpx.TransportError as e:
        raise EHospitalError(503, f"eHospital API unreachable ({type(e).__name__})")


def _check(resp: httpx.Response) -> dict:
    if resp.status_code >= 400:
        try:
            detail = str(resp.json().get("error") or resp.text)
        except ValueError:
            detail = resp.text
        raise EHospitalError(resp.status_code, detail[:300])
    return resp.json()


def select(sql: str, **params) -> list[dict]:
    """A read-only SELECT. Values go in params (`:name` in the SQL), never into the SQL text."""
    return _check(_send("POST", "/sql/select", json={"sql": sql, "replacements": params}))["data"]


def get_row(table: str, row_id: int) -> dict | None:
    resp = _send("GET", f"/table/{table}/{int(row_id)}")
    return None if resp.status_code == 404 else _check(resp)


def create(table: str, data: dict) -> dict:
    """Insert one row; returns it with its new id."""
    return _check(_send("POST", f"/table/{table}", json=data))["data"]


def update(table: str, row_id: int, data: dict) -> dict:
    return _check(_send("PUT", f"/table/{table}/{int(row_id)}", json=data))["data"]


def delete(table: str, row_id: int) -> None:
    _check(_send("DELETE", f"/table/{table}/{int(row_id)}"))


def to_db(dt: datetime) -> str:
    """A datetime as the API stores it: UTC, ISO 8601."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def now_db() -> str:
    return to_db(datetime.now(timezone.utc))
