import logging, sys

from ldap3 import Server, Connection, ALL, NTLM, ALL_ATTRIBUTES, ALL_OPERATIONAL_ATTRIBUTES
from ldap3.core.exceptions import LDAPBindError, LDAPExceptionError, LDAPSockerOpenError
from ldap3.utils.ciDict import CaseInsensitiveDict  # Make sure this import matches your LDAP library

# Use the main logger
logger = logging.getLogger(__name__)
# If not logger.handlers: configure it to output to screen
if not logger.handlers:
    handler = logging.StreamHandler()
    formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s', datefmt='%m/%d/%Y %I:%M:%S %p')
    handler.setFormatter(formatter)
    logger.addHandler(handler)
logger.setLevel(logging.INFO)
logger.info("Logger initialized to output to screen")

class LDAPAuthenticator:
    def __init__(self, server_uri, admin_dn, admin_password, search_base, search_filter):
        """Initialize LDAP connection"""
        self.server_uri = server_uri
        self.admin_dn = admin_dn
        self.admin_password = admin_password
        self.search_base = search_base
        self.search_filter = search_filter

        # Create a Server object with the server URI
        self.server = Server(self.server_uri, get_info=ALL)
        logger.info("Connecting to server: " + str(self.server))
        self.admin_conn = None

        # Create a Connection object and bind with the admin's DN and password
        try:
            self.admin_conn = Connection(self.server, user=self.admin_dn,
                                         password=self.admin_password,
                                         authentication=NTLM,
                                         auto_bind=True)
        except LDAPBindError as e:
            logger.error('LDAP bind failed: ' + str(e), exc_info=logger.level==logging.DEBUG)
            raise
        except LDAPSockerOpenError as e:
            logger.error('Invalid server address: ' + str(e), exc_info=logger.level==logging.DEBUG)
            raise
        except LDAPExceptionError as e:
            logger.error('LDAP exception occurred: ' + str(e), exc_info=logger.level==logging.DEBUG)
            raise

    def is_connected(self):
        """Check if LDAP connection is available"""
        return self.admin_conn is not None and self.admin_conn.bound

    def search_user(self, username):
        """Search for a user and return their DN"""
        if not self.is_connected():
            logger.error("LDAP not connected. Cannot search for user.")
            return None

        try:
            search_result = self.admin_conn.search(
                self.search_base,
                self.search_filter.format(username),
                attributes=[ALL_ATTRIBUTES, ALL_OPERATIONAL_ATTRIBUTES]
            )

            if search_result and self.admin_conn.response:
                user_dn = self.admin_conn.response[0]['dn']
                logger.info(f"Found user {username} with DN: {user_dn}")
                return user_dn
            else:
                logger.warning(f"User {username} not found in LDAP")
                return None

        except Exception as e:
            logger.error("Search error: " + str(e), exc_info=True)
            return None

    def authenticate(self, username, password):
        """Authenticate a user against LDAP"""
        if not self.is_connected():
            logger.error("LDAP not connected. Cannot authenticate user.")
            return None

        user_dn = None
        if self.admin_conn:
            self.admin_conn.search(self.search_base, self.search_filter.format(username),
                                   attributes=[ALL_ATTRIBUTES, ALL_OPERATIONAL_ATTRIBUTES])
            user_dn = self.admin_conn.response[0]['dn']

        try:
            # Create a connection object and bind with the user's DN and password
            conn = Connection(self.server, user=user_dn, password=password,
                              authentication=NTLM, auto_bind=True)

        except LDAPSockerOpenError as e:
            logger.error('Invalid server address: ', e, exc_info=True)
            return False

        # Perform a search to verify the user's DN exists
        user_details = conn.search(self.search_base, self.search_filter.format(username),
                                   attributes=[ALL_ATTRIBUTES, ALL_OPERATIONAL_ATTRIBUTES])
        return conn.entries

        # except LDAPBindError:
        #     return None
        # except LDAPExceptionError as e:
        #     return False


# Usage example
if __name__ == "__main__":
    # Replace these variables with your LDAP server details
    LDAP_SERVER_URI = 'ldaps://192.0.2.2:636'
    ADMIN_DN = 'CN=admin,OU=Admins,DC=local,DC=domain,DC=com'
    ADMIN_PASSWORD = 'REDACTED'
    SEARCH_BASE = 'DC=local,DC=domain,DC=com'
    SEARCH_FILTER = '(sAMAccountName={})'  # The {} is a placeholder for the username.

    # Create an instance of the LDAPAuthenticator class
    try:
        authenticator = LDAPAuthenticator(LDAP_SERVER_URI, ADMIN_DN, ADMIN_PASSWORD, SEARCH_BASE, SEARCH_FILTER)
    except:
        logger.error("Error connecting to server: ", exc_info=True)
        exit(1)

    # authenticate a user
    authenticator.search_user('testuser')
    sys.exit()

    # try to auth a user
    username = 'admin'
    password = sys.argv[1] if len(sys.argv) > 1 else 'REDACTED'

    if authenticator.authenticate(username, password):
        print("Authentication successful!")
    else:
        logger.error("Authentication failed.")
