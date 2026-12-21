"""SAP B1 Service Layer client: the only way this app writes to SAP.

Documents that must post together (e.g. a Goods Issue and its Goods Receipt) go in ONE
OData $batch changeset, so SAP posts all of them or none.
"""
from __future__ import annotations

import json
import re
import threading
import uuid

import httpx


class SapError(Exception):
    def __init__(self, message, detail=None, uncertain=False):
        super().__init__(message)
        self.detail = detail
        # uncertain=True: we don't know whether SAP posted (timeout / connection drop).
        self.uncertain = uncertain


ENTITY_PATHS = {
    "gi": "InventoryGenExits",
    "gr": "InventoryGenEntries",
    "wtr": "StockTransfers",
    "wtq": "InventoryTransferRequests",
}


def build_batch_body(ops, base_path):
    """ops: list of (entity_key, payload). Returns (content_type, body)."""
    b, c = f"batch_{uuid.uuid4().hex}", f"changeset_{uuid.uuid4().hex}"
    parts = [f"--{b}", f"Content-Type: multipart/mixed;boundary={c}", ""]
    for i, (key, payload) in enumerate(ops, start=1):
        parts += [f"--{c}", "Content-Type: application/http", "Content-Transfer-Encoding: binary",
                  f"Content-ID: {i}", "",
                  f"POST {base_path}/{ENTITY_PATHS[key]}", "Content-Type: application/json", "",
                  json.dumps(payload), ""]
    parts += [f"--{c}--", f"--{b}--", ""]
    return f"multipart/mixed;boundary={b}", "\r\n".join(parts)


_STATUS = re.compile(r"HTTP/1\.1\s+(\d{3})")


def parse_batch_response(text):
    """Return a list of (status_code, json_body_or_None) in order of appearance."""
    out = []
    pieces = _STATUS.split(text)
    # pieces = [prefix, code1, rest1, code2, rest2, ...]
    for i in range(1, len(pieces), 2):
        code, rest = int(pieces[i]), pieces[i + 1]
        body = None
        start = rest.find("{")
        if start >= 0:
            depth, end = 0, None
            in_str, esc = False, False
            for j, ch in enumerate(rest[start:], start=start):
                if in_str:
                    if esc:
                        esc = False
                    elif ch == "\\":
                        esc = True
                    elif ch == '"':
                        in_str = False
                    continue
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        end = j + 1
                        break
            if end:
                try:
                    body = json.loads(rest[start:end])
                except ValueError:
                    body = None
        out.append((code, body))
    return out


def _err_text(body):
    try:
        return body["error"]["message"]["value"]
    except Exception:
        return json.dumps(body)[:500] if body else "Unknown SAP error"


class ServiceLayer:
    def __init__(self, s):
        self.s = s
        self._cookies = None
        self._lock = threading.Lock()
        m = re.match(r"https?://[^/]+(/.*)$", s.sl_url)
        self.base_path = m.group(1) if m else "/b1s/v1"

    def _client(self):
        return httpx.Client(base_url=self.s.sl_url, verify=self.s.sl_verify_ssl, timeout=120)

    def login(self):
        with self._client() as c:
            r = c.post("/Login", json={"CompanyDB": self.s.sl_company_db, "UserName": self.s.sl_user,
                                       "Password": self.s.sl_password})
            if r.status_code != 200:
                raise SapError(f"Service Layer login failed: {_err_text(r.json() if r.content else None)}")
            self._cookies = dict(r.cookies)

    def _request(self, method, path, retry_login=True, **kw):
        with self._lock:
            if not self._cookies:
                self.login()
            cookies = dict(self._cookies)
        try:
            with self._client() as c:
                r = c.request(method, path, cookies=cookies, **kw)
        except (httpx.TimeoutException, httpx.NetworkError) as e:
            raise SapError(f"No reply from SAP Service Layer ({type(e).__name__})", uncertain=True)
        if r.status_code == 401 and retry_login:
            with self._lock:
                self._cookies = None
            return self._request(method, path, retry_login=False, **kw)
        return r

    def ping(self):
        r = self._request("GET", "/Warehouses", params={"$top": 1, "$select": "WarehouseCode"})
        if r.status_code >= 400:
            raise SapError(f"Service Layer answered HTTP {r.status_code}")
        return True

    def post_changeset(self, ops):
        """Post several documents atomically. Returns [{'entry':..,'num':..}] in op order."""
        if len(ops) == 1:
            key, payload = ops[0]
            r = self._request("POST", f"/{ENTITY_PATHS[key]}", json=payload)
            body = r.json() if r.content else None
            if r.status_code not in (200, 201):
                raise SapError(_err_text(body), detail=body)
            return [{"entry": body["DocEntry"], "num": body["DocNum"]}]
        ctype, data = build_batch_body(ops, self.base_path)
        r = self._request("POST", "/$batch", content=data.encode("utf-8"),
                          headers={"Content-Type": ctype})
        if r.status_code >= 400:
            raise SapError(f"SAP rejected the batch call (HTTP {r.status_code})", detail=r.text[:2000])
        results = parse_batch_response(r.text)
        failed = [b for code, b in results if code >= 400]
        if failed:
            raise SapError(_err_text(failed[0]), detail=failed[0])
        created = [b for code, b in results if code in (200, 201) and b and "DocEntry" in b]
        if len(created) != len(ops):
            raise SapError("SAP reply did not confirm every document; check the posting log",
                           detail=r.text[:2000], uncertain=True)
        return [{"entry": b["DocEntry"], "num": b["DocNum"]} for b in created]

    def set_batch_fields(self, item_code, batch, fields):
        """Write the coil/size/TC fields onto a batch after SAP has created it."""
        if not fields:
            return
        flt = f"ItemCode eq '{item_code.replace(chr(39), chr(39)*2)}' and Batch eq '{batch.replace(chr(39), chr(39)*2)}'"
        r = self._request("GET", "/BatchNumberDetails", params={"$filter": flt, "$select": "DocEntry"})
        vals = (r.json() or {}).get("value", []) if r.status_code == 200 else []
        if not vals:
            raise SapError(f"Batch {batch} not found to update its fields")
        entry = vals[0]["DocEntry"]
        r = self._request("PATCH", f"/BatchNumberDetails({entry})", json=fields)
        if r.status_code not in (200, 204):
            raise SapError(f"Could not update batch {batch}: {_err_text(r.json() if r.content else None)}")
