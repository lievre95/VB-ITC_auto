import argparse
import base64
import datetime as dt
import hashlib
import html
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from typing import Dict, List, Optional, Tuple


DEFAULT_URLS = [
    "https://www.ebics.de/de/aktuelles",
    "https://www.ebics.de/de/ebics-standard",
    "https://www.ebics.de/de/ebics-standard/krypto-lifecycle",
    "https://www.ebics.de/de/datenformate/verabschiedete-change-requests-fuer-die-folgeversion",
    "https://www.ebics.de/de/datenformate/ergaenzende-dokumente",
    "https://www.ebics.de/de/datenformate/format-lifecycle",
    "https://www.ebics.de/de/datenformate/internationale-datenformate",
    "https://www.fints.org/de/aktuelles",
    "https://www.fints.org/de/spezifikation/aenderungen",
]

FINTS_TABS = [
    "Geschäftsvorfälle",
    "FinTS 4.x",
    "FinTS 3.0 Protokoll",
    "FinTS 3.0 HBCI",
    "FinTS 3.0 PIN/TAN",
    "FinTS Secoder",
    "HBCI 2.2",
]


class TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.chunks: List[str] = []

    def handle_data(self, data: str) -> None:
        if data and not data.isspace():
            self.chunks.append(data.strip())

    def text(self) -> str:
        return " ".join(self.chunks)


def fetch_url(url: str, timeout: int = 20) -> Tuple[str, Dict[str, str]]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "VB-ITC-auto-spec-monitor/1.0",
            "Accept": "text/html,application/xhtml+xml",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        raw = response.read()
        headers = {k.lower(): v for k, v in response.headers.items()}
        html_text = raw.decode("utf-8", errors="replace")
    return html_text, headers


def strip_to_text(html_text: str) -> str:
    html_text = re.sub(r"(?is)<script.*?>.*?</script>", " ", html_text)
    html_text = re.sub(r"(?is)<style.*?>.*?</style>", " ", html_text)
    parser = TextExtractor()
    parser.feed(html_text)
    text = parser.text()
    text = re.sub(r"\s+", " ", text).strip()
    return text


def get_title(html_text: str) -> str:
    match = re.search(r"(?is)<title[^>]*>(.*?)</title>", html_text)
    if not match:
        return "No title"
    return html.unescape(re.sub(r"\s+", " ", match.group(1)).strip())


def page_signature(html_text: str) -> str:
    text = strip_to_text(html_text)
    compact = text[:60000]
    return hashlib.sha256(compact.encode("utf-8")).hexdigest()


def load_state(state_path: str) -> Dict[str, Dict[str, str]]:
    if not os.path.exists(state_path):
        return {}
    with open(state_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        return {}
    return data


def save_state(state_path: str, state: Dict[str, Dict[str, str]]) -> None:
    with open(state_path, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def fetch_wayback_latest(url: str, timeout: int = 20) -> Optional[Dict[str, str]]:
    encoded = urllib.parse.quote(url, safe="")
    wayback_url = f"https://archive.org/wayback/available?url={encoded}"
    req = urllib.request.Request(wayback_url, headers={"User-Agent": "VB-ITC-auto-spec-monitor/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8", errors="replace"))
    except Exception:
        return None

    snapshots = data.get("archived_snapshots", {})
    closest = snapshots.get("closest")
    if not closest:
        return None
    return {
        "timestamp": str(closest.get("timestamp", "")),
        "available": str(closest.get("available", False)),
        "status": str(closest.get("status", "")),
        "archive_url": str(closest.get("url", "")),
    }


def build_report(
    results: List[Dict[str, str]],
    include_wayback: bool,
    confluence_page_url: Optional[str],
) -> str:
    now_utc = iso_now()
    lines: List[str] = []
    lines.append("<h1>Bank Specification Monitor (Mockup)</h1>")
    lines.append(f"<p><strong>Generated (UTC):</strong> {html.escape(now_utc)}</p>")
    if confluence_page_url:
        lines.append(
            "<p><strong>Target page:</strong> "
            f"<a href=\"{html.escape(confluence_page_url)}\">{html.escape(confluence_page_url)}</a></p>"
        )

    changed = [r for r in results if r.get("status") == "CHANGED"]
    lines.append(f"<p><strong>Changed pages:</strong> {len(changed)} / {len(results)}</p>")

    lines.append("<h2>Monitored Sources</h2>")
    lines.append("<table><tbody>")
    lines.append(
        "<tr><th>Type</th><th>URL</th><th>Status</th><th>Title</th><th>Last-Modified</th><th>ETag</th></tr>"
    )
    for r in results:
        lines.append(
            "<tr>"
            f"<td>{html.escape(r.get('source_type', ''))}</td>"
            f"<td><a href=\"{html.escape(r['url'])}\">{html.escape(r['url'])}</a></td>"
            f"<td><strong>{html.escape(r['status'])}</strong></td>"
            f"<td>{html.escape(r.get('title', ''))}</td>"
            f"<td>{html.escape(r.get('last_modified', ''))}</td>"
            f"<td>{html.escape(r.get('etag', ''))}</td>"
            "</tr>"
        )
    lines.append("</tbody></table>")

    lines.append("<h2>FinTS Scope (Reference Tabs)</h2>")
    lines.append("<ul>")
    for tab in FINTS_TABS:
        lines.append(f"<li>{html.escape(tab)}</li>")
    lines.append("</ul>")

    if include_wayback:
        lines.append("<h2>Internet History (Wayback) Validation</h2>")
        lines.append("<table><tbody>")
        lines.append("<tr><th>URL</th><th>Archive Timestamp</th><th>Status</th><th>Archive Link</th></tr>")
        for r in results:
            wb = r.get("wayback", "")
            if not wb:
                lines.append(
                    "<tr>"
                    f"<td>{html.escape(r['url'])}</td><td>-</td><td>not found</td><td>-</td>"
                    "</tr>"
                )
                continue
            wb_obj = json.loads(wb)
            lines.append(
                "<tr>"
                f"<td>{html.escape(r['url'])}</td>"
                f"<td>{html.escape(wb_obj.get('timestamp', ''))}</td>"
                f"<td>{html.escape(wb_obj.get('status', ''))}</td>"
                f"<td><a href=\"{html.escape(wb_obj.get('archive_url', ''))}\">archive</a></td>"
                "</tr>"
            )
        lines.append("</tbody></table>")

    lines.append("<h2>Automation Notes</h2>")
    lines.append(
        "<p>This mockup updates one Confluence page. "
        "When page content changes, Confluence notifies page watchers "
        "(Schnittstellenmanagement as observers) by email.</p>"
    )
    return "\n".join(lines)


def confluence_request(
    method: str,
    url: str,
    token: str,
    payload: Optional[dict] = None,
    auth_mode: str = "bearer",
    username: Optional[str] = None,
    timeout: int = 30,
) -> dict:
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    if auth_mode == "basic":
        if not username:
            raise ValueError("username is required for basic auth mode")
        creds = f"{username}:{token}".encode("utf-8")
        headers["Authorization"] = "Basic " + base64.b64encode(creds).decode("ascii")
    else:
        headers["Authorization"] = f"Bearer {token}"

    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        body = response.read().decode("utf-8", errors="replace")
        if not body:
            return {}
        return json.loads(body)


def find_page_by_title(base_url: str, space_key: str, title: str, token: str, auth_mode: str, username: Optional[str]) -> Optional[dict]:
    q_title = urllib.parse.quote(title, safe="")
    q_space = urllib.parse.quote(space_key, safe="")
    url = f"{base_url}/rest/api/content?spaceKey={q_space}&title={q_title}&expand=version"
    data = confluence_request("GET", url, token, None, auth_mode, username)
    results = data.get("results", [])
    if not results:
        return None
    return results[0]


def create_page(
    base_url: str,
    space_key: str,
    parent_page_id: Optional[str],
    title: str,
    body_storage: str,
    token: str,
    auth_mode: str,
    username: Optional[str],
) -> dict:
    payload = {
        "type": "page",
        "title": title,
        "space": {"key": space_key},
        "body": {"storage": {"value": body_storage, "representation": "storage"}},
    }
    if parent_page_id:
        payload["ancestors"] = [{"id": str(parent_page_id)}]
    return confluence_request("POST", f"{base_url}/rest/api/content", token, payload, auth_mode, username)


def update_page(
    base_url: str,
    page_id: str,
    title: str,
    current_version: int,
    body_storage: str,
    token: str,
    auth_mode: str,
    username: Optional[str],
) -> dict:
    payload = {
        "id": str(page_id),
        "type": "page",
        "title": title,
        "version": {"number": int(current_version) + 1},
        "body": {"storage": {"value": body_storage, "representation": "storage"}},
    }
    return confluence_request("PUT", f"{base_url}/rest/api/content/{page_id}", token, payload, auth_mode, username)


def normalize_base_url(url: str) -> str:
    return url.rstrip("/")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Mockup: Monitor EBICS/FinTS pages and publish aggregated changes to Confluence."
    )
    parser.add_argument("--confluence-base-url", required=True, help="Confluence base URL, e.g. https://company.atlassian.net/wiki")
    parser.add_argument("--space-key", required=True, help="Confluence space key")
    parser.add_argument(
        "--parent-page-id",
        default="",
        help="Optional parent page ID. If omitted, page is created at the space root.",
    )
    parser.add_argument("--page-title", required=True, help="Target page title")
    parser.add_argument(
        "--confluence-token",
        default=os.getenv("CONFLUENCE_TOKEN", ""),
        help="Confluence token (or set CONFLUENCE_TOKEN env var)",
    )
    parser.add_argument(
        "--confluence-username",
        default=os.getenv("CONFLUENCE_USERNAME", ""),
        help="Username/email for basic auth mode (or CONFLUENCE_USERNAME)",
    )
    parser.add_argument(
        "--auth-mode",
        choices=["bearer", "basic"],
        default="bearer",
        help="Confluence auth mode: bearer (PAT) or basic (username + api token)",
    )
    parser.add_argument(
        "--state-file",
        default=".spec_monitor_state.json",
        help="Path to local state file for change detection",
    )
    parser.add_argument(
        "--check-wayback",
        action="store_true",
        help="Include Wayback Machine latest snapshot info for each monitored URL",
    )
    parser.add_argument(
        "--extra-url",
        action="append",
        default=[],
        help="Additional URL(s) to monitor. Can be passed multiple times.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    token = args.confluence_token.strip()
    if not token:
        print("ERROR: Missing Confluence token. Use --confluence-token or CONFLUENCE_TOKEN.", file=sys.stderr)
        return 2
    if args.auth_mode == "basic" and not args.confluence_username.strip():
        print("ERROR: Missing username for basic auth mode. Use --confluence-username or CONFLUENCE_USERNAME.", file=sys.stderr)
        return 2

    urls = list(DEFAULT_URLS)
    urls.extend(args.extra_url)

    base_url = normalize_base_url(args.confluence_base_url)
    state = load_state(args.state_file)
    next_state: Dict[str, Dict[str, str]] = {}
    results: List[Dict[str, str]] = []

    for url in urls:
        source_type = "EBICS" if "ebics.de" in url else "FinTS/HBCI"
        row: Dict[str, str] = {"url": url, "source_type": source_type}
        try:
            html_text, headers = fetch_url(url)
            title = get_title(html_text)
            sig = page_signature(html_text)
            prev = state.get(url, {})
            status = "CHANGED" if prev.get("signature") and prev.get("signature") != sig else "UNCHANGED"

            row["status"] = status
            row["title"] = title
            row["etag"] = headers.get("etag", "")
            row["last_modified"] = headers.get("last-modified", "")

            next_state[url] = {
                "signature": sig,
                "fetched_at": iso_now(),
                "title": title,
                "etag": row["etag"],
                "last_modified": row["last_modified"],
            }

            if args.check_wayback:
                wb = fetch_wayback_latest(url)
                if wb:
                    row["wayback"] = json.dumps(wb, ensure_ascii=False)
        except urllib.error.URLError as e:
            row["status"] = "ERROR"
            row["title"] = f"Fetch error: {e}"
            row["etag"] = ""
            row["last_modified"] = ""
        except Exception as e:
            row["status"] = "ERROR"
            row["title"] = f"Unexpected error: {e}"
            row["etag"] = ""
            row["last_modified"] = ""

        results.append(row)

    page_link = f"{base_url}/spaces/{urllib.parse.quote(args.space_key, safe='')}"
    report_html = build_report(results, args.check_wayback, page_link)

    existing = find_page_by_title(
        base_url=base_url,
        space_key=args.space_key,
        title=args.page_title,
        token=token,
        auth_mode=args.auth_mode,
        username=args.confluence_username.strip() or None,
    )

    if existing is None:
        created = create_page(
            base_url=base_url,
            space_key=args.space_key,
            parent_page_id=args.parent_page_id,
            title=args.page_title,
            body_storage=report_html,
            token=token,
            auth_mode=args.auth_mode,
            username=args.confluence_username.strip() or None,
        )
        page_id = str(created.get("id", ""))
        webui = created.get("_links", {}).get("webui", "")
        print(f"Confluence page created. id={page_id} path={webui}")
    else:
        page_id = str(existing["id"])
        version = int(existing.get("version", {}).get("number", 1))
        updated = update_page(
            base_url=base_url,
            page_id=page_id,
            title=args.page_title,
            current_version=version,
            body_storage=report_html,
            token=token,
            auth_mode=args.auth_mode,
            username=args.confluence_username.strip() or None,
        )
        webui = updated.get("_links", {}).get("webui", "")
        print(f"Confluence page updated. id={page_id} path={webui}")

    save_state(args.state_file, next_state)
    print(f"State written to {args.state_file}")
    print("Done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
