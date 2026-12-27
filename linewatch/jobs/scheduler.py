"""Runs the daily jobs, then sleeps for a day. A cron line would do the same on a real server."""

import time

from psycopg import errors

from linewatch.jobs import daily

if __name__ == "__main__":
    while True:
        try:
            print(daily.run(), flush=True)
            time.sleep(24 * 60 * 60)
        except (errors.UndefinedTable, errors.InvalidSchemaName, errors.AdminShutdown) as error:
            # Before the first seed there are no tables, and a new seed replaces the database.
            print(f"no data yet ({type(error).__name__}), trying again in a minute", flush=True)
            time.sleep(60)
