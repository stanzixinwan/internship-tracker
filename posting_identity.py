"""Extract posting identities from employer URLs and compare existing rows."""

import re
from collections import defaultdict
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


TRACKING_PARAMS = {"ref", "gh_src", "lever-source", "source", "fbclid", "gclid"}
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
HOST_POSTING_PATHS = {
    "amazon.jobs": r"/jobs/(\d+)(?:/|$)",
    "apply.careers.microsoft.com": r"/careers/job/(\d+)(?:/|$)",
    "careers.qualcomm.com": r"/careers/job/(\d+)(?:/|$)",
    "qualcomm.eightfold.ai": r"/careers/job/(\d+)(?:/|$)",
    "lifeattiktok.com": r"/search/(\d+)(?:/|$)",
    "metacareers.com": r"/jobs/(\d+)(?:/|$)",
    "tesla.com": r"/careers/search/job/(?:[^/]*-)?(\d+)(?:/|$)",
    "jobs.smartrecruiters.com": r"/[^/]+/(\d+)(?:-|/|$)",
}


def link_identity(url):
    try:
        parsed = urlsplit(str(url).strip())
    except ValueError:
        return "", None
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return "", None

    host = parsed.hostname.removeprefix("www.")
    path = parsed.path.rstrip("/")
    query = parse_qsl(parsed.query, keep_blank_values=True)
    normalized_query = sorted(
        (key, value) for key, value in query
        if key.lower() not in TRACKING_PARAMS and not key.lower().startswith("utm_")
    )
    canonical = urlunsplit(("https", host, path, urlencode(normalized_query), ""))
    params = dict(query)
    gh_id = params.get("gh_jid", "")
    if gh_id.isdecimal():
        return canonical, ("greenhouse", gh_id)
    if host in {"boards.greenhouse.io", "job-boards.greenhouse.io",
                "boards.eu.greenhouse.io", "job-boards.eu.greenhouse.io"}:
        match = re.search(r"/jobs/(\d+)(?:/|$)", path)
        job_id = match.group(1) if match else params.get("token", "")
        if job_id.isdecimal():
            region = "greenhouse-eu" if ".eu." in host else "greenhouse"
            return canonical, (region, job_id)
    if host in {"jobs.lever.co", "jobs.eu.lever.co", "jobs.ashbyhq.com"}:
        match = re.match(rf"/[^/]+/({UUID})(?:/|$)", path, re.IGNORECASE)
        if match:
            return canonical, (host, match.group(1).lower())
    if host in {"jobs.dover.com", "app.dover.io"}:
        # Dover public job and application URLs use the same global posting UUID.
        route = r"/job/" if host == "jobs.dover.com" else r"/apply/job/"
        match = re.fullmatch(rf"{route}({UUID})", path, re.IGNORECASE)
        if match:
            return canonical, ("dover", match.group(1).lower())
    if host.endswith(".myworkdayjobs.com") and "/job/" in path.lower():
        # The title/locale/board can vary, but the tenant and requisition stay.
        match = re.search(r"_([a-z][a-z\d-]*\d)$", path.removesuffix("/apply"), re.IGNORECASE)
        if match:
            return canonical, (f"workday:{host.split('.')[0]}", match.group(1).upper())
    pattern = HOST_POSTING_PATHS.get(host)
    if host.endswith(".icims.com"):
        pattern = r"/jobs/(\d+)(?:/|$)"
    match = re.search(pattern, path) if pattern else None
    if match:
        return canonical, (host, match.group(1))
    for name, value in query:
        if name.casefold() in {"jobid", "jobrequisitionid", "requisitionid", "jobreqid"} and value:
            return canonical, (host, value)
    return canonical, None


def posting_key(company, role, location):
    def words(value):
        return " ".join(re.findall(r"\w+", str(value).casefold()))

    place = words(location)
    place = re.sub(r"\b(?:nyc|new york city|new york ny|ny ny)\b", "new york", place)
    place = re.sub(r"\b(?:sf|san francisco ca)\b", "san francisco", place)
    return words(company), words(role), place


AMBIGUOUS = object()

def normalize_job_id(value):
    """Normalize exact requisition IDs, including numeric values read from Sheets."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip().casefold() if value is not None else ""


def board_ids(links, job_id):
    """Recognize same ATS board even when company display names differ."""
    if not job_id:
        return set()
    value = normalize_job_id(job_id[1])
    identities = set()
    for link in links:
        parsed = urlsplit(link)
        host = parsed.hostname or ""
        parts = parsed.path.strip("/").split("/")
        if not parts or not parts[0]:
            continue
        if host in {"jobs.lever.co", "jobs.eu.lever.co", "jobs.ashbyhq.com",
                    "boards.greenhouse.io", "job-boards.greenhouse.io",
                    "boards.eu.greenhouse.io", "job-boards.eu.greenhouse.io",
                    "jobs.smartrecruiters.com"}:
            identities.add((host.replace("job-boards.", "boards."), parts[0].casefold(), value))
        elif host in {"jobs.dover.com", "app.dover.io"} and job_id[0] == "dover":
            identities.add(("dover", value))
        elif host.endswith(".myworkdayjobs.com") or host in HOST_POSTING_PATHS or host.endswith(".icims.com"):
            # Qualcomm exposes the same requisitions on its branded and Eightfold domains.
            board = "careers.qualcomm.com" if host == "qualcomm.eightfold.ai" else host
            identities.add((board, value))
    return identities


class PostingIndex:
    """Index exact links and employer-scoped IDs; use text only if IDs are missing."""

    def __init__(self):
        self.ids = {}
        self.board_ids = {}
        self.links = defaultdict(set)
        self.by_text = defaultdict(set)
        self.identifiable_rows = set()
        self.row_ids = defaultdict(set)

    @staticmethod
    def id_values(job_id, explicit_id):
        values = {normalize_job_id(explicit_id)}
        if job_id:
            values.add(normalize_job_id(job_id[1]))
        return values - {""}

    def find(self, links, job_id, key, explicit_id=None):
        ids = self.id_values(job_id, explicit_id)
        company = key[0]
        for value in sorted(ids):
            if company and (company, value) in self.ids:
                return self.ids[company, value]
        for scoped_id in sorted(board_ids(links, job_id)):
            if scoped_id in self.board_ids:
                return self.board_ids[scoped_id]
        # A common careers URL may be shared by several distinct postings.
        # Never collapse two conflicting known requisitions on URL/text alone.
        for link in sorted(links):
            candidates = self.links.get(link, set())
            compatible = {row for row in candidates
                          if not ids or not self.row_ids[row] or ids & self.row_ids[row]}
            if len(compatible) == 1:
                return next(iter(compatible))
        if all(key):
            candidates = self.by_text.get(key, set())
            if ids:
                candidates = candidates - self.identifiable_rows
            if len(candidates) == 1:
                return next(iter(candidates))
            if not ids and len(candidates) > 1:
                return AMBIGUOUS
        return None

    def add(self, links, job_id, key, row, explicit_id=None):
        ids = self.id_values(job_id, explicit_id)
        self.row_ids[row].update(ids)
        if ids:
            self.identifiable_rows.add(row)
        if key[0]:
            for value in ids:
                self.ids.setdefault((key[0], value), row)
        for scoped_id in board_ids(links, job_id):
            self.board_ids.setdefault(scoped_id, row)
        for link in links:
            if link:
                self.links[link].add(row)
        if all(key):
            self.by_text[key].add(row)
