from __future__ import annotations

MODULE_VERSION = "5.5"

import json
import os
from typing import Iterable, Sequence

SCOPES = ['https://www.googleapis.com/auth/spreadsheets']


def _toml_secrets() -> dict:
    """GitHub Actions only: STREAMLIT_SECRETS_TOML = the text copied from Streamlit Cloud -> Settings -> Secrets."""
    raw = os.getenv('STREAMLIT_SECRETS_TOML', '').strip()
    if not raw:
        return {}
    try:
        import tomllib
        return tomllib.loads(raw)
    except Exception:
        return {}


def _credentials():
    """Load service-account credentials from Streamlit Secrets or environment variables."""
    from google.oauth2.service_account import Credentials
    try:
        import streamlit as st
        secret_info = st.secrets.get('gcp_service_account')
        if secret_info:
            return Credentials.from_service_account_info(dict(secret_info), scopes=SCOPES)
    except Exception:
        pass
    raw = os.getenv('GOOGLE_SERVICE_ACCOUNT_JSON', '').strip()
    if raw:
        return Credentials.from_service_account_info(json.loads(raw), scopes=SCOPES)
    toml = _toml_secrets()
    info = toml.get('gcp_service_account') or (toml if 'client_email' in toml else None)
    if info:
        return Credentials.from_service_account_info(dict(info), scopes=SCOPES)
    raise RuntimeError('Google credentials are not configured: set STREAMLIT_SECRETS_TOML (the text of your Streamlit Secrets) '
                       'or GOOGLE_SERVICE_ACCOUNT_JSON')


def _build_service():
    from googleapiclient.discovery import build
    return build('sheets', 'v4', credentials=_credentials(), cache_discovery=False)


try:
    import streamlit as _st

    @_st.cache_resource(show_spinner=False)
    def _service():
        # V5: the Google client is built ONCE per server process (it used to be rebuilt on every API call).
        return _build_service()
except Exception:  # outside Streamlit (build_snapshot.py, tests)
    _svc = None

    def _service():
        global _svc
        if _svc is None:
            _svc = _build_service()
        return _svc


def _execute(request, retries: int = 5):
    """Run one Sheets API request with exponential backoff on 429 (quota) and transient 5xx errors.
    Without this, a single busy minute (e.g. an import running at the same time someone opens Admin)
    surfaces as a raw crash instead of the request just waiting a moment and succeeding."""
    import time
    try:
        from googleapiclient.errors import HttpError
    except Exception:
        return request.execute()
    last_exc = None
    for attempt in range(retries + 1):
        try:
            return request.execute()
        except HttpError as exc:
            status = getattr(getattr(exc, 'resp', None), 'status', None)
            last_exc = exc
            if status not in (429, 500, 502, 503) or attempt == retries:
                raise
            time.sleep(min(2 ** attempt, 20))
    raise last_exc


def spreadsheet_id() -> str:
    value = os.getenv('TRIPTREND_SPREADSHEET_ID', '').strip()
    if not value:
        try:
            import streamlit as st
            value = str(st.secrets.get('TRIPTREND_SPREADSHEET_ID', '')).strip()
        except Exception:
            value = ''
    if not value:
        value = str(_toml_secrets().get('TRIPTREND_SPREADSHEET_ID', '')).strip()
    if not value:
        raise RuntimeError('TRIPTREND_SPREADSHEET_ID is not configured')
    return value


def get_metadata():
    return _execute(_service().spreadsheets().get(
        spreadsheetId=spreadsheet_id(), includeGridData=False
    ))


def list_tabs() -> list[str]:
    try:
        import streamlit as st
        @st.cache_data(ttl=120, show_spinner=False)
        def _cached():
            return get_metadata()
        metadata = _cached()
    except Exception:
        metadata = get_metadata()
    return [s['properties']['title'] for s in metadata.get('sheets', [])]


def read_tab(tab_name: str, range_end: str = 'ZZ') -> list[list]:
    try:
        import streamlit as st
        @st.cache_data(ttl=90, show_spinner=False)
        def _cached(tab, end):
            result = _execute(_service().spreadsheets().values().get(
                spreadsheetId=spreadsheet_id(), range=f"'{tab}'!A1:{end}",
                majorDimension='ROWS', valueRenderOption='UNFORMATTED_VALUE'))
            return result.get('values', [])
        return _cached(tab_name, range_end)
    except Exception:
        result = _execute(_service().spreadsheets().values().get(
            spreadsheetId=spreadsheet_id(), range=f"'{tab_name}'!A1:{range_end}",
            majorDimension='ROWS', valueRenderOption='UNFORMATTED_VALUE'))
        return result.get('values', [])


def read_range(tab_name: str, a1_range: str) -> list[list]:
    """Read only an explicit A1 range and cache it briefly.

    This is used for lightweight indexes such as the City column instead of
    downloading the complete Price_History tab just to build city cards.
    """
    try:
        import streamlit as st
        @st.cache_data(ttl=120, show_spinner=False)
        def _cached(tab, cell_range):
            return _execute(_service().spreadsheets().values().get(
                spreadsheetId=spreadsheet_id(), range=f"'{tab}'!{cell_range}",
                majorDimension='ROWS', valueRenderOption='UNFORMATTED_VALUE')).get('values', [])
        return _cached(tab_name, a1_range)
    except Exception:
        return _execute(_service().spreadsheets().values().get(
            spreadsheetId=spreadsheet_id(), range=f"'{tab_name}'!{a1_range}",
            majorDimension='ROWS', valueRenderOption='UNFORMATTED_VALUE')).get('values', [])


_ENSURED: set = set()


def ensure_tab(tab_name: str, headers: Sequence | None = None):
    """Create a missing sheet tab and optionally write its header row (verified once per process,
    it used to cost 2 extra API calls on EVERY append)."""
    marker = (tab_name, tuple(headers) if headers else ())
    if marker in _ENSURED:
        return
    _ensure_tab_uncached(tab_name, headers)
    _ENSURED.add(marker)


def _ensure_tab_uncached(tab_name: str, headers: Sequence | None = None):
    metadata = get_metadata()
    titles = {s.get('properties', {}).get('title') for s in metadata.get('sheets', [])}
    if tab_name not in titles:
        _execute(_service().spreadsheets().batchUpdate(
            spreadsheetId=spreadsheet_id(),
            body={'requests': [{'addSheet': {'properties': {'title': tab_name}}}]},
        ))
    if headers:
        # Avoid the cached reader here: a missing tab used to raise an HTTP
        # error and stop the whole Admin Panel before the tab could be created.
        current = []
        try:
            current = _execute(_service().spreadsheets().values().get(
                spreadsheetId=spreadsheet_id(), range=f"'{tab_name}'!A1:Z1",
                majorDimension='ROWS', valueRenderOption='UNFORMATTED_VALUE'
            )).get('values', [])
        except Exception:
            current = []
        if not current or len(current[0]) < len(headers):
            _execute(_service().spreadsheets().values().update(
                spreadsheetId=spreadsheet_id(),
                range=f"'{tab_name}'!A1",
                valueInputOption='RAW',
                body={'values': [list(headers)]},
            ))


def append_rows(tab_name: str, rows: Iterable[Sequence], headers: Sequence | None = None, invalidate: bool = True):
    if headers:
        ensure_tab(tab_name, headers)
    values = [list(row) for row in rows]
    if not values:
        return None
    result = _execute(_service().spreadsheets().values().append(
        spreadsheetId=spreadsheet_id(),
        range=f"'{tab_name}'!A1",
        valueInputOption='USER_ENTERED',
        insertDataOption='INSERT_ROWS',
        body={'values': values},
    ))
    if invalidate:
        # Content writes (forms, admin edits) refresh the caches; analytics use invalidate=False.
        try:
            import streamlit as st
            st.cache_data.clear()
        except Exception:
            pass
    return result


def replace_tab(tab_name: str, rows: Iterable[Sequence]):
    values = [list(row) for row in rows]
    result = _execute(_service().spreadsheets().values().update(
        spreadsheetId=spreadsheet_id(),
        range=f"'{tab_name}'!A1",
        valueInputOption='USER_ENTERED',
        body={'values': values},
    ))
    try:                      # without this, the next admin action re-read the OLD cached rows and overwrote the last edit
        import streamlit as st
        st.cache_data.clear()
    except Exception:
        pass
    return result


def append_records(tab_name: str, records: Iterable[dict], default_headers: Sequence | None = None, invalidate: bool = True):
    """Append dict records using the HEADER ROW THAT IS ACTUALLY IN THE SHEET.

    Plain append_rows() writes values by position, so when the sheet has extra/reordered columns the data lands
    under the wrong header (this happened with Campaign_Requests: 24 values written into a 35-column sheet).
    Here every value is placed under its own column name; unknown columns stay empty."""
    records = [dict(r) for r in records]
    if not records:
        return None
    head = []
    try:
        head = _execute(_service().spreadsheets().values().get(
            spreadsheetId=spreadsheet_id(), range=f"'{tab_name}'!A1:ZZ1",
            majorDimension='ROWS', valueRenderOption='UNFORMATTED_VALUE')).get('values', [])
    except Exception:
        head = []
    headers = [str(h).strip() for h in head[0]] if head and head[0] else []
    if not headers:
        if not default_headers:
            raise RuntimeError(f"{tab_name} has no header row")
        ensure_tab(tab_name, default_headers)
        headers = list(default_headers)
    rows = [[rec.get(h, '') for h in headers] for rec in records]
    return append_rows(tab_name, rows, invalidate=invalidate)
