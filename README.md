# Elmo

Tool to view stats from Elastic clusters, manage tasks.
The backend and frontend will be containerized.

# Description

## DEV container

In order to have a consistent dev environment, we can spin up the dev container.  
Install Python3 in it : `apk add --no-cache python3 py3-pip`


## Backend

Python backend with several components: 
- a class to interact with Elastic clusters
- a class to authenticate against LDAP servers
- an API using FastAPI, which will rely on the ELasticCluster class and gets information from Elasticsearch, servers it through an API for an Angular frontend

### Elastic cluster class

This class takes Elastic cluster connection details and initializes an Elastic client. Provides an interface to query Elastic endpoints. Initially will be able to query health endpoints, node stats, tasks. Will use high and low level API calls.
Will detect, with low level API call, the Elasticsearch version and use the appropriate client.
Client can connect to Elasticsearch with mTLS, API key or user/password. Https connection is possible without verification, or with custom CAs.

### LDAP Authenticator class

Thiss class will provide a method to authenticate against an LDAP server and to obtain the user groups.
The obtained groups can be then used to authorize users.

### Backend using FastAPI

This contains the main logic to interact with Elasticsearch clusters, and serve as a backend for the Angular frontend. 
The backend interacts with Elastic cluster using synchronous HTTPS calls, while the frontend is served using async calls.
The compiled Angular frontend is served by this backend as well.
The endpoints are protected and can be accessed by authenticated users. The authentication providers are local (json), local (sqlite), ldap. Default user is local (json) and username/pwd is admin/admin.
The responses of this API have a standard format, defined by a model.

Users can add, modify and delete Elasticsearch clusters. The credentials are stored encrypted using an application encryption key, which is defined with an environment variable.  

