from pathlib import Path

HOME = Path("/var/lib/dafeiyu")
CONFIG = HOME / "config.json"
STATE = HOME / "state.json"
ASTRBOT_DATA = Path("/var/lib/astrbot/data")
ASTRBOT_DB = ASTRBOT_DATA / "data_v4.db"
ASTRBOT_CONFIG = ASTRBOT_DATA / "cmd_config.json"
ASTRBOT_TEMP = ASTRBOT_DATA / "temp"
