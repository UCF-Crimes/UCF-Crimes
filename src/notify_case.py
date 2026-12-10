from configparser import ConfigParser
from clients.meta import MetaClient
from datetime import date, datetime, timedelta
from clients.telegram import TelegramClient
import utils
from image import generate_image
import pandas as pd
from clients.x import XClient, XCredentials

def notify_crime(crime, main_config):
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

    print(message)
    
    # Create the image
    generate_image(crime)
    # Post to socials
    photo_name = "caseout.png"
    if main_config.getboolean("META", "ENABLE", fallback=False):
        try:
            with MetaClient(main_config.get("META", "ACCESS_TOKEN")) as meta:
                post = meta.publish_photo(main_config.get("META", "FB_PAGE_ID"),
                                          main_config.get("META", "IG_USER_ID"), photo_name, message)
            print("Posted to Facebook:", post.facebook_photo_id, "and Instagram:", post.instagram_media_id)
        except Exception as e:
            print(f"[Meta] Not posted: {e}")

    if main_config.getboolean("TELEGRAM", "ENABLE", fallback=False):
        try:
            with TelegramClient(main_config.get("TELEGRAM", "BOT_TOKEN")) as telegram:
                telegram.send_photo(main_config.get("TELEGRAM", "ROOM_ID"), photo_name, caption=message)
            print("Telegram message sent.")
        except Exception as e:
            print(f"[Telegram] Not sent: {type(e).__name__}: {e}")

    if main_config.getboolean("X", "ENABLE", fallback=False):
        try:
            credentials = XCredentials(main_config.get("X", "CONSUMER_KEY"),
                                       main_config.get("X", "CONSUMER_SECRET"),
                                       main_config.get("X", "ACCESS_TOKEN"),
                                       main_config.get("X", "ACCESS_TOKEN_SECRET"))
            with XClient(credentials) as x:
                post_id = x.post(message, images=[(photo_name, f"Map image over {crime['place']}")])
            print("Posted to X:", post_id)
        except Exception as e:
            print(f"[X] Not posted: {type(e).__name__}: {e}")

    return None

if __name__ == "__main__":
    # Read the config
    main_config = ConfigParser()
    main_config.read('config.ini')

    engine = utils.setup_db(main_config)
    yesterday = (date.today() - timedelta(days=1)).strftime("%m/%d/%y")

    query = f"SELECT * FROM crimes WHERE report_dt::date = '{yesterday}';"
    query_matches = pd.read_sql_query(query, engine)
    for index, crime in query_matches.iterrows():
        try:
            notify_crime(crime, main_config)
        except Exception as e:
            print(e)
            