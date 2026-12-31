# Tunable settings for fetch_internships.py. This is the file to edit
# when you want to change keywords, filters, sheet columns, or the source list.

RAW_GITHUB = "https://raw.githubusercontent.com"
SOURCES = (
    ("SimplifyJobs", f"{RAW_GITHUB}/SimplifyJobs/Summer2027-Internships/dev/README.md", "simplify"),
    ("SpeedyApply SWE", f"{RAW_GITHUB}/speedyapply/2027-SWE-College-Jobs/main/README.md", "speedy"),
    ("SpeedyApply AI", f"{RAW_GITHUB}/speedyapply/2027-AI-College-Jobs/main/README.md", "speedy"),
    ("Vansh", f"{RAW_GITHUB}/vanshb03/Summer2027-Internships/dev/README.md", "vansh"),
)

# Section headers as they appear verbatim in the README. If SimplifyJobs
# renames a section, update the string on the right to match.
SECTION_HEADERS = [
    ("Software Engineering", "## \U0001F4BB Software Engineering Internship Roles"),
    ("Product Management", "## \U0001F4F1 Product Management Internship Roles"),
    ("Data Science, AI & ML", "## \U0001F916 Data Science, AI & Machine Learning Internship Roles"),
    ("Quant Finance", "## \U0001F4C8 Quantitative Finance Internship Roles"),
    ("Hardware Engineering", "## \U0001F527 Hardware Engineering Internship Roles"),
]

# Keywords matched case-insensitively against "Company + Role" text.
# This is the main dial for how broad/narrow your matches are.
KEYWORDS = [
    "software engineering", "software engineer",
    "software development",  "software development engineer",
    "backend", "full stack", "frontend",
    "robot", "robotics", "manipulation", "autonom", "embodied",
    "machine learning", " ml ", "ml intern", "artificial intelligence",
    " ai ", "ai/ml", "deep learning", "reinforcement learning",
    "computer vision", "nlp", "natural language", "perception",
    "self-driving", "autonomous vehicle", "vla", "llm",
    "large language model", "distributed systems", "cuda", "gpu inference",
]

# Drop roles whose title contains any of these (case-insensitive).
# "embedded" covers embedded system / software / engineer / firmware.
EXCLUDE_ROLE_KEYWORDS = [
    "embedded",
    "firmware",
    "hardware",
]

# Drop co-op / coop titles, including "Intern/Co-op". Matched as a whole
# term on the role only, so company names like PricewaterhouseCoopers stay.
EXCLUDE_COOP = True

# Drop every posting from these companies (matched as a whole word on the
# company name). RTX and AMD require U.S. citizenship even when the README
# row is not tagged 🇺🇸.
EXCLUDE_COMPANIES = [
    "RTX",
    "AMD",
    "Northrop Grumman",
    "ITT",
]

# Drop postings located in these places. Matched as a whole word on the
# location ("London, UK", "Toronto, ON, Canada", "Remote in UK").
# A posting that also lists a US location is kept.
EXCLUDE_LOCATIONS = [
    "UK",
    "Canada",
]

# Only keep postings at most this many days old (based on the README's "Age"
# column: "0d", "3d", "1mo", ...). Set to None to disable age filtering.
# Keep this reasonably small once the sheet is populated -- it just limits
# how far back a fresh run looks, not how often the script runs.
MAX_AGE_DAYS = 2

# Column layout written to the sheet. If you already have a header row with
# different column names, either rename your header row to match this, or
# edit this list to match your header row.
SHEET_HEADERS = [
    "Company", "Role / Title", "Date Applied", "Status", "Job ID",
    "Link", "OA", "Interview Stage", "Referral", "Location", "Notes",
    "Date Posted", "Source", "Date Found",
]

DEFAULT_STATUS = "\u5f85\u6295\u9012"  # "To apply" -- change to English if you prefer

FIRE_EMOJI = "🔥"
NO_SPONSORSHIP_EMOJI = "🛂"
CLOSED_EMOJI = "🔒"
ADVANCED_DEGREE_EMOJI = "🎓"
US_CITIZEN_EMOJI = "\U0001F1FA\U0001F1F8"  # 🇺🇸 Requires U.S. Citizenship
SAME_COMPANY_MARK = "\u21b3"         # ↳
