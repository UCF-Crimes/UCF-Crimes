"""Parser for the UCF Police Department Daily Crime Log PDF.

The log is a table: Case #, Incident Type, Campus, Disposition, Reported Date & Time,
Occurred Between Dates & Times, Location. Long values wrap onto extra lines inside their
column. pypdf's layout mode keeps every value at its column's horizontal position, so each
row is rebuilt by column position (read from each page's header line) instead of by
guessing where one field's words end and the next one's begin.
"""

from __future__ import annotations

import io
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime

from pypdf import PdfReader

logger = logging.getLogger(__name__)

# Column header text, in page order, and the field each one fills.
COLUMNS = (
    ("Case #", "case_id"),
    ("Incident Type", "title"),
    ("Campus", "campus"),
    ("Disposition", "disposition"),
    ("& Time", "reported"),
    ("Dates & Times", "occurred"),
    ("Location", "address"),
)

CASE_ID = re.compile(r"^\d{4}-(?:\d{4}|[A-Z]{3}\d+)$")
# Values are separated by at least two spaces in layout text; one space is inside a value.
CHUNK = re.compile(r"\S+(?: \S+)*")
REPORTED = re.compile(r"^(\d{2}/\d{2}/\d{2}) (\d{1,2}:\d{2})$")
OCCURRED = re.compile(r"^(\d{2}/\d{2}/\d{2}) (\d{1,2}:\d{2})\s+(\d{2}/\d{2}/\d{4}) (\d{1,2}:\d{2})$")
# How far left of its header a value may start and still belong to that column.
COLUMN_SLACK = 3
UNSPECIFIED_CAMPUS = "UNSPECIFIED CAMPUS"


class CrimeLogError(ValueError):
    """The PDF doesn't have the expected table layout."""


@dataclass(frozen=True)
class CrimeLogEntry:
    case_id: str
    title: str
    campus: str
    disposition: str
    reported: datetime
    occurred_start: datetime
    occurred_end: datetime
    address: str


@dataclass
class _Row:
    page: int
    cells: dict[str, list[str]] = field(default_factory=lambda: {name: [] for _, name in COLUMNS})

    def text(self, name: str) -> str:
        return " ".join(self.cells[name]).strip()


def _column_starts(header_line: str) -> list[tuple[int, str]]:
    starts = []
    for heading, name in COLUMNS:
        index = header_line.find(heading)
        if index < 0:
            raise CrimeLogError(f"Column {heading!r} missing from header line: {header_line.strip()!r}")
        starts.append((index, name))
    if [s for s, _ in starts] != sorted(s for s, _ in starts):
        raise CrimeLogError(f"Columns out of order in header line: {header_line.strip()!r}")
    return starts


def _column_for(position: int, starts: list[tuple[int, str]]) -> str:
    column = starts[0][1]
    for start, name in starts:
        if position + COLUMN_SLACK >= start:
            column = name
    return column


def _rows(pages: list[str]) -> list[_Row]:
    rows: list[_Row] = []
    for page_number, text in enumerate(pages, 1):
        starts = None
        for line in text.splitlines():
            if starts is None:
                if line.lstrip().startswith("Case #"):
                    starts = _column_starts(line)
                continue
            if not line.strip():
                continue
            chunks = [(m.start(), m.group()) for m in CHUNK.finditer(line)]
            first_column = _column_for(chunks[0][0], starts)
            if first_column == "case_id":
                if not CASE_ID.match(chunks[0][1]):
                    logger.warning("Page %d: unexpected text in the Case # column: %r", page_number, line.strip())
                    continue
                rows.append(_Row(page_number))
            elif not rows:
                logger.warning("Page %d: text before the first case: %r", page_number, line.strip())
                continue
            # A line without a case number continues the row above it (wrapped values),
            # including the last row of the previous page.
            for position, value in chunks:
                rows[-1].cells[_column_for(position, starts)].append(value)
        if starts is None and text.strip():
            raise CrimeLogError(f"Page {page_number} has no column header line")
    return rows


def _entry(row: _Row) -> CrimeLogEntry:
    case_id = row.text("case_id")
    reported = REPORTED.match(row.text("reported"))
    occurred = OCCURRED.match(row.text("occurred"))
    if not reported or not occurred:
        raise ValueError(f"unreadable dates: reported {row.text('reported')!r}, occurred {row.text('occurred')!r}")
    # The loader geocodes and names the place from the location, and can't do either without one.
    if not row.text("address"):
        raise ValueError("no location")
    return CrimeLogEntry(
        case_id=case_id,
        title=row.text("title"),
        campus=row.text("campus") or UNSPECIFIED_CAMPUS,
        disposition=row.text("disposition"),
        reported=datetime.strptime(" ".join(reported.groups()), "%m/%d/%y %H:%M"),
        occurred_start=datetime.strptime(" ".join(occurred.groups()[:2]), "%m/%d/%y %H:%M"),
        occurred_end=datetime.strptime(" ".join(occurred.groups()[2:]), "%m/%d/%Y %H:%M"),
        address=row.text("address"),
    )


def parse_pages(pages: list[str]) -> list[CrimeLogEntry]:
    """Parse the layout-mode text of each page. Rows that can't be read are logged and skipped."""
    entries = []
    for row in _rows(pages):
        try:
            entry = _entry(row)
        except ValueError as error:
            logger.warning("Skipping case %s on page %d: %s", row.text("case_id"), row.page, error)
            continue
        for name in ("title", "disposition"):
            if not getattr(entry, name):
                logger.warning("Case %s on page %d has no %s", entry.case_id, row.page, name)
        entries.append(entry)
    return entries


def parse_pdf(data: bytes) -> list[CrimeLogEntry]:
    """Parse the crime log PDF's bytes."""
    reader = PdfReader(io.BytesIO(data))
    pages = [page.extract_text(extraction_mode="layout") for page in reader.pages]
    entries = parse_pages(pages)
    logger.info("Parsed %d cases from %d pages", len(entries), len(pages))
    return entries
