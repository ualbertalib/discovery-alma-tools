"""A small client for the Alma REST API, shared by every tool.

Retries network errors, rate limits (429) and server errors (5xx) with a growing
wait, and turns Alma's error responses into AlmaError with Alma's own message.
"""

import re
import time
from xml.etree import ElementTree as ET

import requests

MMS_ID_RE = re.compile(r"^\d{6,25}$")
RETRIES = 4


# The permission name in the Developer Network for each API path, for error hints.
API_AREAS = {"bibs": "Bibs", "conf": "Configuration", "electronic": "Electronic Resources",
             "acq": "Acquisitions", "items": "Bibs"}


class AlmaError(Exception):
    """Alma refused or failed a request."""

    def __init__(self, message: str, status: int | None = None, code: str = ""):
        super().__init__(message)
        self.status = status
        self.code = code


def check_mms_id(mms_id: str) -> str:
    """Return the MMS ID without spaces, or raise ValueError if it isn't one (digits only)."""
    mms_id = (mms_id or "").strip()
    if not MMS_ID_RE.match(mms_id):
        raise ValueError(f"'{mms_id}' is not an MMS ID (expected digits only, e.g. 991234567890123).")
    return mms_id


def error_from_response(resp: requests.Response) -> AlmaError:
    """Build an AlmaError from an error response (Alma sends XML or JSON)."""
    code, message = "", ""
    try:
        data = resp.json()
        err = data["errorList"]["error"][0]
        code, message = str(err.get("errorCode", "")), err.get("errorMessage", "")
    except Exception:
        try:
            root = ET.fromstring(resp.content)
            for el in root.iter():
                tag = el.tag.split("}")[-1]
                if tag == "errorCode" and not code:
                    code = (el.text or "").strip()
                elif tag == "errorMessage" and not message:
                    message = (el.text or "").strip()
        except ET.ParseError:
            message = resp.text[:300]

    if resp.status_code in (401, 403) or code == "UNAUTHORIZED":
        area = API_AREAS.get(resp.url.split("/almaws/v1/", 1)[-1].split("/", 1)[0].split("?", 1)[0], "")
        hint = (" Check that the API key is correct and has permission for this API"
                + (f" ({area} read or read/write)." if area else "."))
    elif code in ("402203", "402204", "60123") or resp.status_code == 404:
        hint = " The record may not exist in this environment."
    else:
        hint = ""
    text = f"Alma returned HTTP {resp.status_code}" + (f" ({code})" if code else "") + \
           (f": {message}" if message else "") + "." + hint
    return AlmaError(text, resp.status_code, code)


class AlmaClient:
    """Talks to one Alma environment with one API key."""

    def __init__(self, api_base: str, api_key: str, session: requests.Session | None = None,
                 timeout: float = 60, sleep=None):
        self.base = api_base.rstrip("/")
        self.timeout = timeout
        self.sleep = sleep or time.sleep
        self.session = session or requests.Session()
        self.session.headers.update({"Authorization": f"apikey {api_key}"})

    def request(self, method: str, path: str, **kwargs) -> requests.Response:
        url = f"{self.base}/{path.lstrip('/')}"
        kwargs.setdefault("timeout", self.timeout)
        for attempt in range(RETRIES):
            try:
                resp = self.session.request(method, url, **kwargs)
            except requests.RequestException as e:
                if attempt == RETRIES - 1:
                    raise AlmaError(f"Could not reach Alma: {e}") from e
                self.sleep(2 ** attempt)
                continue
            if (resp.status_code == 429 or resp.status_code >= 500) and attempt < RETRIES - 1:
                self.sleep(2 ** attempt)
                continue
            if not resp.ok:
                raise error_from_response(resp)
            return resp
        raise AssertionError("unreachable")

    def get_bib(self, mms_id: str) -> str:
        """The bib record as Alma's XML (<bib> with the MARC <record> inside)."""
        mms_id = check_mms_id(mms_id)
        resp = self.request("GET", f"bibs/{mms_id}", headers={"Accept": "application/xml"})
        return resp.content.decode("utf-8")

    def put_bib(self, mms_id: str, bib_xml: str) -> str:
        """Replace the bib record. Returns the record as Alma saved it."""
        mms_id = check_mms_id(mms_id)
        resp = self.request("PUT", f"bibs/{mms_id}", data=bib_xml.encode("utf-8"),
                            headers={"Accept": "application/xml", "Content-Type": "application/xml"})
        return resp.content.decode("utf-8")

    def find_bibs_by_other_id(self, other_system_id: str) -> list[str]:
        """The <bib> XMLs Alma finds for an "other system ID" (e.g. an NLM UI held in 035), full records."""
        resp = self.request("GET", "bibs", params={"other_system_id": other_system_id, "view": "full"},
                            headers={"Accept": "application/xml"})
        root = ET.fromstring(resp.content)
        return [ET.tostring(b, encoding="unicode") for b in root.iter("bib")]

    # ------------------------------------------------------------ sets (need "Configuration" permission)

    def get_set(self, set_id: str) -> dict:
        return self.request("GET", f"conf/sets/{set_id}", headers={"Accept": "application/json"}).json()

    def set_members(self, set_id: str, page: int = 100) -> list[str]:
        """Every member ID of a set, in order. Raises AlmaError if any page can't be read."""
        ids, offset = [], 0
        while True:
            data = self.request("GET", f"conf/sets/{set_id}/members", params={"limit": page, "offset": offset},
                                headers={"Accept": "application/json"}).json()
            members = data.get("member") or []
            ids += [str(m["id"]) for m in members if m.get("id")]
            total = int((data.get("total_record_count") or 0))
            offset += page
            if not members or offset >= total:
                return ids

    def create_itemized_set(self, name: str, description: str, content: str) -> dict:
        body = {"name": name, "description": description, "type": {"value": "ITEMIZED"},
                "content": {"value": content}, "private": {"value": "false"}}
        return self.request("POST", "conf/sets", json=body, headers={"Accept": "application/json"}).json()

    def add_set_members(self, set_id: str, ids: list[str]) -> dict:
        body = {"members": {"member": [{"id": i} for i in ids]}}
        return self.request("POST", f"conf/sets/{set_id}", params={"op": "add_members"}, json=body,
                            headers={"Accept": "application/json"}).json()

    # ------------------------------------------------------------ general XML calls (copy and create tools)

    def get_xml(self, path: str, **params) -> str:
        return self.request("GET", path, params=params or None,
                            headers={"Accept": "application/xml"}).content.decode("utf-8")

    def post_xml(self, path: str, xml: str, **params) -> str:
        return self.request("POST", path, params=params or None, data=xml.encode("utf-8"),
                            headers={"Accept": "application/xml", "Content-Type": "application/xml"}
                            ).content.decode("utf-8")

    def get_json(self, path: str, **params) -> dict:
        return self.request("GET", path, params=params or None, headers={"Accept": "application/json"}).json()

    def delete(self, path: str) -> None:
        self.request("DELETE", path, headers={"Accept": "application/xml"})

    def barcode_in_use(self, barcode: str) -> bool:
        """Whether an item in Alma already has this barcode."""
        try:
            self.request("GET", "items", params={"item_barcode": barcode}, headers={"Accept": "application/xml"},
                         allow_redirects=False)
            return True
        except AlmaError as e:
            if e.status in (400, 404):      # Alma: "No items found for barcode ..."
                return False
            raise

    def exists(self, path: str) -> bool:
        """Whether GET path finds something (False if Alma says it doesn't exist)."""
        try:
            self.request("GET", path, headers={"Accept": "application/xml"})
            return True
        except AlmaError as e:
            if e.status in (400, 404):
                return False
            raise

    def get_all(self, path: str, element: str, page: int = 100) -> list[ET.Element]:
        """Every <element> of a paged list such as bibs/{id}/portfolios (offset/limit, total_record_count)."""
        found, offset = [], 0
        while True:
            root = ET.fromstring(self.request("GET", path, params={"offset": offset, "limit": page},
                                              headers={"Accept": "application/xml"}).content)
            items = root.findall(element)
            found += items
            offset += page
            if not items or offset >= int(root.get("total_record_count", 0) or 0):
                return found
