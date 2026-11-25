# LDAP settings: edited in Settings > LDAP (SQLite, bind password encrypted), ELMO_LDAP_* environment variables win
# field by field (an empty variable counts as not set). LDAP is on when ELMO_LDAP_URL is set, or when it is
# switched on in the page. Saving applies at once (new logins use the new settings).
#
# ELMO_LDAP_URL            ldaps://ldap.example.com:636
# ELMO_LDAP_BIND_DN        service account DN used to search users/groups (empty: anonymous search)
# ELMO_LDAP_BIND_PASSWORD  service account password
# ELMO_LDAP_USER_BASE      base DN for user search, e.g. ou=people,dc=example,dc=com
# ELMO_LDAP_USER_FILTER    default (uid={username})
# ELMO_LDAP_GROUP_BASE     base DN for group search, default: the user base
# ELMO_LDAP_GROUP_FILTER   default matches groupOfNames, groupOfUniqueNames and posixGroup:
#                          (|(member={user_dn})(uniqueMember={user_dn})(memberUid={username}))
# ELMO_LDAP_GROUP_NAME_ATTR  default cn
# ELMO_LDAP_ADMIN_GROUPS   semicolon separated group names (cn) or DNs giving the admin role
# ELMO_LDAP_VIEWER_GROUPS  semicolon separated group names (cn) or DNs giving the viewer role
#                          (semicolon because DNs contain commas)
# ELMO_LDAP_CA_CERT        CA bundle file to verify the LDAP server certificate (default: system CAs);
#                          in the page the CA is pasted as PEM instead
# ELMO_LDAP_VERIFY         "false" disables certificate verification (insecure)
# ELMO_LDAP_TIMEOUT        seconds, default 10

import json
import logging
import os
import threading
from typing import Any, Dict, Optional, Tuple

from config import DEV_MODE, LDAPSettings
from crypto import decrypt, encrypt
from database import connect
from ldap import LDAPAuthenticator
from models import LdapSettingsRequest

logger = logging.getLogger(__name__)

ENV = {
    "url": "ELMO_LDAP_URL",
    "bind_dn": "ELMO_LDAP_BIND_DN",
    "bind_password": "ELMO_LDAP_BIND_PASSWORD",
    "user_base": "ELMO_LDAP_USER_BASE",
    "user_filter": "ELMO_LDAP_USER_FILTER",
    "group_base": "ELMO_LDAP_GROUP_BASE",
    "group_filter": "ELMO_LDAP_GROUP_FILTER",
    "group_name_attr": "ELMO_LDAP_GROUP_NAME_ATTR",
    "admin_groups": "ELMO_LDAP_ADMIN_GROUPS",
    "viewer_groups": "ELMO_LDAP_VIEWER_GROUPS",
    "ca_cert": "ELMO_LDAP_CA_CERT",
    "verify": "ELMO_LDAP_VERIFY",
    "timeout": "ELMO_LDAP_TIMEOUT",
}
LISTS = ("admin_groups", "viewer_groups")
DEFAULTS = {
    "user_filter": "(uid={username})",
    "group_filter": "(|(member={user_dn})(uniqueMember={user_dn})(memberUid={username}))",
    "group_name_attr": "cn",
    "timeout": 10,
}
# Stored values (also the shape of the page form), empty = default
EMPTY: Dict[str, Any] = {
    "enabled": False, "url": "", "bind_dn": "", "bind_password": "", "user_base": "", "user_filter": "",
    "group_base": "", "group_filter": "", "group_name_attr": "", "admin_groups": [], "viewer_groups": [],
    "ca_cert": "", "verify": True, "timeout": 10,
}


def env_values() -> Dict[str, Any]:
    """Fields set by environment variables (non-empty ones), parsed. Raises ValueError for a bad timeout."""
    values: Dict[str, Any] = {}
    for key, name in ENV.items():
        raw = os.environ.get(name, "").strip()
        if not raw:
            continue
        if key in LISTS:
            values[key] = [v.strip() for v in raw.split(";") if v.strip()]
        elif key == "verify":
            values[key] = raw.lower() != "false"
        elif key == "timeout":
            try:
                values[key] = int(raw)
            except ValueError:
                raise ValueError(f"{name} must be a number of seconds") from None
        else:
            values[key] = os.environ.get(name, "") if key == "bind_password" else raw
    return values


def _check_filter(label: str, value: str) -> None:
    try:
        value.format(username="u", user_dn="dn")
    except (KeyError, IndexError, ValueError) as e:
        raise ValueError(f"{label}: only {{username}} and {{user_dn}} can be used ({e!r})") from None


def effective(stored: Dict[str, Any], env: Dict[str, Any], force: bool = False) -> Optional[LDAPSettings]:
    """Settings in use: stored values, the environment on top, defaults filled in. None when LDAP is off
    (force: build them anyway, for the test buttons). Raises ValueError when they are not usable."""
    if not (force or env.get("url") or stored["enabled"]):
        return None
    v = {**stored, **env}
    url, user_base = v["url"].strip(), v["user_base"].strip()
    if not url:
        raise ValueError("URL is required")
    if not url.lower().startswith("ldaps://") and not (DEV_MODE and url.lower().startswith("ldap://")):
        raise ValueError("URL must start with ldaps://" + (" (or ldap:// in development)" if DEV_MODE else ""))
    if not user_base:
        raise ValueError("User base is required")
    user_filter = v["user_filter"].strip() or DEFAULTS["user_filter"]
    group_filter = v["group_filter"].strip() or DEFAULTS["group_filter"]
    _check_filter("User filter", user_filter)
    _check_filter("Group filter", group_filter)
    pem = "" if "ca_cert" in env else v["ca_cert"].strip()
    if pem and "-----BEGIN CERTIFICATE-----" not in pem:
        raise ValueError("CA certificate must be PEM (-----BEGIN CERTIFICATE-----)")
    timeout = v["timeout"]
    if not isinstance(timeout, int) or not 1 <= timeout <= 120:
        raise ValueError("Timeout must be 1..120 seconds")
    return LDAPSettings(
        url=url,
        bind_dn=v["bind_dn"].strip(),
        bind_password=v["bind_password"] or "",
        user_base=user_base,
        user_filter=user_filter,
        group_base=v["group_base"].strip() or user_base,
        group_filter=group_filter,
        group_name_attr=v["group_name_attr"].strip() or DEFAULTS["group_name_attr"],
        admin_groups=[g.strip() for g in v["admin_groups"] if g.strip()],
        viewer_groups=[g.strip() for g in v["viewer_groups"] if g.strip()],
        ca_cert=env.get("ca_cert", ""),
        verify=v["verify"],
        timeout=timeout,
        ca_cert_data=pem,
    )


def warnings(settings: Optional[LDAPSettings]) -> list:
    if not settings:
        return []
    out = []
    if not settings.admin_groups and not settings.viewer_groups:
        out.append("No admin or viewer groups: no LDAP user can log in")
    if not settings.verify:
        out.append("Certificate verification is off (insecure)")
    return out


class LdapSettingsStore:

    def __init__(self):
        self._lock = threading.Lock()
        self._auth: Optional[LDAPAuthenticator] = None
        self._settings: Optional[LDAPSettings] = None
        self._error: Optional[str] = None
        env = env_values()
        self._apply(self.stored(), env)
        # Configured by the environment (e.g. the Helm chart): fail at start, like before the page existed
        if self._error and env.get("url"):
            raise RuntimeError(f"LDAP settings from ELMO_LDAP_* are not usable: {self._error}")

    def stored(self) -> Dict[str, Any]:
        values = dict(EMPTY)
        with connect() as conn:
            for row in conn.execute("SELECT key, value FROM ldap_settings").fetchall():
                if row["key"] in values:
                    values[row["key"]] = json.loads(row["value"])
        values["bind_password"] = decrypt(values["bind_password"]) or ""
        return values

    def _apply(self, stored: Dict[str, Any], env: Dict[str, Any]) -> None:
        try:
            settings, error = effective(stored, env), None
        except ValueError as e:
            settings, error = None, str(e)
            logger.error(f"LDAP is off, the settings are not usable: {error}")
        with self._lock:
            self._settings, self._error = settings, error
            self._auth = LDAPAuthenticator(settings) if settings else None
        if settings:
            logger.info(f"LDAP authentication enabled: {settings.url}")
            for w in warnings(settings):
                logger.warning(f"LDAP: {w}")

    def authenticator(self) -> Optional[LDAPAuthenticator]:
        with self._lock:
            return self._auth

    def merged(self, req: LdapSettingsRequest) -> Dict[str, Any]:
        """Stored values changed by a page request: an empty password keeps the stored one, no bind DN drops it."""
        values = req.model_dump(exclude={"username", "password"})
        values["bind_password"] = req.bind_password or self.stored()["bind_password"]
        if not values["bind_dn"].strip():
            values["bind_password"] = ""
        return values

    def for_test(self, req: LdapSettingsRequest) -> LDAPSettings:
        """Settings of a page request (not saved), as they would be used. Raises ValueError."""
        return effective(self.merged(req), env_values(), force=True)

    def save(self, req: LdapSettingsRequest) -> None:
        """Validate and store a page request, then use it at once. Raises ValueError."""
        values = self.merged(req)
        env = env_values()
        effective(values, env)
        values["bind_password"] = encrypt(values["bind_password"]) if values["bind_password"] else ""
        with connect() as conn:
            for key, value in values.items():
                conn.execute("INSERT OR REPLACE INTO ldap_settings (key, value) VALUES (?, ?)", (key, json.dumps(value)))
        self._apply(self.stored(), env)

    def public(self) -> Dict[str, Any]:
        """For the page: stored values without the password, the fields set by the environment (with their values,
        not the password's), the defaults and whether LDAP is in use."""
        stored = self.stored()
        try:
            env, env_error = env_values(), None
        except ValueError as e:
            env, env_error = {}, str(e)
        with self._lock:
            settings, error = self._settings, self._error
        has_password = bool(stored.pop("bind_password"))
        return {
            "settings": {**stored, "has_bind_password": has_password},
            "env": {k: ("(set)" if k == "bind_password" else v) for k, v in env.items()},
            "env_names": ENV,
            "env_enabled": bool(env.get("url")),
            "defaults": DEFAULTS,
            "active": settings is not None,
            "error": env_error or error,
            "warnings": warnings(settings),
            "dev": DEV_MODE,
        }


def test_connection(settings: LDAPSettings) -> Tuple[bool, str]:
    """Connection test with not yet saved settings (blocking, run in a thread)."""
    try:
        return True, LDAPAuthenticator(settings).check()
    except Exception as e:
        return False, f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
