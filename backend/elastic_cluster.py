# Class with high level API interface for Elasticsearch clusters
# Uses official elasticsearch-py client

import os
from typing import Optional, Union, Tuple, Dict, Any, List
from elasticsearch import Elasticsearch
import logging
import urllib3
import requests

# Suppress SSL warnings when verify_certs=False
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

logger = logging.getLogger(__name__)


class ElasticCluster:

    def __init__(
        self,
        url: str,
        # Basic auth
        username: Optional[str] = None,
        password: Optional[str] = None,
        # API key auth (encoded string or tuple (id, api_key))
        api_key: Optional[Union[str, Tuple[str, str]]] = None,
        # Bearer token auth
        bearer_token: Optional[str] = None,
        # SSL/TLS options
        verify_certs: bool = True,
        ca_certs: Optional[str] = None,
        client_cert: Optional[str] = None,
        client_key: Optional[str] = None,
        ssl_show_warn: bool = False,
        # Other options
        timeout: int = 30
    ):
        """
        Initialize Elasticsearch cluster client.
        Auto-detects cluster version and configures client accordingly.

        Auth options (mutually exclusive, first match wins):
        - username + password  -> basic auth
        - api_key              -> API key auth (string or tuple)
        - bearer_token         -> Bearer token auth
        - client_cert + client_key -> mTLS (can combine with basic/api_key)

        SSL options:
        - verify_certs=True (default): verify server cert against system CA or ca_certs
        - verify_certs=False: accept self-signed (insecure)
        - ca_certs="/path/to/ca.pem": custom CA bundle
        """

        self.url = url.rstrip("/")
        self.node_ids = []
        # RESTORED: original attribute names
        self.version: Optional[str] = None
        self.major_version: Optional[int] = None
        self.cluster_name: Optional[str] = None

        # Store auth/ssl params for version detection
        self._username = username
        self._password = password
        self._api_key = api_key
        self._bearer_token = bearer_token
        self._verify_certs = verify_certs
        self._ca_certs = ca_certs
        self._client_cert = client_cert
        self._client_key = client_key
        self._ssl_show_warn = ssl_show_warn
        self._timeout = timeout

        # Detect cluster version first
        self._detect_cluster_version()

        # Build client kwargs
        client_kwargs: Dict[str, Any] = {
            "hosts": [self.url],
            "request_timeout": timeout,
            "ssl_show_warn": ssl_show_warn,
        }

        # SSL / TLS
        if not verify_certs:
            client_kwargs["verify_certs"] = False
        else:
            client_kwargs["verify_certs"] = True
            if ca_certs:
                client_kwargs["ca_certs"] = ca_certs

        # mTLS (client cert)
        if client_cert and client_key:
            client_kwargs["client_cert"] = client_cert
            client_kwargs["client_key"] = client_key

        # Auth (priority: basic > api_key > bearer_token)
        if username and password:
            client_kwargs["basic_auth"] = (username, password)
        elif api_key:
            client_kwargs["api_key"] = api_key
        elif bearer_token:
            client_kwargs["bearer_auth"] = bearer_token

        # Version compatibility - ES 8.x client works with 7.x and 8.x clusters natively
        # For 9.x clusters, we disable version checking
        # RESTORED: use self.major_version
        if self.major_version and self.major_version >= 9:
            client_kwargs["meta_header"] = False
            client_kwargs["headers"] = {
                "Accept": "application/json",
                "Content-Type": "application/json",
            }

        self.client = Elasticsearch(**client_kwargs)

    def _detect_cluster_version(self) -> None:
        """Detect cluster version via low-level request (before client init)."""
        try:
            auth = None
            headers = {"Accept": "application/json"}

            if self._username and self._password:
                auth = (self._username, self._password)
            elif self._api_key:
                if isinstance(self._api_key, tuple):
                    import base64
                    encoded = base64.b64encode(
                        f"{self._api_key[0]}:{self._api_key[1]}".encode()
                    ).decode()
                    headers["Authorization"] = f"ApiKey {encoded}"
                else:
                    headers["Authorization"] = f"ApiKey {self._api_key}"
            elif self._bearer_token:
                headers["Authorization"] = f"Bearer {self._bearer_token}"

            verify = self._ca_certs if self._ca_certs else self._verify_certs
            cert = None
            if self._client_cert and self._client_key:
                cert = (self._client_cert, self._client_key)

            resp = requests.get(
                self.url,
                auth=auth,
                headers=headers,
                verify=verify,
                cert=cert,
                timeout=self._timeout,
            )
            resp.raise_for_status()
            data = resp.json()

            # RESTORED: use self.version and self.major_version
            self.version = data.get("version", {}).get("number")
            self.cluster_name = data.get("cluster_name")
            if self.version:
                self.major_version = int(self.version.split(".")[0])

        except Exception as e:
            print(f"Warning: Could not detect cluster version: {e}")
            self.version = None
            self.major_version = None
            self.cluster_name = None

    # ------------------------------------------------------------------
    # Cluster info / health
    # ------------------------------------------------------------------

    def ping(self) -> bool:
        """Check cluster connectivity."""
        return self.client.ping()

    def info(self) -> dict:
        """Get cluster info."""
        return self.client.info()

    def health(self) -> Dict[str, Any]:
        """Get cluster health."""
        response = self.client.cluster.health()
        # Convert ObjectApiResponse to dict for Pydantic serialization
        if hasattr(response, "body"):
            return response.body
        return response

    def get_version(self) -> Tuple[str, int]:
        """Return (version_string, major_version_int)."""
        return self.version, self.major_version

    def get_indices(self) -> list:
        """Get list of indices."""
        return self.client.cat.indices(format="json")

    def get_nodes(self) -> list:
        """Get list of nodes."""
        return self.client.cat.nodes(format="json")

    def get_shards(self) -> list:
        """Get list of shards."""
        return self.client.cat.shards(format="json")

    def get_nodes_stats(self, metric: Optional[str] = None) -> Dict[str, Any]:
        """Get node stats.

        Values are _all, _none, indices, os, process, jvm, thread_pool, fs,
        transport, http, breaker, script, discovery, ingest, adaptive_selection,
        script_cache, indexing_pressure, repositories, or allocations.
        """
        # Use official client method
        response = self.client.nodes.stats(metric=metric)

        # Convert ObjectApiResponse to dict for Pydantic serialization
        if hasattr(response, "body"):
            return response.body
        return response

    def get_nodes_jvm(self) -> Dict[str, Any]:
        """Get nodes JVM info (flags, compressed pointers, etc)."""
        # _nodes/jvm corresponds to nodes.info with metric='jvm'
        response = self.client.nodes.info(metric="jvm")
        if hasattr(response, "body"):
            return response.body
        return response

    def get_aliases(self, index: str = "*") -> List[Dict[str, Any]]:
        """Get index aliases."""
        # Use official client method
        response = self.client.cat.aliases(name=index, format="json")

        # Convert ObjectApiResponse to dict for Pydantic serialization
        if hasattr(response, "body"):
            return response.body
        return response


# Example usage
if __name__ == "__main__":
    password = os.environ.get("ES_PASSWORD", "changeme")

    cl = ElasticCluster(
        url="https://siem.es.soa.sn.six-group.net:9243",
        username="tK765",
        password=password,
        verify_certs=False,
    )

    print(f"Cluster version: {cl.cluster_version} (major: {cl.cluster_major_version})")
    print(f"Ping: {cl.ping()}")
    print(f"Health: {cl.health()}")
