# LDAP settings store tests: env_values, effective(), LdapSettingsStore, encryption, validation
import os
import sqlite3
import tempfile

import pytest

# Set ELMO_DB_PATH and ELMO_DEV before importing (like test_history_settings.py)
tmpdir_base = tempfile.mkdtemp()
os.environ["ELMO_DB_PATH"] = os.path.join(tmpdir_base, "test-elmo.db")
os.environ["ELMO_DEV"] = "1"

from database import init_db, DB_PATH, connect  # noqa: E402, F401
from ldap_settings import env_values, effective, warnings, LdapSettingsStore, ENV, EMPTY  # noqa: E402
from models import LdapSettingsRequest  # noqa: E402

# Initialize database once before tests
init_db()


class TestEnvValues:
    """Test env_values() parsing of ELMO_LDAP_* environment variables."""

    def test_empty_env(self, monkeypatch):
        """Empty environment returns empty dict."""
        # Clear all LDAP env vars
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        result = env_values()
        assert result == {}

    def test_lists_split_on_semicolon(self, monkeypatch):
        """List fields split on semicolon with spaces trimmed."""
        # Clear all first
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        monkeypatch.setenv("ELMO_LDAP_ADMIN_GROUPS", "admin; superuser ; staff")
        result = env_values()

        assert result["admin_groups"] == ["admin", "superuser", "staff"]

    def test_viewer_groups_split(self, monkeypatch):
        """Viewer groups also split on semicolon."""
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        monkeypatch.setenv("ELMO_LDAP_VIEWER_GROUPS", "cn=users,dc=example,dc=com ; cn=guests,dc=example,dc=com")
        result = env_values()

        assert result["viewer_groups"] == ["cn=users,dc=example,dc=com", "cn=guests,dc=example,dc=com"]

    def test_verify_false_string(self, monkeypatch):
        """ELMO_LDAP_VERIFY='false' becomes verify False."""
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        monkeypatch.setenv("ELMO_LDAP_VERIFY", "false")
        result = env_values()

        assert result["verify"] is False

    def test_verify_true_by_default(self, monkeypatch):
        """Any value other than 'false' for ELMO_LDAP_VERIFY becomes True."""
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        monkeypatch.setenv("ELMO_LDAP_VERIFY", "true")
        result = env_values()
        assert result["verify"] is True

        monkeypatch.setenv("ELMO_LDAP_VERIFY", "1")
        result = env_values()
        assert result["verify"] is True

    def test_timeout_parsed_as_int(self, monkeypatch):
        """ELMO_LDAP_TIMEOUT is parsed as integer."""
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        monkeypatch.setenv("ELMO_LDAP_TIMEOUT", "30")
        result = env_values()

        assert result["timeout"] == 30
        assert isinstance(result["timeout"], int)

    def test_bad_timeout_raises_valueerror(self, monkeypatch):
        """Non-numeric ELMO_LDAP_TIMEOUT raises ValueError."""
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        monkeypatch.setenv("ELMO_LDAP_TIMEOUT", "not-a-number")

        with pytest.raises(ValueError) as exc:
            env_values()
        assert "must be a number" in str(exc.value)

    def test_empty_string_counts_as_not_set(self, monkeypatch):
        """Empty-string environment variable is treated as not set."""
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        monkeypatch.setenv("ELMO_LDAP_URL", "")
        monkeypatch.setenv("ELMO_LDAP_USER_BASE", "")

        result = env_values()

        assert "url" not in result
        assert "user_base" not in result

    def test_whitespace_only_counts_as_not_set(self, monkeypatch):
        """Whitespace-only environment variable is treated as not set."""
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        monkeypatch.setenv("ELMO_LDAP_URL", "   ")

        result = env_values()
        assert "url" not in result

    def test_bind_password_not_stripped(self, monkeypatch):
        """ELMO_LDAP_BIND_PASSWORD is NOT stripped (passwords can have spaces)."""
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        monkeypatch.setenv("ELMO_LDAP_BIND_PASSWORD", "  secret with spaces  ")
        result = env_values()

        assert result["bind_password"] == "  secret with spaces  "

    def test_other_strings_are_stripped(self, monkeypatch):
        """Non-password string fields are stripped."""
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        monkeypatch.setenv("ELMO_LDAP_URL", "  ldaps://example.com  ")
        monkeypatch.setenv("ELMO_LDAP_USER_BASE", "  ou=people,dc=example  ")

        result = env_values()

        assert result["url"] == "ldaps://example.com"
        assert result["user_base"] == "ou=people,dc=example"


class TestEffective:
    """Test effective() function building LDAPSettings."""

    def test_returns_none_when_not_enabled_no_env_url(self):
        """Returns None when not enabled and no env URL."""
        stored = dict(EMPTY, enabled=False)
        env = {}

        result = effective(stored, env)
        assert result is None

    def test_force_true_builds_anyway(self):
        """force=True builds settings even when not enabled."""
        stored = dict(EMPTY, enabled=False, url="ldaps://example.com", user_base="ou=people,dc=example,dc=com")
        env = {}

        result = effective(stored, env, force=True)
        assert result is not None
        assert result.url == "ldaps://example.com"

    def test_missing_url_raises_valueerror(self):
        """Missing URL raises ValueError."""
        stored = dict(EMPTY, enabled=True, user_base="ou=people,dc=example,dc=com")
        env = {}

        with pytest.raises(ValueError) as exc:
            effective(stored, env)
        assert "URL is required" in str(exc.value)

    def test_http_url_raises_valueerror(self):
        """http:// URL (not https) raises ValueError."""
        stored = dict(EMPTY, enabled=True, url="http://example.com", user_base="ou=people,dc=example,dc=com")
        env = {}

        with pytest.raises(ValueError) as exc:
            effective(stored, env)
        assert "ldaps://" in str(exc.value)

    def test_ldap_url_forbidden_in_production(self, monkeypatch):
        """ldap:// URL raises ValueError when DEV_MODE=False."""
        import ldap_settings
        monkeypatch.setattr(ldap_settings, "DEV_MODE", False)

        stored = dict(EMPTY, enabled=True, url="ldap://example.com", user_base="ou=people,dc=example,dc=com")
        env = {}

        with pytest.raises(ValueError) as exc:
            effective(stored, env)
        assert "ldaps://" in str(exc.value)

    def test_ldap_url_allowed_in_dev_mode(self, monkeypatch):
        """ldap:// URL is allowed when DEV_MODE=True."""
        import ldap_settings
        monkeypatch.setattr(ldap_settings, "DEV_MODE", True)

        stored = dict(EMPTY, enabled=True, url="ldap://example.com", user_base="ou=people,dc=example,dc=com")
        env = {}

        result = effective(stored, env)
        assert result is not None
        assert result.url == "ldap://example.com"

    def test_missing_user_base_raises_valueerror(self):
        """Missing user_base raises ValueError."""
        stored = dict(EMPTY, enabled=True, url="ldaps://example.com")
        env = {}

        with pytest.raises(ValueError) as exc:
            effective(stored, env)
        assert "User base is required" in str(exc.value)

    def test_defaults_filled_in(self):
        """Defaults are filled in for user_filter, group_filter, group_name_attr."""
        stored = dict(EMPTY, enabled=True, url="ldaps://example.com", user_base="ou=people,dc=example,dc=com")
        env = {}

        result = effective(stored, env)
        assert result.user_filter == "(uid={username})"
        assert result.group_filter == "(|(member={user_dn})(uniqueMember={user_dn})(memberUid={username}))"
        assert result.group_name_attr == "cn"

    def test_group_base_defaults_to_user_base(self):
        """group_base defaults to user_base when not specified."""
        stored = dict(EMPTY, enabled=True, url="ldaps://example.com", user_base="ou=people,dc=example,dc=com")
        env = {}

        result = effective(stored, env)
        assert result.group_base == "ou=people,dc=example,dc=com"

    def test_env_wins_over_stored_field_by_field(self):
        """Environment variables override stored values field by field."""
        stored = dict(EMPTY, enabled=True, url="ldaps://stored.com", user_base="ou=stored,dc=example")
        env = {"url": "ldaps://env.com"}

        result = effective(stored, env)
        assert result.url == "ldaps://env.com"
        assert result.user_base == "ou=stored,dc=example"

    def test_bad_filter_placeholder_raises_valueerror(self):
        """Filter with unknown placeholder {user} raises ValueError."""
        stored = dict(
            EMPTY,
            enabled=True,
            url="ldaps://example.com",
            user_base="ou=people,dc=example,dc=com",
            user_filter="(uid={user})"
        )
        env = {}

        with pytest.raises(ValueError) as exc:
            effective(stored, env)
        assert "only {username} and {user_dn} can be used" in str(exc.value)

    def test_good_filter_placeholders_accepted(self):
        """Filters with {username} and {user_dn} are accepted."""
        stored = dict(
            EMPTY,
            enabled=True,
            url="ldaps://example.com",
            user_base="ou=people,dc=example,dc=com",
            user_filter="(&(uid={username})(objectClass=inetOrgPerson))",
            group_filter="(|(member={user_dn})(memberUid={username}))"
        )
        env = {}

        result = effective(stored, env)
        assert result.user_filter == "(&(uid={username})(objectClass=inetOrgPerson))"
        assert result.group_filter == "(|(member={user_dn})(memberUid={username}))"

    def test_non_pem_ca_cert_raises_valueerror(self):
        """Non-PEM CA certificate raises ValueError."""
        stored = dict(
            EMPTY,
            enabled=True,
            url="ldaps://example.com",
            user_base="ou=people,dc=example,dc=com",
            ca_cert="not-a-pem-certificate"
        )
        env = {}

        with pytest.raises(ValueError) as exc:
            effective(stored, env)
        assert "must be PEM" in str(exc.value)

    def test_valid_pem_ca_cert_accepted(self):
        """Valid PEM CA certificate is accepted."""
        pem = "-----BEGIN CERTIFICATE-----\nMIIC...\n-----END CERTIFICATE-----"
        stored = dict(
            EMPTY,
            enabled=True,
            url="ldaps://example.com",
            user_base="ou=people,dc=example,dc=com",
            ca_cert=pem
        )
        env = {}

        result = effective(stored, env)
        assert result.ca_cert_data == pem

    def test_timeout_validation_too_low(self):
        """Timeout < 1 raises ValueError."""
        stored = dict(
            EMPTY,
            enabled=True,
            url="ldaps://example.com",
            user_base="ou=people,dc=example,dc=com",
            timeout=0
        )
        env = {}

        with pytest.raises(ValueError) as exc:
            effective(stored, env)
        assert "1..120 seconds" in str(exc.value)

    def test_timeout_validation_too_high(self):
        """Timeout > 120 raises ValueError."""
        stored = dict(
            EMPTY,
            enabled=True,
            url="ldaps://example.com",
            user_base="ou=people,dc=example,dc=com",
            timeout=121
        )
        env = {}

        with pytest.raises(ValueError) as exc:
            effective(stored, env)
        assert "1..120 seconds" in str(exc.value)

    def test_valid_timeout_accepted(self):
        """Valid timeout (1-120) is accepted."""
        stored = dict(
            EMPTY,
            enabled=True,
            url="ldaps://example.com",
            user_base="ou=people,dc=example,dc=com",
            timeout=15
        )
        env = {}

        result = effective(stored, env)
        assert result.timeout == 15

    def test_env_ca_cert_path_takes_precedence(self):
        """ELMO_LDAP_CA_CERT (file path) in env goes to .ca_cert, stored PEM ignored."""
        pem = "-----BEGIN CERTIFICATE-----\nMIIC...\n-----END CERTIFICATE-----"
        stored = dict(
            EMPTY,
            enabled=True,
            url="ldaps://example.com",
            user_base="ou=people,dc=example,dc=com",
            ca_cert=pem
        )
        env = {"ca_cert": "/etc/ssl/certs/ca.pem"}

        result = effective(stored, env)
        assert result.ca_cert == "/etc/ssl/certs/ca.pem"
        assert result.ca_cert_data == ""  # PEM is ignored when env ca_cert is set

    def test_stored_pem_goes_to_ca_cert_data(self):
        """Stored PEM goes to .ca_cert_data when no env ca_cert."""
        pem = "-----BEGIN CERTIFICATE-----\nMIIC...\n-----END CERTIFICATE-----"
        stored = dict(
            EMPTY,
            enabled=True,
            url="ldaps://example.com",
            user_base="ou=people,dc=example,dc=com",
            ca_cert=pem
        )
        env = {}

        result = effective(stored, env)
        assert result.ca_cert == ""
        assert result.ca_cert_data == pem


class TestWarnings:
    """Test warnings() function."""

    def test_no_warnings_for_valid_settings(self):
        """Valid settings with groups and verify on return no warnings."""
        from config import LDAPSettings

        settings = LDAPSettings(
            url="ldaps://example.com",
            bind_dn="",
            bind_password="",
            user_base="ou=people,dc=example,dc=com",
            user_filter="(uid={username})",
            group_base="ou=groups,dc=example,dc=com",
            group_filter="(member={user_dn})",
            group_name_attr="cn",
            admin_groups=["admin"],
            viewer_groups=["viewer"],
            ca_cert="",
            verify=True,
            timeout=10
        )

        result = warnings(settings)
        assert result == []

    def test_warning_no_groups(self):
        """Warning when no admin or viewer groups."""
        from config import LDAPSettings

        settings = LDAPSettings(
            url="ldaps://example.com",
            bind_dn="",
            bind_password="",
            user_base="ou=people,dc=example,dc=com",
            user_filter="(uid={username})",
            group_base="ou=groups,dc=example,dc=com",
            group_filter="(member={user_dn})",
            group_name_attr="cn",
            admin_groups=[],
            viewer_groups=[],
            ca_cert="",
            verify=True,
            timeout=10
        )

        result = warnings(settings)
        assert len(result) == 1
        assert "No admin or viewer groups" in result[0]

    def test_warning_verify_off(self):
        """Warning when certificate verification is off."""
        from config import LDAPSettings

        settings = LDAPSettings(
            url="ldaps://example.com",
            bind_dn="",
            bind_password="",
            user_base="ou=people,dc=example,dc=com",
            user_filter="(uid={username})",
            group_base="ou=groups,dc=example,dc=com",
            group_filter="(member={user_dn})",
            group_name_attr="cn",
            admin_groups=["admin"],
            viewer_groups=[],
            ca_cert="",
            verify=False,
            timeout=10
        )

        result = warnings(settings)
        assert len(result) == 1
        assert "Certificate verification is off" in result[0]

    def test_warning_none_returns_empty_list(self):
        """warnings(None) returns empty list."""
        result = warnings(None)
        assert result == []


class TestLdapSettingsStore:
    """Test LdapSettingsStore class with temporary database."""

    @pytest.fixture(autouse=True)
    def reset_db(self):
        """Clear ldap_settings table before each test."""
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute("DELETE FROM ldap_settings")
            conn.commit()
        yield

    def test_fresh_store_authenticator_is_none(self, monkeypatch):
        """Fresh store with no settings has authenticator() == None."""
        # Clear all LDAP env vars
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        store = LdapSettingsStore()

        assert store.authenticator() is None

    def test_fresh_store_public_active_false(self, monkeypatch):
        """Fresh store public()['active'] is False."""
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        store = LdapSettingsStore()
        result = store.public()

        assert result["active"] is False

    def test_save_valid_enabled_request(self, monkeypatch):
        """save() of valid enabled request makes authenticator() not None."""
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        store = LdapSettingsStore()
        req = LdapSettingsRequest(
            enabled=True,
            url="ldaps://example.com",
            bind_dn="cn=admin,dc=example,dc=com",
            bind_password="secret",
            user_base="ou=people,dc=example,dc=com",
            admin_groups=["admin"]
        )

        store.save(req)

        assert store.authenticator() is not None

    def test_save_makes_active_true(self, monkeypatch):
        """save() of valid enabled request makes public()['active'] True."""
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        store = LdapSettingsStore()
        req = LdapSettingsRequest(
            enabled=True,
            url="ldaps://example.com",
            bind_dn="cn=admin,dc=example,dc=com",
            bind_password="secret",
            user_base="ou=people,dc=example,dc=com",
            admin_groups=["admin"]
        )

        store.save(req)
        result = store.public()

        assert result["active"] is True

    def test_save_has_bind_password_true_no_password_key(self, monkeypatch):
        """public()['settings'] has has_bind_password True, no 'bind_password' key."""
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        store = LdapSettingsStore()
        req = LdapSettingsRequest(
            enabled=True,
            url="ldaps://example.com",
            bind_dn="cn=admin,dc=example,dc=com",
            bind_password="secret",
            user_base="ou=people,dc=example,dc=com",
            admin_groups=["admin"]
        )

        store.save(req)
        result = store.public()

        assert result["settings"]["has_bind_password"] is True
        assert "bind_password" not in result["settings"]

    def test_bind_password_stored_encrypted(self, monkeypatch):
        """Bind password stored encrypted (starts with 'enc:v1:')."""
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        store = LdapSettingsStore()
        req = LdapSettingsRequest(
            enabled=True,
            url="ldaps://example.com",
            bind_dn="cn=admin,dc=example,dc=com",
            bind_password="secret",
            user_base="ou=people,dc=example,dc=com",
            admin_groups=["admin"]
        )

        store.save(req)

        # Read raw from DB
        with sqlite3.connect(DB_PATH) as conn:
            row = conn.execute(
                "SELECT value FROM ldap_settings WHERE key = ?",
                ("bind_password",)
            ).fetchone()
            if row:
                import json
                stored_value = json.loads(row[0])
                assert stored_value.startswith("enc:v1:")

    def test_save_with_no_password_keeps_stored_password(self, monkeypatch):
        """Saving again with bind_password None keeps the stored password."""
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        store = LdapSettingsStore()

        # First save
        req1 = LdapSettingsRequest(
            enabled=True,
            url="ldaps://example.com",
            bind_dn="cn=admin,dc=example,dc=com",
            bind_password="original",
            user_base="ou=people,dc=example,dc=com",
            admin_groups=["admin"]
        )
        store.save(req1)

        # Second save with None password (from form, password not changed)
        req2 = LdapSettingsRequest(
            enabled=True,
            url="ldaps://example.com",
            bind_dn="cn=admin,dc=example,dc=com",
            bind_password=None,
            user_base="ou=people,dc=example,dc=com",
            admin_groups=["admin"]
        )
        store.save(req2)

        # Verify password is still there (by checking stored())
        stored = store.stored()
        assert stored["bind_password"] == "original"

    def test_save_with_empty_bind_dn_drops_password(self, monkeypatch):
        """Saving with empty bind_dn drops the password."""
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        store = LdapSettingsStore()

        # First save with password
        req1 = LdapSettingsRequest(
            enabled=True,
            url="ldaps://example.com",
            bind_dn="cn=admin,dc=example,dc=com",
            bind_password="secret",
            user_base="ou=people,dc=example,dc=com",
            admin_groups=["admin"]
        )
        store.save(req1)

        # Second save with empty bind_dn
        req2 = LdapSettingsRequest(
            enabled=True,
            url="ldaps://example.com",
            bind_dn="",
            bind_password=None,
            user_base="ou=people,dc=example,dc=com",
            admin_groups=["admin"]
        )
        store.save(req2)

        # Verify password is gone
        stored = store.stored()
        assert stored["bind_password"] == ""

    def test_save_invalid_request_raises_valueerror(self, monkeypatch):
        """save() of invalid request raises ValueError."""
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        store = LdapSettingsStore()

        # Invalid: http:// instead of ldaps://
        req = LdapSettingsRequest(
            enabled=True,
            url="http://example.com",
            user_base="ou=people,dc=example,dc=com",
            admin_groups=["admin"]
        )

        with pytest.raises(ValueError):
            store.save(req)

    def test_save_invalid_leaves_previous_settings(self, monkeypatch):
        """Invalid save() leaves previous settings in place."""
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        store = LdapSettingsStore()

        # Valid save
        req1 = LdapSettingsRequest(
            enabled=True,
            url="ldaps://example.com",
            user_base="ou=people,dc=example,dc=com",
            admin_groups=["admin"]
        )
        store.save(req1)

        # Invalid save (bad URL)
        req2 = LdapSettingsRequest(
            enabled=True,
            url="http://bad.com",
            user_base="ou=people,dc=example,dc=com",
            admin_groups=["admin"]
        )

        with pytest.raises(ValueError):
            store.save(req2)

        # Previous settings should still be there
        result = store.public()
        assert result["active"] is True
        assert result["settings"]["url"] == "ldaps://example.com"

    def test_enabled_false_authenticator_none(self, monkeypatch):
        """enabled=False makes authenticator() None."""
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        store = LdapSettingsStore()

        req = LdapSettingsRequest(
            enabled=False,
            url="ldaps://example.com",
            user_base="ou=people,dc=example,dc=com"
        )
        store.save(req)

        assert store.authenticator() is None

    def test_public_env_shows_set_for_password(self, monkeypatch):
        """public()['env'] shows '(set)' for bind_password, not the value."""
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        monkeypatch.setenv("ELMO_LDAP_URL", "ldaps://example.com")
        monkeypatch.setenv("ELMO_LDAP_USER_BASE", "ou=people,dc=example,dc=com")
        monkeypatch.setenv("ELMO_LDAP_BIND_PASSWORD", "secret")
        monkeypatch.setenv("ELMO_LDAP_ADMIN_GROUPS", "admin")

        store = LdapSettingsStore()
        result = store.public()

        assert result["env"]["bind_password"] == "(set)"
        assert result["env"]["url"] == "ldaps://example.com"

    def test_env_url_set_no_user_base_raises_runtime_error(self, monkeypatch):
        """Constructing with ELMO_LDAP_URL set but no user base raises RuntimeError."""
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        monkeypatch.setenv("ELMO_LDAP_URL", "ldaps://example.com")
        # No ELMO_LDAP_USER_BASE set

        with pytest.raises(RuntimeError) as exc:
            LdapSettingsStore()
        assert "not usable" in str(exc.value)

    def test_warnings_no_groups(self, monkeypatch):
        """warnings() reports no groups."""
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        store = LdapSettingsStore()
        req = LdapSettingsRequest(
            enabled=True,
            url="ldaps://example.com",
            user_base="ou=people,dc=example,dc=com"
            # No admin_groups or viewer_groups
        )
        store.save(req)

        result = store.public()
        assert len(result["warnings"]) > 0
        assert "No admin or viewer groups" in result["warnings"][0]

    def test_warnings_verify_off(self, monkeypatch):
        """warnings() reports verify off."""
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        store = LdapSettingsStore()
        req = LdapSettingsRequest(
            enabled=True,
            url="ldaps://example.com",
            user_base="ou=people,dc=example,dc=com",
            admin_groups=["admin"],
            verify=False
        )
        store.save(req)

        result = store.public()
        assert len(result["warnings"]) > 0
        assert "Certificate verification is off" in result["warnings"][0]

    def test_stored_returns_dict_with_all_empty_fields(self, monkeypatch):
        """stored() with no saved data returns dict with all EMPTY fields."""
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        store = LdapSettingsStore()
        result = store.stored()

        # Should have all keys from EMPTY
        for key in EMPTY.keys():
            assert key in result

    def test_merged_empty_password_uses_stored(self, monkeypatch):
        """merged() with empty bind_password keeps stored password."""
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        store = LdapSettingsStore()

        # Save a password
        req1 = LdapSettingsRequest(
            enabled=True,
            url="ldaps://example.com",
            bind_dn="cn=admin,dc=example,dc=com",
            bind_password="original",
            user_base="ou=people,dc=example,dc=com"
        )
        store.save(req1)

        # merged() with None password should return the stored one
        req2 = LdapSettingsRequest(
            enabled=True,
            url="ldaps://example.com",
            bind_dn="cn=admin,dc=example,dc=com",
            bind_password=None,
            user_base="ou=people,dc=example,dc=com"
        )

        merged = store.merged(req2)
        assert merged["bind_password"] == "original"

    def test_for_test_builds_settings_without_saving(self, monkeypatch):
        """for_test() builds settings without saving them."""
        for field, env_name in ENV.items():
            monkeypatch.delenv(env_name, raising=False)

        store = LdapSettingsStore()

        # for_test with valid request but enabled=False
        req = LdapSettingsRequest(
            enabled=False,
            url="ldaps://example.com",
            bind_password="test",
            user_base="ou=people,dc=example,dc=com"
        )

        result = store.for_test(req)

        # Should return settings even though enabled=False (force=True in for_test)
        assert result is not None
        assert result.url == "ldaps://example.com"

        # But authenticator() should still be None (not saved)
        assert store.authenticator() is None
