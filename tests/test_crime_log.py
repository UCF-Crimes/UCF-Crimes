from datetime import datetime

import pytest

from crime_log import CrimeLogError, parse_pages

HEADER = (
    "                                     UCF Police Department\n"
    "                                        Daily Crime Log                         Page:   1/2\n"
    "Date Range: 10/10/2026 to 12/09/2026                                 Print Date:     12/9/2026 0:01\n"
    "Filter Criteria:\n"
    "                                                                                          Reported Date           Occured Between\n"
    "Case #         Incident Type                    Campus               Disposition          & Time                  Dates & Times                          Location\n"
)


def row(case, title, campus, dispo, reported="", occurred="", location=""):
    return f"{case:<15}{title:<33}{campus:<21}{dispo:<21}{reported:<24}{occurred:<39}{location}".rstrip()


def test_simple_row():
    page = HEADER + row("2026-2585", "DRUG LAW VIOLATION", "MAIN CAMPUS", "CLOSED", "10/13/26 10:09",
                        "10/13/26 09:05  10/13/2026 09:05", "12852 GEMINI BLVD")
    [entry] = parse_pages([page])
    assert entry.case_id == "2026-2585"
    assert entry.title == "DRUG LAW VIOLATION"
    assert entry.campus == "MAIN CAMPUS"
    assert entry.disposition == "CLOSED"
    assert entry.reported == datetime(2026, 10, 13, 10, 9)
    assert entry.occurred_start == datetime(2026, 10, 13, 9, 5)
    assert entry.occurred_end == datetime(2026, 10, 13, 9, 5)
    assert entry.address == "12852 GEMINI BLVD"


def test_wrapped_values_and_words_the_old_parser_split_on():
    page = HEADER + "\n".join([
        # INACTIVE used to be split into campus "... IN" + disposition "ACTIVE".
        row("2026-2653", "MV THEFT (ELECTRIC", "UCF DOWNTOWN", "INACTIVE", "10/18/26 11:29",
            "10/17/26 22:30  10/18/2026 03:09", "601 W LIVINGSTON ST W"),
        row("", "SCOOTER)", "", ""),
        "",
        # Campus names outside MAIN/UCF/ROSEN were merged into the title.
        row("2026-3049", "ASSAULT ON LAW", "COLLEGE OF", "ARREST - ADULT", "11/30/26 01:08",
            "11/28/26 12:55  11/28/2026 06:26", "6700 LAKE NONA BLVD"),
        row("", "ENFORCEMENT OFFICER", "MEDICINE", ""),
        # "(NOT UCF ...)" in a title was taken for the campus.
        row("2026-2067", "EXCESSIVE SPEED (NOT", "MAIN CAMPUS", "CLOSED", "08/01/26 10:00",
            "08/01/26 09:00  08/01/2026 09:30", "ALAFAYA TRL"),
        row("", "UCF JURISDICTION)", "", ""),
        # ARREST inside a title was taken for the disposition.
        row("2026-1001", "WEAPON ARREST", "MAIN CAMPUS", "ARREST - ADULT", "04/01/26 10:00",
            "04/01/26 09:00  04/01/2026 09:30", "4000 CENTRAL FLORIDA BLVD"),
        row("2026-CSA220", "LIQUOR LAW REFERRAL X 2", "", "REPORT", "12/08/26 00:00",
            "12/08/26 14:04  12/08/2026 14:04", "4274 PLAZA DR W"),
    ])
    entries = {e.case_id: e for e in parse_pages([page])}
    assert (entries["2026-2653"].title, entries["2026-2653"].campus, entries["2026-2653"].disposition) == (
        "MV THEFT (ELECTRIC SCOOTER)", "UCF DOWNTOWN", "INACTIVE")
    assert (entries["2026-3049"].title, entries["2026-3049"].campus) == (
        "ASSAULT ON LAW ENFORCEMENT OFFICER", "COLLEGE OF MEDICINE")
    assert (entries["2026-2067"].title, entries["2026-2067"].campus) == (
        "EXCESSIVE SPEED (NOT UCF JURISDICTION)", "MAIN CAMPUS")
    assert (entries["2026-1001"].title, entries["2026-1001"].disposition) == ("WEAPON ARREST", "ARREST - ADULT")
    assert entries["2026-CSA220"].campus == "UNSPECIFIED CAMPUS"


def test_row_continues_onto_next_page_and_headers_are_skipped():
    page1 = HEADER + row("2026-2779", "RESISTING OFFICER W/O", "MAIN CAMPUS", "ARREST - ADULT", "10/28/26 00:05",
                         "10/28/26 00:05  10/28/2026 00:05", "ALAFAYA TRL. AND SCIENCE DR")
    page2 = HEADER.replace("1/2", "2/2") + row("", "VIOLENCE", "", "") + "\n" + row(
        "2026-2780", "DRUG ARREST", "MAIN CAMPUS", "ARREST - ADULT", "10/28/26 01:50",
        "10/28/26 01:33  10/28/2026 01:50", "2661 COLLEGE KNIGHT CT")
    entries = parse_pages([page1, page2])
    assert [e.case_id for e in entries] == ["2026-2779", "2026-2780"]
    assert entries[0].title == "RESISTING OFFICER W/O VIOLENCE"


def test_header_columns_shifted_per_page():
    shifted = HEADER.replace("Case #         ", "Case #        ")
    line = row("2026-2719", "FLEEING ELUDING POLICE", "MAIN CAMPUS", "ARREST - ADULT", "10/24/26 06:19",
               "10/23/26 11:11  10/23/2026 11:24", "CHALLENGER PKWY / INGENUITY DR")
    [entry] = parse_pages([shifted + line[:14] + line[15:]])
    assert (entry.title, entry.campus, entry.address) == (
        "FLEEING ELUDING POLICE", "MAIN CAMPUS", "CHALLENGER PKWY / INGENUITY DR")


def test_unreadable_dates_skip_only_that_row(caplog):
    page = HEADER + "\n".join([
        row("2026-0001", "BATTERY", "MAIN CAMPUS", "OPEN", "13/45/26 99:99", "10/01/26 00:00  10/01/2026 00:00", "X"),
        row("2026-0002", "BATTERY", "MAIN CAMPUS", "OPEN", "10/01/26 01:00", "10/01/26 00:00  10/01/2026 00:00", "Y"),
    ])
    entries = parse_pages([page])
    assert [e.case_id for e in entries] == ["2026-0002"]
    assert "2026-0001" in caplog.text


def test_blank_location_skips_only_that_row(caplog):
    page = HEADER + "\n".join([
        row("2026-0003", "BATTERY", "MAIN CAMPUS", "OPEN", "10/01/26 01:00", "10/01/26 00:00  10/01/2026 00:00"),
        row("2026-0004", "BATTERY", "MAIN CAMPUS", "OPEN", "10/01/26 01:00", "10/01/26 00:00  10/01/2026 00:00", "Z"),
    ])
    entries = parse_pages([page])
    assert [e.case_id for e in entries] == ["2026-0004"]
    assert "2026-0003" in caplog.text and "no location" in caplog.text


def test_page_without_header_is_an_error():
    with pytest.raises(CrimeLogError):
        parse_pages(["some text that is not the crime log"])
