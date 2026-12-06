"""Extract posting identities from employer URLs and compare existing rows."""

import re
from collections import defaultdict
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


TRACKING_PARAMS = {"ref", "gh_src", "lever-source", "source", "fbclid", "gclid"}
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
HOST_POSTING_PATHS = {
    "amazon.jobs": r"/jobs/(\d+)(?:/|$)",
    "apply.careers.microsoft.com": r"/careers/job/(\d+)(?:/|$)",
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


class PostingIndex:
    """Use exact IDs/links first and text when an ID is missing."""

    def __init__(self):
        self.ids = {}
        self.links = {}
        self.by_text = defaultdict(set)
        self.identifiable_rows = set()

    def find(self, links, job_id, key):
        if job_id in self.ids:
            return self.ids[job_id]
        for link in links:
            if link in self.links:
                return self.links[link]
        if all(key):
            candidates = self.by_text.get(key, set())
            if job_id:
                candidates = candidates - self.identifiable_rows
            if len(candidates) == 1:
                return next(iter(candidates))
        return None

    def add(self, links, job_id, key, row):
        if job_id:
            self.ids[job_id] = row
            self.identifiable_rows.add(row)
        for link in links:
            if link:
                self.links[link] = row
        if all(key):
            self.by_text[key].add(row)
