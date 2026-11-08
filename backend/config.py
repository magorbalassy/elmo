# Application settings from environment variables.
#
# ELMO_SECRET_KEY    required (unless ELMO_DEV=1): encrypts stored cluster credentials. Keep it stable,
#                    changing it makes the stored credentials unreadable.
# ELMO_DEV           "1" for development: allows starting without ELMO_SECRET_KEY (insecure dev key).
# ELMO_CORS_ORIGINS  comma separated origins allowed for cross-origin calls. Default: none, because the UI
#                    is served by the backend (production) or through the dev server proxy (development).
# ELMO_DB_PATH       SQLite database file (see database.py).

import logging
import os

logger = logging.getLogger(__name__)

DEV_MODE = os.environ.get("ELMO_DEV") == "1"

_DEV_SECRET_KEY = "elmo-dev-insecure-key"

SECRET_KEY = os.environ.get("ELMO_SECRET_KEY", "")
if not SECRET_KEY:
    if not DEV_MODE:
        raise RuntimeError(
            "ELMO_SECRET_KEY is not set. Set it to a long random value (e.g. `openssl rand -base64 32`), "
            "or set ELMO_DEV=1 for development."
        )
    logger.warning("ELMO_SECRET_KEY not set, using an insecure development key (ELMO_DEV=1)")
    SECRET_KEY = _DEV_SECRET_KEY

CORS_ORIGINS = [o.strip() for o in os.environ.get("ELMO_CORS_ORIGINS", "").split(",") if o.strip()]

# Password rules for local users (bcrypt uses at most 72 bytes)
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_BYTES = 72
