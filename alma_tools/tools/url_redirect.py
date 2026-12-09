"""URL Redirect: convert video URLs to "watch=" form and record where each one redirects.

Rewrite of "Alma Automation/URL Redirect/url_redirect_github.py". Differences:
  - Redirects are followed one hop at a time, and every hop must be a public http(s)
    address. The server runs this for anyone who uploads a spreadsheet, so it must
    not be usable to reach machines on the library's internal network. The connection
    goes to the exact address that was checked, so a host can't pass the check and
    then answer with an internal address when the connection is made (DNS rebinding).
  - Only the response headers are read (stream=True), not whole videos or pages.
  - The Alma API key is only added to https:// URLs on Ex Libris's own API hosts (the
    original added it to http:// URLs too, sending it unencrypted), and is removed again
    before a URL is written to the spreadsheet; the original could write the key into
    the output.
  - A failed lookup is written as "no redirect (error: ...)" instead of a bare
    "no redirect", so it can be told apart from a URL that really doesn't redirect.
"""

import ipaddress
import re
import socket
import time
from contextlib import contextmanager
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

import openpyxl
import requests
import urllib3.util.connection
from openpyxl.cell.cell import MergedCell

from ..registry import Context, Field, Result, Tool, ToolError

MANUAL = "manual cleanup"
NO_REDIRECT = "no redirect"
MAX_HOPS = 10
MAX_ROWS = 10000
TIMEOUT = 15
OUTPUT_NAME = "url_redirect_results.xlsx"


def convert_url_value(raw) -> str:
    """The "watch=" form of a URL, or "manual cleanup" if it can't be converted."""
    if raw is None or str(raw).strip() == "":
        return MANUAL
    url = str(raw).strip()
    if "watch=" in url:
        return url
    if "launch.asp?" in url:
        return url.replace("launch.asp?", "watch=")
    return MANUAL


ALMA_API_DOMAIN = "hosted.exlibrisgroup.com"


def is_alma_api_url(url: str) -> bool:
    """An https:// Alma API address on Ex Libris's own hosts: the only URLs that get the API key."""
    p = urlparse(url)
    host = (p.hostname or "").lower()
    return (p.scheme == "https" and (host == ALMA_API_DOMAIN or host.endswith("." + ALMA_API_DOMAIN))
            and "/almaws/" in p.path)


def _set_query(url: str, key: str, value: str | None) -> str:
    p = urlparse(url)
    items = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if k != key]
    if value is not None:
        items.append((key, value))
    return urlunparse(p._replace(query=urlencode(items)))


def with_alma_api_key(url: str, api_key: str | None) -> str:
    return _set_query(url, "apikey", api_key) if api_key and is_alma_api_url(url) else url


def without_api_key(url: str) -> str:
    return _set_query(url, "apikey", None) if "apikey=" in url else url


def resolve(host: str) -> list[str]:
    return [info[4][0] for info in socket.getaddrinfo(host, None)]


def check_public(url: str, resolver=None) -> list[str]:
    """The host's addresses, or ValueError unless url is http(s) to a host whose every address is public."""
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ValueError("not an http(s) URL")
    try:
        addresses = (resolver or resolve)(p.hostname)
    except (socket.gaierror, UnicodeError):
        raise ValueError("host not found") from None
    for a in addresses:
        if not ipaddress.ip_address(a.split("%")[0]).is_global:
            raise ValueError("points to a private or local address")
    if not addresses:
        raise ValueError("host not found")
    return addresses


# Host -> the addresses check_public approved. While following redirects, connections to
# that host go only to those addresses (the certificate is still checked against the name).
_PINNED: dict[str, list[str]] = {}
_create_connection = urllib3.util.connection.create_connection


def _pinned_create_connection(address, *args, **kwargs):
    host, port = address
    addresses = _PINNED.get(host)
    if addresses is None:
        return _create_connection(address, *args, **kwargs)
    error = None
    for a in addresses:
        try:
            return _create_connection((a, port), *args, **kwargs)
        except OSError as e:
            error = e
    raise error


@contextmanager
def _pinning():
    urllib3.util.connection.create_connection = _pinned_create_connection
    try:
        yield
    finally:
        urllib3.util.connection.create_connection = _create_connection
        _PINNED.clear()


def follow_redirects(url: str, session: requests.Session, api_key: str | None = None,
                     timeout: float = TIMEOUT, resolver=None) -> str:
    """Where url finally leads, "no redirect" if it doesn't redirect, or "no redirect (error: ...)"."""
    with _pinning():
        return _follow(url, session, api_key, timeout, resolver)


def _follow(url, session, api_key, timeout, resolver) -> str:
    current = url
    try:
        for _ in range(MAX_HOPS + 1):
            _PINNED[urlparse(current).hostname] = check_public(current, resolver)
            resp = session.get(with_alma_api_key(current, api_key), timeout=timeout,
                               allow_redirects=False, stream=True)
            resp.close()
            location = resp.headers.get("Location")
            if resp.status_code in (301, 302, 303, 307, 308) and location:
                current = urljoin(current, location)
                continue
            break
        else:
            return f"{NO_REDIRECT} (error: more than {MAX_HOPS} redirects)"
    except ValueError as e:
        return f"{NO_REDIRECT} (error: {e})"
    except requests.Timeout:
        return f"{NO_REDIRECT} (error: timed out)"
    except requests.RequestException as e:
        return f"{NO_REDIRECT} (error: {type(e).__name__})"
    final = without_api_key(current)
    return final if final != url else NO_REDIRECT


def _set(sheet, row, col, value):
    cell = sheet.cell(row=row, column=col)
    if not isinstance(cell, MergedCell):
        cell.value = value


class UrlRedirect(Tool):
    slug = "url_redirect"
    name = "URL Redirect"
    category = "Automation"
    summary = "Convert video URLs to “watch=” form and record where each one redirects."
    description = ("Upload a spreadsheet with a column of URLs. Each URL is converted to its “watch=” form "
                   "(“launch.asp?” becomes “watch=”), then followed to its final address. Two columns are added "
                   "and you download the result. Cells can hold several URLs separated by commas. "
                   "Nothing in Alma is changed; the environment's API key is only used for Alma API URLs.")
    fields = (
        Field("spreadsheet", "Spreadsheet", "file", accept="xlsx",
              help=f"The first sheet is used, with headings in row 1. Up to {MAX_ROWS:,} rows."),
        Field("source_column", "URL column heading", default="Uniform Resource Identifier", required=False),
        Field("converted_column", "Heading for converted URLs", default="Converted URL", required=False),
        Field("redirected_column", "Heading for redirected URLs", default="Redirected URL", required=False),
        Field("delay", "Seconds to wait between URLs", "number", default=0.5, required=False, minimum=0, maximum=10,
              help="Be gentle with the video site; 0.5 is usually fine."),
    )

    def run(self, ctx: Context, session: requests.Session | None = None) -> Result:
        p = ctx.params
        try:
            wb = openpyxl.load_workbook(ctx.input_file("spreadsheet"))
        except Exception as e:
            raise ToolError(f"The spreadsheet couldn't be opened ({type(e).__name__}).") from None
        sheet = wb.active
        headings = [sheet.cell(row=1, column=c).value for c in range(1, sheet.max_column + 1)]
        if p["source_column"] not in headings:
            found = ", ".join(str(h) for h in headings if h) or "none"
            raise ToolError(f"No column headed “{p['source_column']}” in row 1. Headings found: {found}.")
        source = headings.index(p["source_column"]) + 1
        total = sheet.max_row - 1
        if total > MAX_ROWS:
            raise ToolError(f"The sheet has {total:,} rows; the limit is {MAX_ROWS:,}. Split it into smaller files.")

        converted_col, redirected_col = sheet.max_column + 1, sheet.max_column + 2
        _set(sheet, 1, converted_col, p["converted_column"])
        _set(sheet, 1, redirected_col, p["redirected_column"])

        api_key = ctx.settings.keys.get(ctx.environment or "", "") or None
        session = session or requests.Session()
        session.headers.setdefault("User-Agent", "AlmaTools-URLRedirect/1.0")
        out = ctx.output_file(OUTPUT_NAME)
        counts = {"rows": 0, MANUAL: 0, "redirected": 0, NO_REDIRECT: 0, "errors": 0}
        preview = []

        ctx.log(f"{total} row(s). Following redirects...")
        for row in range(2, sheet.max_row + 1):
            counts["rows"] += 1
            converted = convert_url_value(sheet.cell(row=row, column=source).value)
            _set(sheet, row, converted_col, converted)
            if converted == MANUAL:
                counts[MANUAL] += 1
                redirected = NO_REDIRECT
            else:
                results = []
                for url in [u.strip() for u in converted.split(",") if u.strip()]:
                    if "watch=" not in url:
                        results.append(NO_REDIRECT)
                        continue
                    r = follow_redirects(url, session, api_key)
                    results.append(r)
                    if r.startswith(f"{NO_REDIRECT} (error"):
                        counts["errors"] += 1
                    elif r == NO_REDIRECT:
                        counts[NO_REDIRECT] += 1
                    else:
                        counts["redirected"] += 1
                    time.sleep(p["delay"])
                redirected = ", ".join(results)
            _set(sheet, row, redirected_col, redirected)
            if len(preview) < 25:
                preview.append([row, converted, redirected])
            if counts["rows"] % 50 == 0:
                wb.save(out)
                ctx.log(f"  {counts['rows']} of {total} rows done")
        wb.save(out)
        ctx.log("Done.")

        return (Result(summary=f"Processed {counts['rows']} row(s). Download the spreadsheet below.", files=[OUTPUT_NAME])
                .pairs("Counts", [("Rows", counts["rows"]), ("Redirected URLs", counts["redirected"]),
                                  ("URLs that don't redirect", counts[NO_REDIRECT]),
                                  ("URLs that couldn't be checked", counts["errors"]),
                                  ("Rows needing manual cleanup", counts[MANUAL])])
                .table("First rows", ["Row", p["converted_column"], p["redirected_column"]], preview,
                       note="The full results are in the spreadsheet." if total > 25 else ""))
