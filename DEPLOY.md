# Deploying the harvester

The app is a single FastAPI process. Harvest jobs run in **background threads inside
that process** and their state lives in memory, so it must run as **one uvicorn
worker** (`--workers 1`). More than one worker breaks job polling.

Production setup:

```
internet ──HTTPS──> nginx (80/443) ──> uvicorn on 127.0.0.1:8000 (1 worker)
                                         └─> LLM harvester service on 127.0.0.1:8010
```

Only nginx is reachable from outside; the app itself listens on localhost.

Placeholders used below: `<user>` (login on the server), `<server>` (its host name
or IP), `<domain>` (public name, e.g. `lter-life-harvester.qcdis.org`).

---

## 1. Get the code onto the server

```bash
ssh <user>@<server>
git clone https://github.com/LTER-LIFE/LTER-LIFE-MetadataHarvester.git ~/harvester
cd ~/harvester
python3 --version                      # 3.11 or newer
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## 2. Configure

Copy the example settings and fill in the real values. `.env` is git-ignored and
must never be committed.

```bash
cp .env.example .env
nano .env
```

The LLM enrichment points at the LLM harvester service on the same server:

```
LLM_HARVESTER_BASE_URL=http://127.0.0.1:8010
LLM_HARVESTER_API_KEY=<key>
LLM_HARVESTER_MODEL=<model name>
```

Check that the app starts with this configuration:

```bash
python -c "import api; print('ok')"
```

## 3. Run as a service (systemd)

Edit `User` and the paths in `deploy/harvester.service` to match the server, then:

```bash
sudo cp deploy/harvester.service /etc/systemd/system/harvester.service
sudo systemctl daemon-reload
sudo systemctl enable --now harvester
systemctl status harvester --no-pager
journalctl -u harvester -f             # live logs; Ctrl-C to stop
```

The unit runs `uvicorn api:app --host 127.0.0.1 --port 8000 --workers 1
--proxy-headers --forwarded-allow-ips=*` and restarts the app if it crashes.

## 4. Public domain and HTTPS (nginx + Let's Encrypt)

1. Point the domain at the server with a DNS `A` record and wait until
   `dig +short <domain>` returns the server's IP.
2. Make sure nothing else uses ports 80/443 (`sudo ss -ltnp | grep -E ':80 |:443 '`
   should show only nginx, or nothing).
3. Install nginx and the site config:

   ```bash
   sudo apt update && sudo apt install -y nginx certbot python3-certbot-nginx
   sudo cp deploy/nginx-harvester.conf /etc/nginx/sites-available/harvester
   sudo ln -s /etc/nginx/sites-available/harvester /etc/nginx/sites-enabled/
   sudo nginx -t && sudo systemctl reload nginx
   ```

4. Open 80/443 in the firewall (and in the cloud provider's security group), then
   request the certificate:

   ```bash
   sudo ufw allow 'Nginx Full'
   sudo certbot --nginx -d <domain> --redirect -m <email> --agree-tos
   ```

   Certificates renew automatically (`systemctl list-timers | grep certbot`).

5. Keep port 8000 closed to the outside: only nginx should face the internet.

## 5. Ship a new version

```bash
ssh <user>@<server>
cd ~/harvester
git pull
source .venv/bin/activate
pip install -r requirements.txt
sudo systemctl restart harvester
```

## 6. Check it works

- `https://<domain>` loads with a valid certificate, and `http://` redirects to `https://`.
- Pick a source (e.g. Zenodo), set Max records to 20 and run a harvest.
- Try **Enrich with LLM** (needs the LLM harvester service running on `127.0.0.1:8010`).

## Notes

- Keep uvicorn at **one worker**: job state is held in memory.
- `jsonld/`, `jsonld_records.zip` and similar files are regenerated on every run.
  Set `HARVESTER_OUTPUT_DIR` to keep them outside the code folder.
- The LLM harvester service is separate and is not managed by `harvester.service`.
