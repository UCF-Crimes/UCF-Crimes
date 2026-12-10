"""
UCF Crimes: loadcrimes.py
Written by Ethan Frakes

Downloads the UCF Police Department Daily Crime Log, upserts every case into the crimes
table, and writes a CSV backup of the table.
"""

import logging
from configparser import ConfigParser
from datetime import date, datetime, timedelta

import pandas as pd
import requests
from sqlalchemy import text

import utils
from crime_log import CrimeLogEntry, parse_pdf
from logging_setup import setup_logging

logger = logging.getLogger("loadcrimes")

CRIME_LOG_URL = "https://police.ucf.edu/wp-content/uploads/clery/ALL%20DAILY%20crime%20log.pdf"
DB_DATETIME = "%Y-%m-%dT%H:%M:%SZ"


class UCFCrimeLogLoader:
    def __init__(self, config: ConfigParser):
        self.engine = utils.setup_db(config)
        self.GMAPS_API_KEY = config.get("DISCORD", "GMAPS_API_KEY")

    def update_db(self, entries: list[CrimeLogEntry]) -> None:
        """Insert new cases (geocoded) and refresh existing ones."""
        inserted = updated = 0
        latest_plausible = datetime.now() + timedelta(days=1)
        # The context manager rolls back and returns the connection to the pool even if an
        # exception (e.g. from geocoding or a failed statement) escapes the loop.
        with self.engine.connect() as connection:
            for entry in entries:
                for label, value in (("reported", entry.reported), ("start", entry.occurred_start), ("end", entry.occurred_end)):
                    if value > latest_plausible:
                        logger.warning("Case %s has a %s date in the future (%s); stored as printed", entry.case_id, label, value)

                params = {
                    "case_id": entry.case_id,
                    "title": entry.title,
                    "campus": entry.campus,
                    "disposition": entry.disposition,
                    "address": entry.address,
                    "report_dt": entry.reported.strftime(DB_DATETIME),
                    "start_dt": entry.occurred_start.strftime(DB_DATETIME),
                    "end_dt": entry.occurred_end.strftime(DB_DATETIME),
                }
                existing = connection.execute(
                    text("SELECT lat, lng FROM crimes WHERE case_id = :case_id"), params
                ).mappings().first()

                if existing is None:
                    # Lat/lng and place name are only generated when a case is first seen.
                    lat, lng = utils.google_geocoder(f"{entry.address}, ORLANDO, FL", self.GMAPS_API_KEY)
                    place = utils.address_to_place(entry.address, lat, lng, self.GMAPS_API_KEY)
                    connection.execute(text("""
                        INSERT INTO crimes (case_id, disposition, title, campus, address, place, lat, lng,
                                            report_dt, start_dt, end_dt)
                        VALUES (:case_id, :disposition, :title, :campus, :address, :place, :lat, :lng,
                                :report_dt, :start_dt, :end_dt)
                    """), {**params, "place": place, "lat": lat, "lng": lng})
                    inserted += 1
                    logger.info("New case %s: %s at %s", entry.case_id, entry.title, place)
                else:
                    connection.execute(text("""
                        UPDATE crimes
                        SET title = :title, campus = :campus, disposition = :disposition, address = :address,
                            report_dt = :report_dt, start_dt = :start_dt, end_dt = :end_dt
                        WHERE case_id = :case_id
                    """), params)
                    # If geocoding failed when this case was first inserted (e.g. a request timeout),
                    # its lat/lng are NULL. Try again so the row doesn't stay without a location.
                    if existing["lat"] is None or existing["lng"] is None:
                        lat, lng = utils.google_geocoder(f"{entry.address}, ORLANDO, FL", self.GMAPS_API_KEY)
                        if lat and lng:
                            connection.execute(
                                text("UPDATE crimes SET lat = :lat, lng = :lng WHERE case_id = :case_id"),
                                {"lat": lat, "lng": lng, "case_id": entry.case_id},
                            )
                            logger.info("Backfilled coordinates for %s", entry.case_id)
                    updated += 1
                connection.commit()

        logger.info("Crime database updated: %d new, %d updated", inserted, updated)

    def backup_crimes(self) -> None:
        """Copy the crimes table to backups/crimes-<date>.csv."""
        crimes_df = pd.read_sql_table("crimes", self.engine)
        backup_csv_name = f"crimes-{date.today().strftime('%m-%d-%Y')}.csv"
        crimes_df.to_csv(f"./backups/{backup_csv_name}")
        logger.info("Backed up %d crimes to backups/%s", len(crimes_df), backup_csv_name)

    def __call__(self) -> None:
        response = requests.get(CRIME_LOG_URL, timeout=30)
        response.raise_for_status()
        entries = parse_pdf(response.content)
        if not entries:
            raise RuntimeError("The crime log PDF had no readable cases")
        self.update_db(entries)
        self.backup_crimes()


if __name__ == "__main__":
    setup_logging()
    config = ConfigParser()
    config.read("config.ini")
    UCFCrimeLogLoader(config)()
