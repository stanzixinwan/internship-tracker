"""Offline regression tests, with synthetic posting data and no Sheets secrets."""
import datetime as dt
import random
import unittest
from copy import deepcopy
from unittest.mock import patch

import fetch_internships as tracker
from config import SHEET_HEADERS
from posting_identity import link_identity, posting_key


TODAY = dt.date(2026, 12, 31)
HEADERS = SHEET_HEADERS + ["Extra"]
ID1 = "11111111-1111-4111-8111-111111111111"
ID2 = "22222222-2222-4222-8222-222222222222"


def new(company="Example Co", role="Software Engineering Intern", place="New York, NY",
        url=f"https://jobs.ashbyhq.com/example/{ID1}", source="Example Source", age=1):
    link, ident = link_identity(url)
    return {
        "company": company, "role": role, "location": place, "category": "SWE",
        "flags": set(), "age_days": age, "link": url, "links": {link},
        "job_id": ident, "key": posting_key(company, role, place), "sources": {source},
    }


def existing_row(**kwargs):
    return [kwargs.get(name, "") for name in HEADERS]


def cell_value(cell):
    value = cell.get("userEnteredValue", {})
    return value.get("numberValue", value.get("stringValue", ""))


class FakeSheet:
    """Exercise the real write path without sending requests to Google."""
    def __init__(self, values):
        self.values = deepcopy(values)
        self.calls = []

    def spreadsheets(self):
        return self

    def batchUpdate(self, spreadsheetId, body):
        self.calls.append(deepcopy(body["requests"]))
        for req in body["requests"]:
            if "updateCells" in req:
                data = req["updateCells"]
                row, col = data["start"]["rowIndex"], data["start"]["columnIndex"]
                for j, item in enumerate(data["rows"]):
                    while len(self.values) <= row+j:
                        self.values.append([])
                    dest = self.values[row+j]
                    cells = item["values"]
                    dest.extend([""] * max(0, col + len(cells) - len(dest)))
                    for k, cell in enumerate(cells):
                        dest[col+k] = cell_value(cell)
            elif "appendCells" in req:
                self.values.extend([[cell_value(c) for c in row["values"]]
                                    for row in req["appendCells"]["rows"]])
            elif "moveDimension" in req:
                data = req["moveDimension"]
                source = data["source"]
                assert source["dimension"] == "ROWS"
                start, end, dest = source["startIndex"], source["endIndex"], data["destinationIndex"]
                chunk = self.values[start:end]
                del self.values[start:end]
                if dest > start:
                    dest -= end - start
                self.values[dest:dest] = chunk
            elif "appendDimension" not in req:
                raise AssertionError(f"Unexpected request: {req}")
        return self

    def execute(self):
        return {}


PROPERTIES = {"sheetId": 1, "gridProperties": {"rowCount": 1000, "columnCount": 26}}


class DedupTests(unittest.TestCase):
    def test_explicit_id_from_existing_row_with_generic_url(self):
        # Different title and URL, but the same employer and exact ID.
        old = existing_row(Company="Example Co", **{"Role / Title": "Old name",
                          "Job ID": ID1, "Link": "https://example.invalid/careers",
                          "Status": "Applied", "Notes": "Keep", "Location": "Seattle"})
        self.assertEqual(tracker.new_postings([new()], [HEADERS, old]), [])

    def test_different_companies_with_same_numeric_id(self):
        old = existing_row(Company="Other Company", **{"Role / Title": "SWE Intern",
                          "Job ID": 1234567, "Link": "https://other.invalid/careers"})
        p = new(url="https://job-boards.greenhouse.io/example/jobs/1234567")
        self.assertEqual(len(tracker.new_postings([p], [HEADERS, old])), 1)

    def test_distinct_ids_same_title(self):
        old = existing_row(Company="Example Co", **{"Role / Title": "Software Engineering Intern",
                          "Job ID": ID2, "Link": f"https://jobs.ashbyhq.com/example/{ID2}",
                          "Location": "New York, NY"})
        self.assertEqual(len(tracker.new_postings([new()], [HEADERS, old])), 1)

    def test_shared_generic_url_does_not_collapse_distinct_ids(self):
        old = existing_row(Company="Example Co", **{"Role / Title": "Software Engineering Intern",
                          "Job ID": ID2, "Link": "https://example.invalid/careers",
                          "Location": "New York, NY"})
        p = new()
        p["links"].add("https://example.invalid/careers")
        self.assertEqual(len(tracker.new_postings([p], [HEADERS, old])), 1)

    def test_same_board_alias_and_url_variation(self):
        old = existing_row(Company="Example Group", **{"Role / Title": "Old name",
                          "Job ID": ID1, "Link": f"https://jobs.ashbyhq.com/example/{ID1}/application"})
        self.assertEqual(tracker.new_postings([new()], [HEADERS, old]), [])

    def test_archive_is_deduped_by_explicit_id(self):
        old = existing_row(Company="Example Co", **{"Role / Title": "Old role",
                          "Job ID": ID1, "Link": "https://example.invalid/jobs"})
        self.assertEqual(tracker.new_postings([new()], [HEADERS], [HEADERS, old]), [])

    def test_qualcomm_cross_domain_archive_id(self):
        # Official and Eightfold aliases refer to the exact same requisition,
        # even when the title and location differ between discovery sources.
        old = existing_row(Company="Qualcomm", **{
            "Role / Title": "Government Technologies ML Intern",
            "Job ID": "446723037891",
            "Link": "https://qualcomm.eightfold.ai/careers/job/446723037891?ref=old",
            "Location": "Boulder, CO San Diego, CA",
        })
        candidate = new(company="Qualcomm", role="QGOV Machine Learning Internship",
                        place="San Diego, CA",
                        url="https://careers.qualcomm.com/careers/job/446723037891")
        self.assertEqual(tracker.new_postings([candidate], [HEADERS], [HEADERS, old]), [])
        alias = new(company="Qualcomm Technologies", role="QGOV ML / AI",
                    place="San Diego, CA",
                    url="https://careers.qualcomm.com/careers/job/446723037891")
        self.assertEqual(tracker.new_postings([alias], [HEADERS], [HEADERS, old]), [])
        distinct = new(company="Qualcomm", role="QGOV Machine Learning Internship",
                       place="San Diego, CA",
                       url="https://careers.qualcomm.com/careers/job/446723037892")
        self.assertEqual(len(tracker.new_postings([distinct], [HEADERS], [HEADERS, old])), 1)

    def test_dover_cross_domain_same_uuid_active_and_archive(self):
        # Discovery link is the apply URL, historical tracker has the job URL.
        old = existing_row(Company="Avary.ai", **{"Role / Title": "Full-Stack Software Engineer Intern",
            "Job ID": ID1, "Link": f"https://jobs.dover.com/job/{ID1}", "Location": "Remote (International)"})
        candidate = new(company="Avary.ai", place="USA", url=f"https://app.dover.io/apply/job/{ID1}/")
        self.assertEqual(tracker.new_postings([candidate], [HEADERS, old]), [])
        self.assertEqual(tracker.new_postings([candidate], [HEADERS], [HEADERS, old]), [])
        # Same Dover posting UUID also survives company display alias differences.
        alias = new(company="Avary AI", place="Remote US", url=f"https://app.dover.io/apply/job/{ID1}/")
        self.assertEqual(tracker.new_postings([alias], [HEADERS, old]), [])
        distinct = new(company="Avary.ai", place="USA", url=f"https://app.dover.io/apply/job/{ID2}/")
        self.assertEqual(len(tracker.new_postings([distinct], [HEADERS, old])), 1)
        self.assertEqual(link_identity(f"https://notdover.example/apply/job/{ID1}")[1], None)

    def test_merge_sources_within_scan(self):
        a = new(source="A")
        b = new(source="B", url=f"https://jobs.ashbyhq.com/example/{ID1}?utm_source=tracked")
        found = tracker.new_postings([a, b], [HEADERS])
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["sources"], {"A", "B"})

    def test_text_ambiguity_does_not_add_third_duplicate(self):
        rows = [existing_row(Company="Example Co", **{"Role / Title": "Software Engineering Intern",
                 "Job ID": ident, "Link": f"https://jobs.ashbyhq.com/example/{ident}",
                 "Location": "New York, NY"}) for ident in (ID1, ID2)]
        p = new(url="https://example.invalid/careers")
        self.assertEqual(tracker.new_postings([p], [HEADERS, *rows]), [])


class DateAndWriteTests(unittest.TestCase):
    def test_estimate_is_never_date_posted(self):
        row = tracker.sheet_row(new(age=2), TODAY)
        self.assertEqual(row["Date Posted"], "")
        self.assertEqual(row["Date Found"], TODAY)
        self.assertIn("Source date estimate: 12/29/2026", row["Notes"])
        self.assertNotIn("Source date estimate", tracker.sheet_row(new(age=None), TODAY)["Notes"])

    def test_date_sort_preserves_full_rows_status_link_and_notes(self):
        older = existing_row(Company="Older", **{"Date Posted": "09/15/2026", "Status": "Rejected",
                             "Link": "https://older.invalid/1", "Notes": "older", "Extra": "keep"})
        latest = existing_row(Company="Latest", **{"Date Posted": "2026-12-30", "Status": "Applied",
                              "Link": "https://latest.invalid/1", "Notes": "latest", "Extra": "keep too"})
        blank = existing_row(Company="No dates", **{"Status": "OA", "Link": "https://blank.invalid/1"})
        existing = [HEADERS, older, blank, latest]
        svc = FakeSheet(existing)
        tracker.write_postings(svc, "fake-sheet", PROPERTIES, existing, [new(age=10)], TODAY)
        self.assertEqual([row[0] for row in svc.values], ["Company", "Latest", "Older", "Example Co", "No dates"])
        for original in (older, latest, blank):
            row = next(row for row in svc.values if row[0] == original[0])
            for name in ("Status", "Link", "Notes", "Extra"):
                self.assertEqual(row[HEADERS.index(name)], original[HEADERS.index(name)])
        added = svc.values[3]
        self.assertEqual(added[HEADERS.index("Date Posted")], "")
        self.assertEqual(added[HEADERS.index("Date Found")], (TODAY - tracker.SHEETS_DATE_EPOCH).days)
        self.assertEqual(len(svc.calls), 1)
        self.assertTrue(any("appendCells" in req for req in svc.calls[0]))
        self.assertFalse(any("insertDimension" in req for req in svc.calls[0]))
        self.assertTrue(any("moveDimension" in req for req in svc.calls[0]))
        self.assertFalse(any("sortRange" in req for req in svc.calls[0]))

    def test_no_new_postings_still_sorts_and_preserves_native_date(self):
        day = (TODAY - tracker.SHEETS_DATE_EPOCH).days
        native = existing_row(Company="Native", **{"Date Posted": day, "Status": "Applied"})
        unknown = existing_row(Company="Unknown", **{"Date Posted": "", "Status": "OA"})
        rows = [HEADERS, unknown, native]
        svc = FakeSheet(rows)
        tracker.write_postings(svc, "fake", PROPERTIES, rows, [], TODAY)
        self.assertEqual([row[0] for row in svc.values[1:]], ["Native", "Unknown"])
        self.assertEqual(svc.values[1][HEADERS.index("Date Posted")], day)
        self.assertFalse(any("updateCells" in req for req in svc.calls[0]))

    def test_formatted_blank_dates_never_precede_real_dates(self):
        # Reproduce the real scheduled run: unknown dates at the front and at
        # the end, including ties; new discovered rows get actual Date Found.
        day = (TODAY - tracker.SHEETS_DATE_EPOCH).days
        rows = [HEADERS,
            existing_row(Company="Blank A", **{"Date Found":day, "Status":"Applied", "Extra":"a"}),
            existing_row(Company="Blank B", **{"Date Found":day-1, "Status":"Rejected", "Extra":"b"}),
            existing_row(Company="Older", **{"Date Posted":day-10, "Date Found":day, "Extra":"c"}),
            existing_row(Company="Newer", **{"Date Posted":day-2, "Date Found":day-1, "Extra":"d"}),
            existing_row(Company="Blank C", **{"Date Found":day, "Extra":"e"}),
            existing_row(Company="Unknown", **{"Extra":"f"})]
        svc=FakeSheet(rows)
        tracker.write_postings(svc,"fake",PROPERTIES,rows,[new()],TODAY)
        self.assertEqual([r[0] for r in svc.values[1:]], ["Newer","Older","Blank A","Blank C","Example Co","Blank B","Unknown"])
        for original in rows[1:]:
            self.assertEqual(next(r for r in svc.values if r[0]==original[0]), original)
        self.assertEqual(svc.values[5][HEADERS.index("Date Posted")], "")

    def test_row_move_sort_preserves_stable_ties_randomized(self):
        rng = random.Random(17)
        for n in (1, 2, 5, 50, 850):
            for _ in range(20):
                keys = [(rng.choice((-1, 1, 2, 3, 5)), rng.choice((-1, 2, 4, 5))) for _ in range(n)]
                current = list(range(n))
                for request in tracker.row_move_sort_requests(1, keys):
                    move = request["moveDimension"]
                    source = move["source"]
                    start, end = source["startIndex"] - 1, source["endIndex"] - 1
                    dest = move["destinationIndex"] - 1
                    self.assertLess(dest, start)
                    part = current[start:end]
                    del current[start:end]
                    current[dest:dest] = part
                self.assertEqual(current, sorted(range(n), key=lambda i: keys[i], reverse=True))

    def test_main_entry_uses_archive_and_dedup(self):
        old = existing_row(Company="Example Co", **{"Job ID": ID1, "Link": "https://example.invalid/jobs"})
        active = [HEADERS]
        svc = FakeSheet(active)
        with patch.dict("os.environ", {"SHEET_ID": "fake", "SHEET_TAB": "Sheet1",
                                      "SHEET_ARCHIVE_TAB": "Archive"}), \
             patch.object(tracker, "collect_postings", return_value=[new()]), \
             patch.object(tracker, "get_sheets_service", return_value=svc), \
             patch.object(tracker, "sheet_state", side_effect=[(PROPERTIES, [HEADERS, old]),
                                                               (PROPERTIES, active)]):
            tracker.main()
        self.assertEqual(svc.values, active)
        self.assertEqual(svc.calls, [])


if __name__ == "__main__":
    unittest.main()
