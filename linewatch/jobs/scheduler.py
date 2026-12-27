"""Runs the daily jobs, then sleeps for a day. A cron line would do the same on a real server."""

import time

from linewatch.jobs import daily

if __name__ == "__main__":
    while True:
        print(daily.run(), flush=True)
        time.sleep(24 * 60 * 60)
