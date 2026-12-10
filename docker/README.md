# Cube tools — Docker folder

Deploy from this folder. Full steps for **Linux and Windows**, settings and troubleshooting are in the main [README](../README.md).

Quick start (Linux):

```bash
cp .env.example .env                     # then set CSRF_SECRET to a long random value
openssl req -x509 -nodes -days 825 -newkey rsa:2048 -keyout certs/server.key -out certs/server.crt -subj "/CN=localhost"
docker compose up --build -d             # open https://localhost
docker compose exec api pytest /app/tests -q
```
