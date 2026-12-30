#!/bin/bash
# Starts the encoder and the web app. If either one stops, the container stops too,
# so the host restarts both.
./encoder_server &
uvicorn main:app --host 0.0.0.0 --port "${PORT:-8000}" &
wait -n
exit 1
