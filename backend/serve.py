# Start Elmo with uvicorn (used by the Docker image and the release package's start.sh).
#
# ELMO_HOST / ELMO_PORT          listen address, default 0.0.0.0 / 8000
# ELMO_SSL_CERTFILE              certificate (with the chain) in PEM: serve HTTPS
# ELMO_SSL_KEYFILE               its private key in PEM
# ELMO_SSL_KEYFILE_PASSWORD      password of the private key, if it has one
import os
import sys

import uvicorn


def main() -> None:
    host = os.environ.get("ELMO_HOST") or "0.0.0.0"
    port = os.environ.get("ELMO_PORT") or "8000"
    certfile = os.environ.get("ELMO_SSL_CERTFILE") or None
    keyfile = os.environ.get("ELMO_SSL_KEYFILE") or None
    if not port.isdigit():
        sys.exit(f"ELMO_PORT must be a number, got {port!r}")
    if bool(certfile) != bool(keyfile):
        sys.exit("HTTPS needs both ELMO_SSL_CERTFILE and ELMO_SSL_KEYFILE")
    for name, path in (("ELMO_SSL_CERTFILE", certfile), ("ELMO_SSL_KEYFILE", keyfile)):
        if path and not os.path.isfile(path):
            sys.exit(f"{name}: file not found: {path}")
    print(f"Elmo on {'https' if certfile else 'http'}://{host}:{port}", flush=True)
    uvicorn.run("elmo:app", host=host, port=int(port), ssl_certfile=certfile, ssl_keyfile=keyfile,
                ssl_keyfile_password=os.environ.get("ELMO_SSL_KEYFILE_PASSWORD") or None)


if __name__ == "__main__":
    main()
