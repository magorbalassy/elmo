# Development start: ELMO_DEV=1 allows running without ELMO_SECRET_KEY (insecure dev key)
ELMO_DEV=${ELMO_DEV:-1} uvicorn elmo:app --host 0.0.0.0 --port 8000 --reload
