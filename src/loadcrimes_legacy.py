"""
UCF Crimes: loadcrimes_legacy.py
Written by Ethan Frakes

Fallback loader that uses the original token-based crime log parser, kept for when the
column-position parser in crime_log.py can't read the PDF (for example, if UCFPD changes the
table's header line). Run it by hand in place of loadcrimes.py:

    uv run src/loadcrimes_legacy.py

The parsing below is the pre-rewrite logic, unchanged. It has known faults that crime_log.py
fixes: it splits the INACTIVE disposition into campus "... IN" and disposition "ACTIVE", and it
drops cases whose campus isn't MAIN, UCF or ROSEN (e.g. COLLEGE OF MEDICINE). Storing the
results goes through UCFCrimeLogLoader.update_db, so the database writes are the same
parameterized queries the main loader uses.
"""

import io
import logging
import re
from configparser import ConfigParser
from datetime import datetime

import requests
from pypdf import PdfReader
from pypdf._page import PageObject

import utils
from crime_log import UNSPECIFIED_CAMPUS, CrimeLogEntry
from loadcrimes import CRIME_LOG_URL, UCFCrimeLogLoader
from logging_setup import setup_logging

logger = logging.getLogger("loadcrimes_legacy")

VALID_CAMPUS_NAMES = ["MAIN", "UCF", "ROSEN"]
VALID_DISPOS = ["UNFOUNDED", "EXC", "ARREST", "INACTIVE", "CLOSED", "OPEN", "ACTIVE", "REPORT"]


def is_valid_case_id(case_id_str: str) -> bool:
    '''
    Checks if input string is or is not a case id.
    Used in tokenizer to make sure that delimiter is indeed the disposition and not word in crime title.
    '''
    # CSA case numbers are not zero-padded (2025-CSA1, 2026-CSA220), so accept any digit count.
    id_patterns = [r'^\d{4}-\d{4}$', r'^\d{4}-[A-Za-z]{3}\d+$']
    for pattern in id_patterns:
        if re.match(pattern, case_id_str):
            return True

    return False


# Tokenizes each crime into separate elements of a 2D string array, where each 1st dimension
# element is each crime and each 2nd dimension element is each space/newline delimited string.
def tokenizer(page: PageObject) -> list:
    # Text extracted from page and split between spaces and newlines.
    crime_list = []
    text = page.extract_text()
    rosen_delims = ["HOSPITALITY", "MANAGEMENT"]
    patterns = [fr'(?<=\S)(?:({"|".join(VALID_CAMPUS_NAMES + VALID_DISPOS)}))',
                fr'(?:({"|".join(rosen_delims)}))(?<=\S)']

    text = re.sub(patterns[0], r' \1', text)
    text = re.sub(patterns[1], r'\1 ', text)

    textToken = text.split()
    buffer_list = []

    # For each string in the textToken, if the string is one of the valid delimiters above
    # (end of one crime and beginning of another), buffer list is added to the crime list.
    for elem in textToken:
        if is_valid_case_id(elem):
            crime_list.append(buffer_list)
            buffer_list = []

        buffer_list.append(elem)

    crime_list.append(buffer_list)
    return crime_list


# Parses each crime element by grouping unjoined tokens together that correspond to the same
# dictionary key.
def parser(crime_list: list) -> list:
    INCIDENT_INDEX = 1
    CAMPUS_INDEX = 2
    DISPOSITION_INDEX = 3
    REP_DATE_INDEX = 4
    REP_TIME_INDEX = 5
    START_DATE_INDEX = 6
    START_TIME_INDEX = 7
    END_DATE_INDEX = 8
    END_TIME_INDEX = 9
    ADDRESS_INDEX = 10

    invalid_prelims = ["TRAFFIC", "TRESPASSING", "DRUG", "LAW", "WARRANT"]
    pattern = r'\b(?:' + '|'.join(invalid_prelims) + r')\b'
    crime_list_len = len(crime_list)

    for i in range(crime_list_len):
        try:
            # Group incident title elements together until campus name is reached; or disposition if unspecified campus.
            while crime_list[i][CAMPUS_INDEX] not in VALID_CAMPUS_NAMES and (crime_list[i][CAMPUS_INDEX] not in VALID_DISPOS or re.search(pattern, crime_list[i][INCIDENT_INDEX])):
                crime_list[i][INCIDENT_INDEX] += " " + crime_list[i][INCIDENT_INDEX+1]
                crime_list[i].remove(crime_list[i][INCIDENT_INDEX+1])

            # If the element in campus index contains disposition, then insert unspecified campus at campus index.
            if crime_list[i][CAMPUS_INDEX] in VALID_DISPOS:
                crime_list[i].insert(CAMPUS_INDEX, UNSPECIFIED_CAMPUS)

            # Else, then group campus name elements together until first disposition element is reached.
            else:
                while crime_list[i][DISPOSITION_INDEX] not in VALID_DISPOS:
                    crime_list[i][CAMPUS_INDEX] += " " + crime_list[i][CAMPUS_INDEX+1]
                    crime_list[i].remove(crime_list[i][CAMPUS_INDEX+1])

            # Group disposition elements together until report date is reached (indicated if element at rep date index is a valid date)
            while not utils.is_valid_date(crime_list[i][REP_DATE_INDEX]):
                crime_list[i][DISPOSITION_INDEX] += " " + crime_list[i][DISPOSITION_INDEX+1]
                crime_list[i].remove(crime_list[i][DISPOSITION_INDEX+1])

            # Join all address elements together (everything from address index onwards is address element), then slice list.
            crime_list[i][ADDRESS_INDEX] = ' '.join(crime_list[i][ADDRESS_INDEX:])
            crime_list[i] = crime_list[i][0:ADDRESS_INDEX+1]

            # Group corresponding date and time elements together for report, start, and end datetimes.
            crime_list[i][REP_DATE_INDEX] += " " + crime_list[i][REP_TIME_INDEX]
            crime_list[i][START_DATE_INDEX] += " " + crime_list[i][START_TIME_INDEX]
            crime_list[i][END_DATE_INDEX] += " " + crime_list[i][END_TIME_INDEX]
            del crime_list[i][REP_TIME_INDEX]
            del crime_list[i][START_TIME_INDEX - 1]
            del crime_list[i][END_TIME_INDEX - 2]
        except IndexError:
            logger.warning("Couldn't parse crime log row: %s", crime_list[i])
            continue

    return crime_list


def to_entries(crime_list: list) -> list[CrimeLogEntry]:
    '''
    Turn parsed 8-column rows into CrimeLogEntry objects for UCFCrimeLogLoader.update_db, skipping
    rows that didn't split into 8 columns, have unreadable dates or have no location.
    '''
    entries = []
    for crime in crime_list:
        if not crime:
            continue
        if len(crime) != 8:
            logger.warning("Ignoring a row that didn't parse into 8 columns: %s", crime)
            continue
        case_id, title, campus, disposition, report_dt, start_dt, end_dt, address = crime
        try:
            reported = datetime.strptime(report_dt, "%m/%d/%y %H:%M")
            occurred_start = datetime.strptime(start_dt, "%m/%d/%y %H:%M")
            occurred_end = datetime.strptime(end_dt, "%m/%d/%Y %H:%M")
        except ValueError:
            logger.warning("Skipping %s: unparseable dates %s", case_id, crime[4:7])
            continue
        if not address.strip():
            logger.warning("Skipping %s: no location", case_id)
            continue
        entries.append(CrimeLogEntry(
            case_id=case_id, title=title, campus=campus, disposition=disposition,
            reported=reported, occurred_start=occurred_start, occurred_end=occurred_end,
            address=address,
        ))
    return entries


def parse_pdf(data: bytes) -> list[CrimeLogEntry]:
    '''Parse the crime log PDF's bytes with the legacy tokenizer and parser.'''
    reader = PdfReader(io.BytesIO(data))
    crime_list = []
    for page in reader.pages:
        crime_list += parser(tokenizer(page))
    entries = to_entries(crime_list)
    logger.info("Legacy parser read %d cases from %d pages", len(entries), len(reader.pages))
    return entries


class LegacyCrimeLogLoader(UCFCrimeLogLoader):
    def __call__(self) -> None:
        response = requests.get(CRIME_LOG_URL, timeout=30)
        response.raise_for_status()
        entries = parse_pdf(response.content)
        if not entries:
            raise RuntimeError("The legacy parser found no readable cases in the crime log PDF")
        self.update_db(entries)
        self.backup_crimes()


if __name__ == "__main__":
    setup_logging()
    config = ConfigParser()
    config.read("config.ini")
    LegacyCrimeLogLoader(config)()
