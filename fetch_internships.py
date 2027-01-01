#!/usr/bin/env python3
"""
Scan internship lists for new postings and add them to a Google Sheet.

Required environment variables (set as GitHub Actions secrets):
  GOOGLE_SERVICE_ACCOUNT_JSON  - full contents of your service account key file (JSON)
  SHEET_ID                     - the Google Sheet's ID (the long id in its URL)

Optional environment variables:
  SHEET_TAB                    - worksheet/tab name to write into (default: "Sheet1")
  SHEET_ARCHIVE_TAB            - optional archive tab to index (default: "已移除岗位")

Run locally for testing:
  pip install -r requirements.txt
  export GOOGLE_SERVICE_ACCOUNT_JSON="$(cat service-account.json)"
  export SHEET_ID="your-sheet-id"
  python fetch_internships.py
"""

import os
import re
import sys
import json
import datetime
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

from config import (
    SOURCES,
    SECTION_HEADERS,
    KEYWORDS,
    EXCLUDE_ROLE_KEYWORDS,
    EXCLUDE_COOP,
    EXCLUDE_COMPANIES,
    EXCLUDE_LOCATIONS,
    MAX_AGE_DAYS,
    SHEET_HEADERS,
    DEFAULT_STATUS,
    ADVANCED_DEGREE_EMOJI,
    CLOSED_EMOJI,
    FIRE_EMOJI,
    NO_SPONSORSHIP_EMOJI,
    US_CITIZEN_EMOJI,
    SAME_COMPANY_MARK,
)
from posting_identity import AMBIGUOUS, PostingIndex, link_identity, posting_key

# ---------------------------------------------------------------------------
# FETCH + PARSE
# ---------------------------------------------------------------------------

def split_sections(content: str) -> dict:
    starts = sorted(
        (i, name) for name, marker in SECTION_HEADERS
        if (i := content.find(marker)) >= 0
    )
    ends = [i for i, _ in starts[1:]] + [len(content)]
    return {name: content[start:end] for (start, name), end in zip(starts, ends)}


def is_coop_role(role: str) -> bool:
    """True when the title is a co-op (including Co-op), not 'cooperative'."""
    collapsed = role.lower().replace("co-op", "coop").replace("co op", "coop")
    tokens = "".join(ch if ch.isalnum() else " " for ch in collapsed).split()
    return "coop" in tokens


def is_excluded_company(company: str) -> bool:
    tokens = "".join(ch if ch.isalnum() else " " for ch in company.lower()).split()
    blocked = {name.lower() for name in EXCLUDE_COMPANIES}
    return any(token in blocked for token in tokens)


# State abbrev must follow a comma, so "Remote in UK" is not read as Indiana
# and ", Canada" is not read as California.
_US_STATE_RE = re.compile(
    r",\s*(?:AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|"
    r"MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|"
    r"TX|UT|VT|VA|WA|WV|WI|WY|DC)\b",
    re.IGNORECASE,
)
_US_CITY_TOKENS = {"sf", "nyc", "la"}


def is_excluded_location(location: str) -> bool:
    if not EXCLUDE_LOCATIONS:
        return False
    text = location.lower().replace("u.k.", "uk").replace("u.k", "uk")
    tokens = set(re.findall(r"[a-z0-9]+", text))
    wanted = {name.lower() for name in EXCLUDE_LOCATIONS}

    is_target = False
    if "uk" in wanted and (
        "uk" in tokens or "united kingdom" in text or "great britain" in text
    ):
        is_target = True
    if "canada" in wanted and ("canada" in tokens or "canadian" in tokens):
        is_target = True
    if not is_target:
        return False
    if _US_STATE_RE.search(text) or (tokens & _US_CITY_TOKENS):
        return False
    if "usa" in tokens or "united states" in text:
        return False
    return True


def is_excluded_role(role: str) -> bool:
    text = role.lower()
    if any(kw in text for kw in EXCLUDE_ROLE_KEYWORDS):
        return True
    if EXCLUDE_COOP and is_coop_role(role):
        return True
    return False


def parse_age_to_days(age_text: str):
    age_text = age_text.strip().lower()
    try:
        if age_text.endswith("mo"):
            return int(age_text[:-2]) * 30
        if age_text.endswith("y"):
            return int(age_text[:-1]) * 365
        if age_text.endswith("d"):
            return int(age_text[:-1])
    except ValueError:
        return None
    return None


def format_date(d: datetime.date) -> str:
    return d.strftime("%m/%d/%Y")


def date_posted(today: datetime.date, age_days):
    """Estimate the posting date as discovery date minus README age."""
    if age_days is None:
        return ""
    return format_date(today - datetime.timedelta(days=age_days))


SOURCE_FLAGS = {
    NO_SPONSORSHIP_EMOJI: "No sponsorship",
    US_CITIZEN_EMOJI: "U.S. citizenship required",
    ADVANCED_DEGREE_EMOJI: "Advanced degree required",
}


def parse_vansh_age(value, today):
    try:
        posted = datetime.datetime.strptime(f"{value} {today.year}", "%b %d %Y").date()
    except ValueError:
        return None
    if posted > today:
        try:
            posted = posted.replace(year=today.year - 1)
        except ValueError:
            return None
    return (today - posted).days


def raw_rows(content, source_format):
    from bs4 import BeautifulSoup

    if source_format == "simplify":
        for category, html in split_sections(content).items():
            soup = BeautifulSoup(html, "html.parser")
            yield category, (
                cells[:5] for row in soup.find_all("tr")
                if len(cells := row.find_all("td")) >= 5
            )
        return

    if source_format == "vansh":
        start = re.search(
            r"^\| Company \| Role \| Location \| Application/Link \| Date Posted \|",
            content, re.MULTILINE,
        )
        category = ""
    else:
        start = re.search(r"^## 2027 USA (SWE|AI) Internships\b", content, re.MULTILINE)
        category = {"SWE": "Software Engineering", "AI": "Data Science, AI & ML"}.get(
            start.group(1) if start else None, ""
        )
    if not start:
        return

    def markdown_rows():
        for line in content[start.end():].splitlines():
            if line.startswith("## "):
                break
            if not line.startswith("|") or not line.rstrip().endswith("|"):
                continue
            fields = re.split(r"(?<!\\)\|", line.strip())[1:-1]
            if source_format == "speedy" and len(fields) == 6:
                del fields[3]  # Some SpeedyApply tables include a salary column.
            if len(fields) == 5:
                yield [BeautifulSoup(field.replace(r"\|", "|"), "html.parser") for field in fields]

    yield category, markdown_rows()


def extract_rows(content, source_format, today):
    recognized = False
    results = []
    for category, rows in raw_rows(content, source_format):
        recognized = True
        last_company = ""
        for company_cell, role_cell, loc_cell, app_cell, date_cell in rows:
            company_text = company_cell.get_text(" ", strip=True)
            role = role_cell.get_text(" ", strip=True)
            location = loc_cell.get_text(", " if source_format != "simplify" else " ", strip=True)
            age = date_cell.get_text(" ", strip=True)
            original_company = company_text
            for marker in (*SOURCE_FLAGS, FIRE_EMOJI, CLOSED_EMOJI):
                company_text = company_text.replace(marker, "").strip()
            if company_text not in ("", SAME_COMPANY_MARK):
                last_company = company_text
            company = last_company
            link_tag = app_cell.find("a", href=True)
            marked_text = original_company + role + app_cell.get_text()
            if not company or not role or not link_tag or CLOSED_EMOJI in marked_text:
                continue
            link = link_tag["href"]
            if not link_identity(link)[0]:
                continue

            age_days = parse_vansh_age(age, today) if source_format == "vansh" else parse_age_to_days(age)
            if MAX_AGE_DAYS is not None and age_days is not None and age_days > MAX_AGE_DAYS:
                continue

            combined = f"{company} {role}".lower()
            if not any(kw in combined for kw in KEYWORDS):
                continue
            if is_excluded_role(role) or is_excluded_company(company) or is_excluded_location(location):
                continue

            results.append({
                "company": company,
                "role": role,
                "location": location,
                "category": category,
                "flags": {label for marker, label in SOURCE_FLAGS.items()
                          if marker in original_company + role},
                "age_days": age_days,
                "link": link,
            })
    if not recognized:
        raise ValueError("Could not find the expected internship table or headings.")
    return results


def resolve_vansh_link(link):
    import requests

    if urlsplit(link).hostname != "go.vansh.nyc":
        return link
    try:
        # Read the shortener's Location header without fetching the employer's page.
        with requests.get(link, timeout=8, allow_redirects=False, stream=True) as response:
            if response.is_redirect:
                destination = urljoin(link, response.headers["Location"])
                if link_identity(destination)[0] and urlsplit(destination).hostname != "go.vansh.nyc":
                    return destination
    except requests.RequestException:
        pass
    print(f"Warning: could not resolve Vansh short link {link}.")
    return link


def collect_postings(today):
    import requests

    postings = []
    successful_sources = 0
    for source, url, source_format in SOURCES:
        try:
            response = requests.get(url, timeout=30)
            response.raise_for_status()
            entries = extract_rows(response.text, source_format, today)
        except (requests.RequestException, ValueError) as error:
            print(f"Warning: {source} scan failed: {error}")
            continue
        successful_sources += 1
        print(f"{source}: {len(entries)} posting(s) after discovery filters.")
        for posting in entries:
            original_link = posting["link"]
            link = resolve_vansh_link(original_link) if source_format == "vansh" else original_link
            canonical, job_id = link_identity(link)
            posting.update(
                link=link,
                links={canonical, link_identity(original_link)[0]},
                job_id=job_id,
                key=posting_key(posting["company"], posting["role"], posting["location"]),
                sources={source},
            )
            postings.append(posting)
    if not successful_sources:
        raise RuntimeError("No internship sources could be scanned.")
    return postings


def get_sheets_service():
    from google.oauth2.service_account import Credentials
    from googleapiclient.discovery import build

    creds_json = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
    if not creds_json:
        sys.exit("Missing GOOGLE_SERVICE_ACCOUNT_JSON environment variable.")

    info = json.loads(creds_json)
    scopes = ["https://www.googleapis.com/auth/spreadsheets"]
    creds = Credentials.from_service_account_info(info, scopes=scopes)
    return build("sheets", "v4", credentials=creds)


def sheet_state(service, sheet_id, tab, required=True):
    sheets = service.spreadsheets()
    meta = sheets.get(spreadsheetId=sheet_id, fields="sheets(properties)").execute()
    properties = next((s["properties"] for s in meta["sheets"]
                       if s["properties"]["title"] == tab), None)
    if properties is None and not required:
        return None, []
    if properties is None:
        raise RuntimeError(f"Could not find a tab named {tab!r} in the spreadsheet.")
    quoted_tab = "'" + tab.replace("'", "''") + "'"
    values = sheets.values().get(
        spreadsheetId=sheet_id, range=quoted_tab, valueRenderOption="UNFORMATTED_VALUE",
    ).execute().get("values", [])
    return properties, values


def new_postings(postings, values, archived_values=()):
    index = PostingIndex()
    row_number = 1
    for table in (values, archived_values):
        if not table:
            continue
        columns = {name: i for i, name in enumerate(table[0])}
        for row in table[1:]:
            row_number += 1

            def cell(name):
                column = columns.get(name, len(row))
                return row[column] if column < len(row) else ""

            link, job_id = link_identity(cell("Link"))
            key = posting_key(cell("Company"), cell("Role / Title"), cell("Location"))
            index.add({link}, job_id, key, row_number, explicit_id=cell("Job ID"))

    selected = {}
    # Let a known employer ID win over a short link or a URL without an ID.
    for posting in sorted(postings, key=lambda p: p["job_id"] is None):
        links, job_id, key = (posting[field] for field in ("links", "job_id", "key"))
        match = index.find(links, job_id, key)
        if match is AMBIGUOUS:
            print(f"Possible duplicate (no unique requisition): {posting['company']} / {posting['role']}")
            continue
        if match is None:
            match = -len(selected) - 1
            selected[match] = posting
        elif match in selected:
            selected[match]["sources"].update(posting["sources"])
            selected[match]["flags"].update(posting["flags"])
        index.add(links, job_id, key, match)
    return sorted(selected.values(), key=lambda p: (
        p["age_days"] is None, p["age_days"] or 0,
    ))


def sheet_row(posting, today):
    notes = [posting["category"]] if posting["category"] else []
    notes.extend(f"Source tag: {flag}" for flag in sorted(posting["flags"]))
    estimate = date_posted(today, posting["age_days"])
    if estimate:
        notes.append(f"Source date estimate: {estimate} (README listing age; not employer-verified)")
    return {
        "Company": posting["company"],
        "Role / Title": posting["role"],
        "Status": DEFAULT_STATUS,
        "Job ID": posting["job_id"][1] if posting["job_id"] else "",
        "Link": posting["link"],
        "Location": posting["location"],
        "Notes": " | ".join(notes),
        "Date Posted": "",
        "Date Found": today,
        "Source": ", ".join(sorted(posting["sources"])),
    }


SHEETS_DATE_EPOCH = datetime.date(1899, 12, 30)
DATE_FORMAT = {"numberFormat": {"type": "DATE", "pattern": "mm/dd/yyyy"}}


def date_cell(day):
    return {
        "userEnteredValue": {"numberValue": (day - SHEETS_DATE_EPOCH).days},
        "userEnteredFormat": DATE_FORMAT,
    }


def read_legacy_date(value):
    """Only recognize explicit, complete unambiguous formats; never invent dates."""
    if not isinstance(value, str) or not value:
        return None
    for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(value.strip(), fmt).date()
        except ValueError:
            continue
    return None


def date_sort_value(value):
    """Return a sortable date serial; unknown/malformed dates follow real dates."""
    if isinstance(value, datetime.date):
        return (value - SHEETS_DATE_EPOCH).days
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value if value > 0 else -1
    parsed = read_legacy_date(value)
    return (parsed - SHEETS_DATE_EPOCH).days if parsed is not None else -1


def row_move_sort_requests(gid, keys):
    """Stable descending sort of entire data rows, explicitly placing blanks last.

    Sheets sortRange has placed blank (formatted) Date Posted cells ahead of
    real serials in production. Plan moves of contiguous runs instead, without
    writing guessed dates, helper cells, or existing application values.
    Keys describe the latest read and the rows being appended in the same batch.
    The header is not included. MoveDimension destinations are pre-removal indices.
    """
    current = list(range(len(keys)))
    target = sorted(current, key=lambda row: keys[row], reverse=True)
    requests = []
    i = 0
    while i < len(target):
        if current[i] == target[i]:
            i += 1
            continue
        j = current.index(target[i], i + 1)
        length = 1
        while j + length < len(current) and i + length < len(target) and current[j+length] == target[i+length]:
            length += 1
        requests.append({"moveDimension": {
            "source": {"sheetId": gid, "dimension": "ROWS", "startIndex": j + 1,
                       "endIndex": j + length + 1},
            "destinationIndex": i + 1,
        }})
        current[i:i] = current[j:j+length]
        del current[j+length:j+2*length]
        i += length
    return requests


def write_postings(service, sheet_id, properties, values, postings, today):
    header = values[0] if values else []
    missing = [name for name in SHEET_HEADERS if name not in header]
    columns = header + missing
    gid = properties["sheetId"]
    requests_body = []
    grid = properties["gridProperties"]
    used_columns = max(len(columns), max((len(row) for row in values), default=0))
    if used_columns > grid["columnCount"]:
        requests_body.append({"appendDimension": {
            "sheetId": gid, "dimension": "COLUMNS",
            "length": used_columns - grid["columnCount"],
        }})
    if missing:
        requests_body.append({"updateCells": {
            "start": {"sheetId": gid, "rowIndex": 0, "columnIndex": len(header)},
            "rows": [{"values": [{"userEnteredValue": {"stringValue": name}}
                                 for name in missing]}],
            "fields": "userEnteredValue",
        }})

    # Preserve historical values; convert date strings into real Sheet dates so
    # sorting is chronological even across years. No other cells are rewritten.
    for row_number, row in enumerate(values[1:], start=1):
        for name in ("Date Posted", "Date Found"):
            col = columns.index(name)
            if col >= len(row):
                continue
            parsed = read_legacy_date(row[col])
            if parsed is not None:
                requests_body.append({"updateCells": {
                    "start": {"sheetId": gid, "rowIndex": row_number, "columnIndex": col},
                    "rows": [{"values": [date_cell(parsed)]}],
                    "fields": "userEnteredValue,userEnteredFormat.numberFormat",
                }})

    date_columns = [columns.index(name) for name in ("Date Posted", "Date Found")]
    keys = [tuple(date_sort_value(row[col]) if col < len(row) else -1 for col in date_columns)
            for row in values[1:]]
    if postings:
        rows = []
        for posting in postings:
            row = sheet_row(posting, today)
            keys.append(tuple(date_sort_value(row.get(name, "")) for name in ("Date Posted", "Date Found")))
            cells = []
            for column in columns:
                value = row.get(column, "")
                if isinstance(value, datetime.date):
                    cells.append(date_cell(value))
                elif value:
                    cells.append({"userEnteredValue": {"stringValue": str(value)}})
                else:
                    cells.append({})
            rows.append({"values": cells})
        # Append after the existing data instead of inserting at row 2.
        # AppendCells automatically expands a sheet if necessary.
        requests_body.append({"appendCells": {
            "sheetId": gid, "rows": rows,
            "fields": "userEnteredValue,userEnteredFormat.numberFormat",
        }})

    # Move entire rows in the same batch as appending and date normalization.
    # Keep missing dates genuinely blank; known dates are always first.
    requests_body.extend(row_move_sort_requests(gid, keys))
    if requests_body:
        service.spreadsheets().batchUpdate(
            spreadsheetId=sheet_id, body={"requests": requests_body},
        ).execute()


def main():
    sheet_id = os.environ.get("SHEET_ID")
    if not sheet_id:
        sys.exit("Missing SHEET_ID environment variable.")
    tab = os.environ.get("SHEET_TAB", "Sheet1")
    today = datetime.datetime.now(ZoneInfo("Asia/Shanghai")).date()
    postings = collect_postings(today)

    service = get_sheets_service()
    archive_tab = os.environ.get("SHEET_ARCHIVE_TAB", "已移除岗位")
    _, archived = sheet_state(service, sheet_id, archive_tab, required=False) if archive_tab != tab else (None, [])
    # Read active rows immediately before write; another writer may have updated
    # statuses or reordered the sheet while sources were being scanned.
    properties, values = sheet_state(service, sheet_id, tab)
    fresh = new_postings(postings, values, archived)
    print(f"{len(fresh)} new posting(s) to add ({len(postings) - len(fresh)} duplicates).")
    write_postings(service, sheet_id, properties, values, fresh, today)


if __name__ == "__main__":
    main()
