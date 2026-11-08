# LDAP authentication: simple bind over LDAPS, user lookup and group search.
# Settings come from environment variables, see config.py (ELMO_LDAP_*).
# ldap3 is synchronous: call authenticate() from a thread (asyncio.to_thread).

import logging
import ssl
from dataclasses import dataclass, field
from typing import List, Optional

from ldap3 import Server, Connection, Tls, SUBTREE, NONE
from ldap3.core.exceptions import LDAPException
from ldap3.utils.conv import escape_filter_chars

from config import LDAPSettings

logger = logging.getLogger(__name__)

ROLE_ADMIN = "admin"
ROLE_VIEWER = "viewer"


@dataclass
class LDAPUser:
    username: str
    dn: str
    name: Optional[str] = None
    email: Optional[str] = None
    groups: List[str] = field(default_factory=list)      # group names (ELMO_LDAP_GROUP_NAME_ATTR)
    group_dns: List[str] = field(default_factory=list)


def _first(attrs: dict, name: str) -> Optional[str]:
    value = attrs.get(name)
    if isinstance(value, list):
        return str(value[0]) if value else None
    return str(value) if value else None


class LDAPAuthenticator:

    def __init__(self, settings: LDAPSettings):
        self.settings = settings
        tls = Tls(
            validate=ssl.CERT_REQUIRED if settings.verify else ssl.CERT_NONE,
            ca_certs_file=settings.ca_cert or None,
        )
        self.server = Server(
            settings.url,
            use_ssl=settings.url.lower().startswith("ldaps://"),
            tls=tls,
            get_info=NONE,
            connect_timeout=settings.timeout,
        )

    def _service_connection(self) -> Connection:
        """Connection used for user/group searches (service account or anonymous)."""
        return Connection(
            self.server,
            user=self.settings.bind_dn or None,
            password=self.settings.bind_password or None,
            auto_bind=True,
            receive_timeout=self.settings.timeout,
        )

    @staticmethod
    def _entries(conn: Connection) -> List[dict]:
        return [r for r in conn.response if r.get("type") == "searchResEntry"]

    def authenticate(self, username: str, password: str) -> Optional[LDAPUser]:
        """Verify username/password with a simple bind and return the user with its groups, or None."""
        # An empty password would be an "unauthenticated bind" which many servers accept
        if not username or not password:
            return None

        s = self.settings
        try:
            with self._service_connection() as conn:
                conn.search(
                    s.user_base,
                    s.user_filter.format(username=escape_filter_chars(username)),
                    search_scope=SUBTREE,
                    attributes=["cn", "displayName", "mail"],
                    size_limit=2,
                )
                entries = self._entries(conn)
                if len(entries) != 1:
                    logger.info(f"LDAP user {username} not found (or not unique): {len(entries)} entries")
                    return None
                user_dn = entries[0]["dn"]
                attrs = entries[0].get("attributes", {})

                # Verify the password by binding as the user
                user_conn = Connection(self.server, user=user_dn, password=password, receive_timeout=s.timeout)
                if not user_conn.bind():
                    logger.info(f"LDAP bind failed for {username}")
                    return None
                user_conn.unbind()

                # Group search with the service connection (users may not be allowed to read groups)
                conn.search(
                    s.group_base,
                    s.group_filter.format(user_dn=escape_filter_chars(user_dn), username=escape_filter_chars(username)),
                    search_scope=SUBTREE,
                    attributes=[s.group_name_attr],
                )
                groups = self._entries(conn)

            return LDAPUser(
                username=username,
                dn=user_dn,
                name=_first(attrs, "displayName") or _first(attrs, "cn"),
                email=_first(attrs, "mail"),
                groups=[g for g in (_first(e.get("attributes", {}), s.group_name_attr) for e in groups) if g],
                group_dns=[e["dn"] for e in groups],
            )
        except LDAPException as e:
            logger.error(f"LDAP error while authenticating {username}: {e}")
            return None

    def roles(self, user: LDAPUser) -> List[str]:
        """Map LDAP groups to Elmo roles. Groups are matched by name or DN, case-insensitive."""
        member_of = {g.lower() for g in user.groups + user.group_dns}
        roles = []
        if any(g.lower() in member_of for g in self.settings.admin_groups):
            roles.append(ROLE_ADMIN)
        if any(g.lower() in member_of for g in self.settings.viewer_groups):
            roles.append(ROLE_VIEWER)
        return roles
