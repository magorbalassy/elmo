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
from dataclasses import dataclass
from typing import List, Optional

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


# --- LDAP (enabled when ELMO_LDAP_URL is set) ---
# ELMO_LDAP_URL            ldaps://ldap.example.com:636
# ELMO_LDAP_BIND_DN        service account DN used to search users/groups (empty: anonymous search)
# ELMO_LDAP_BIND_PASSWORD  service account password
# ELMO_LDAP_USER_BASE      base DN for user search, e.g. ou=people,dc=example,dc=com
# ELMO_LDAP_USER_FILTER    default (uid={username})
# ELMO_LDAP_GROUP_BASE     base DN for group search, default: ELMO_LDAP_USER_BASE
# ELMO_LDAP_GROUP_FILTER   default matches groupOfNames, groupOfUniqueNames and posixGroup:
#                          (|(member={user_dn})(uniqueMember={user_dn})(memberUid={username}))
# ELMO_LDAP_GROUP_NAME_ATTR  default cn
# ELMO_LDAP_ADMIN_GROUPS   semicolon separated group names (cn) or DNs giving the admin role
# ELMO_LDAP_VIEWER_GROUPS  semicolon separated group names (cn) or DNs giving the viewer role
#                          (semicolon because DNs contain commas)
# ELMO_LDAP_CA_CERT        CA bundle file to verify the LDAP server certificate (default: system CAs)
# ELMO_LDAP_VERIFY         "false" disables certificate verification (insecure)
# ELMO_LDAP_TIMEOUT        seconds, default 10

def _list(name: str, sep: str) -> List[str]:
    return [v.strip() for v in os.environ.get(name, "").split(sep) if v.strip()]


@dataclass(frozen=True)
class LDAPSettings:
    url: str
    bind_dn: str
    bind_password: str
    user_base: str
    user_filter: str
    group_base: str
    group_filter: str
    group_name_attr: str
    admin_groups: List[str]
    viewer_groups: List[str]
    ca_cert: str
    verify: bool
    timeout: int


def _ldap_settings() -> Optional[LDAPSettings]:
    url = os.environ.get("ELMO_LDAP_URL", "").strip()
    if not url:
        return None
    if not url.lower().startswith("ldaps://") and not DEV_MODE:
        raise RuntimeError("ELMO_LDAP_URL must use ldaps:// (plain ldap:// only allowed with ELMO_DEV=1)")
    user_base = os.environ.get("ELMO_LDAP_USER_BASE", "").strip()
    if not user_base:
        raise RuntimeError("ELMO_LDAP_USER_BASE is required when ELMO_LDAP_URL is set")
    settings = LDAPSettings(
        url=url,
        bind_dn=os.environ.get("ELMO_LDAP_BIND_DN", ""),
        bind_password=os.environ.get("ELMO_LDAP_BIND_PASSWORD", ""),
        user_base=user_base,
        user_filter=os.environ.get("ELMO_LDAP_USER_FILTER", "(uid={username})"),
        group_base=os.environ.get("ELMO_LDAP_GROUP_BASE", "").strip() or user_base,
        group_filter=os.environ.get(
            "ELMO_LDAP_GROUP_FILTER", "(|(member={user_dn})(uniqueMember={user_dn})(memberUid={username}))"
        ),
        group_name_attr=os.environ.get("ELMO_LDAP_GROUP_NAME_ATTR", "cn"),
        admin_groups=_list("ELMO_LDAP_ADMIN_GROUPS", ";"),
        viewer_groups=_list("ELMO_LDAP_VIEWER_GROUPS", ";"),
        ca_cert=os.environ.get("ELMO_LDAP_CA_CERT", ""),
        verify=os.environ.get("ELMO_LDAP_VERIFY", "true").lower() != "false",
        timeout=int(os.environ.get("ELMO_LDAP_TIMEOUT", "10")),
    )
    if not settings.admin_groups and not settings.viewer_groups:
        logger.warning("LDAP enabled but no ELMO_LDAP_ADMIN_GROUPS / ELMO_LDAP_VIEWER_GROUPS set: no LDAP user can log in")
    if not settings.verify:
        logger.warning("LDAP certificate verification disabled (ELMO_LDAP_VERIFY=false)")
    return settings


LDAP = _ldap_settings()
