import logging
import sys
from configparser import ConfigParser
from datetime import date, datetime, timedelta

import pandas as pd
from sqlalchemy import text

import utils
from clients.meta import MetaClient, MetaError
from clients.telegram import TelegramClient, TelegramError
from clients.x import XClient, XCredentials, XError
from image import generate_image
from logging_setup import setup_logging

logger = logging.getLogger("notify_case")

# Failures these clients report on purpose; anything else gets a traceback.
EXPECTED_ERRORS = (MetaError, TelegramError, XError, ValueError, OSError)


def _log_failure(platform, case_id, error):
    if isinstance(error, EXPECTED_ERRORS):
        logger.error("Case %s not posted to %s: %s", case_id, platform, error)
    else:
        logger.exception("Case %s not posted to %s: unexpected %s", case_id, platform, type(error).__name__)


def notify_crime(crime, main_config) -> bool:
    """Post one case to every enabled platform. Returns whether all of them succeeded."""
    case_id = crime["case_id"]
    # Reformat dates and times
    report_date_time = datetime.strptime(crime["report_dt"], "%Y-%m-%dT%H:%M:%SZ").strftime('%m/%d/%y %I:%M %p')
    start_date_time = datetime.strptime(crime["start_dt"], "%Y-%m-%dT%H:%M:%SZ").strftime('%m/%d/%y %I:%M %p')
    end_date_time = datetime.strptime(crime["end_dt"], "%Y-%m-%dT%H:%M:%SZ").strftime('%m/%d/%y %I:%M %p')

    # Get the emojis from the formatted title
    # This should already have stradj.crime_title_format applied to it
    crime_emojis = utils.get_emojis(crime['title'])

    # Append the emojis to the title (includes space already)
    crime_title = crime['title'] + crime_emojis

    # Compose message
    message = f"{crime_title} \n" \
              f"Occurred at {utils.titlize(crime['campus'])}, {crime['place']} \n" \
              f"Case: {crime['case_id']} \n" \
              f"Reported on {report_date_time} \n" \
              f"Between {start_date_time} - {end_date_time} \n" \
              f"Status: {crime['disposition'].title()}" 

    logger.info("Posting case %s: %s", case_id, crime["title"])
    logger.debug("Caption for case %s:\n%s", case_id, message)
    succeeded = True

    # Create the image
    generate_image(crime)
    # Post to socials
    photo_name = "caseout.png"
    if main_config.getboolean("META", "ENABLE", fallback=False):
        try:
            with MetaClient(main_config.get("META", "ACCESS_TOKEN")) as meta:
                post = meta.publish_photo(main_config.get("META", "FB_PAGE_ID"),
                                          main_config.get("META", "IG_USER_ID"), photo_name, message)
            logger.info("Case %s posted to Facebook (%s) and Instagram (%s)",
                        case_id, post.facebook_photo_id, post.instagram_media_id)
        except Exception as e:
            _log_failure("Meta", case_id, e)
            succeeded = False

    if main_config.getboolean("TELEGRAM", "ENABLE", fallback=False):
        try:
            with TelegramClient(main_config.get("TELEGRAM", "BOT_TOKEN")) as telegram:
                telegram.send_photo(main_config.get("TELEGRAM", "ROOM_ID"), photo_name, caption=message)
            logger.info("Case %s posted to Telegram", case_id)
        except Exception as e:
            _log_failure("Telegram", case_id, e)
            succeeded = False

    if main_config.getboolean("X", "ENABLE", fallback=False):
        try:
            credentials = XCredentials(main_config.get("X", "CONSUMER_KEY"),
                                       main_config.get("X", "CONSUMER_SECRET"),
                                       main_config.get("X", "ACCESS_TOKEN"),
                                       main_config.get("X", "ACCESS_TOKEN_SECRET"))
            with XClient(credentials) as x:
                post_id = x.post(message, images=[(photo_name, f"Map image over {crime['place']}")])
            logger.info("Case %s posted to X (%s)", case_id, post_id)
        except Exception as e:
            _log_failure("X", case_id, e)
            succeeded = False

    return succeeded

def main() -> int:
    main_config = ConfigParser()
    main_config.read('config.ini')

    engine = utils.setup_db(main_config)
    yesterday = date.today() - timedelta(days=1)

    query = text("SELECT * FROM crimes WHERE report_dt::date = :day ORDER BY report_dt, case_id")
    query_matches = pd.read_sql_query(query, engine, params={"day": yesterday})
    logger.info("%d cases reported on %s", len(query_matches), yesterday.isoformat())

    failures = 0
    for _, crime in query_matches.iterrows():
        try:
            if not notify_crime(crime, main_config):
                failures += 1
        except Exception:
            logger.exception("Case %s could not be prepared", crime["case_id"])
            failures += 1

    if failures:
        logger.error("%d of %d cases were not posted everywhere", failures, len(query_matches))
    return 1 if failures else 0


if __name__ == "__main__":
    setup_logging()
    sys.exit(main())
            