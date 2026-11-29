"""The task file and notification signal are the only files shared with the SSH user."""

import datetime as dt
import fcntl
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo

QUEUE = Path("/var/lib/dafeiyu-queue")
PC_TASKS = QUEUE / "pc_tasks.json"
REPORT_REQUEST = QUEUE / "report.request"


def read_tasks():
    with PC_TASKS.open(encoding="utf-8") as queue:
        fcntl.flock(queue, fcntl.LOCK_SH)
        return json.load(queue)


def edit_tasks(update):
    with PC_TASKS.open("r+", encoding="utf-8") as queue:
        fcntl.flock(queue, fcntl.LOCK_EX)
        tasks = json.load(queue)
        result = update(tasks)
        data = json.dumps(tasks, ensure_ascii=False, indent=1)
        queue.seek(0)
        queue.write(data)
        queue.truncate()
        queue.flush()
        os.fsync(queue.fileno())
        return result


def now_berlin():
    return dt.datetime.now(ZoneInfo("Europe/Berlin")).strftime("%Y-%m-%d %H:%M")
