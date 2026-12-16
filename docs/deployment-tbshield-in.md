# Moving TB Shield to tbshield.in

Written 10 Dec 2026. A guide in plain language for putting TB Shield on the new server at **https://tbshield.in**, working the way it works on iStage today. Nothing here has been done yet.

---

## 1. The big picture

TB Shield is five pieces on the server, plus three things outside it.

**On the server**

| Piece | What it is | Where it comes from |
|---|---|---|
| 1. Web pages | The screens of the MIS (`web/` folder) | Your GitHub repo |
| 2. API | The Python program that does the work (`backend/` folder). The pages and the lab app talk to it | Your GitHub repo |
| 3. Database | MySQL 8.4 with all the records | The database dump |
| 4. Uploaded files | X-ray images, lab report PDFs, documents (about 90 files, 21 MB on iStage) | **Not in the dump.** Must be copied from iStage separately |
| 5. Settings file (`.env`) | Passwords, the web address, WhatsApp keys | Written new for the server (section 5) |

**Outside the server**

| Thing | Why it matters |
|---|---|
| A. The domain `tbshield.in` and its HTTPS certificate | Browsers and the lab app need `https://` |
| B. The lab app (APK) | The iStage address is built into the app. **A new APK must be built** for tbshield.in |
| C. The WhatsApp gateway | It sends patients' taps and delivery reports to an address. Today that address is **iStage**. It must be changed to tbshield.in by whoever manages the gateway (REACH or the gateway team) |

---

## 2. Decide these first

1. **Is tbshield.in replacing iStage, or a second copy?**
   Only **one** server may have WhatsApp switched on at a time. Two servers with the same keys and the same patients would send every reminder twice. Data also splits: a voucher made on one is not on the other.
   Recommended: tbshield.in **replaces** iStage. On the switch-over day iStage's WhatsApp is turned off and the coordinators move to the new address.

2. **`ENVIRONMENT=staging` or `production`?**
   Recommended: `staging` at first, the same as iStage. The reason:
   - iStage receives WhatsApp replies on a "keyed address", because the gateway cannot send a security header.
   - `production` refuses a keyed address on purpose, as a safety rule. With `production`, patients' taps would not arrive until the gateway sends a proper header.
   - Move to `production` when the gateway can do that.

3. **The server itself.** This guide assumes:
   - Ubuntu 22.04 or 24.04
   - `sudo` (admin) rights
   - Apache as the web server, because iStage uses Apache and its tested rules file can be reused

   If the server is different, tell me what it is.

4. **The address.** The site at the root, `https://tbshield.in/`, not in a sub-folder like `/tbshield/` on iStage. The pages already work at a root.

---

## 3. The order of work (switch-over plan)

| Step | When | Users affected? |
|---|---|---|
| Set up the server, domain, HTTPS, database, code, settings (sections 4–7) | Any time before | No |
| Load a **trial** copy of the data and test everything (section 8) | Any time before | No |
| Build the new lab app for tbshield.in (section 9) | Before switch-over | No |
| **Switch-over day:** stop iStage → take the **final** dump and copy of uploads → load them on tbshield.in → turn WhatsApp off on iStage, on on tbshield.in → ask the gateway to change the callback address → give everyone the new address and new app | About 1 hour | Yes, short stop |

Why a "final" dump: the dump you have is from 10 Dec 19:03. Anything entered on iStage after that is not in it.

---

## 4. Prepare the server (one time)

**4.1 Domain.** In the domain settings of tbshield.in, add an **A record** for `tbshield.in` pointing to the server's IP address. Add another for `www.tbshield.in`. It can take up to an hour to work.

**4.2 Programs.** On the server:

```bash
sudo apt update && sudo apt install -y apache2 python3.13 python3.13-venv git certbot python3-certbot-apache
```

```bash
sudo a2enmod proxy proxy_http rewrite headers ssl && sudo systemctl restart apache2
```

If `python3.13` is not found on Ubuntu 22.04, add the "deadsnakes" package source first (`sudo add-apt-repository ppa:deadsnakes/ppa`).

**MySQL 8.4:** install from Oracle's MySQL APT repository (dev.mysql.com/downloads/repo/apt), choosing "mysql-8.4-lts". Ubuntu's own `mysql-server` package is 8.0, which also works, but iStage and the project use 8.4.

**4.3 A separate account for TB Shield.** On iStage the app lived in a shared account, and on 3 Dec someone's `rm -rf *` deleted it. Give it its own account:

```bash
sudo adduser --disabled-password --gecos "" tbshield
```

---

## 5. Database

**5.1 Create the database and its own user** (not root). Choose a long random password and keep it safe:

```bash
sudo mysql -e "CREATE DATABASE tbshield CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci; CREATE USER 'tbshield'@'127.0.0.1' IDENTIFIED BY 'A-LONG-RANDOM-PASSWORD'; GRANT ALL ON tbshield.* TO 'tbshield'@'127.0.0.1';"
```

**5.2 Load the dump:**

```bash
gunzip -c TB-Shield-staging-db-XXXX.sql.gz | sudo mysql
```

Afterwards, check the database version. It must show `a3c5e7f91b20` (or newer, if more releases happen first):

```bash
sudo mysql -N tbshield -e "select version_num from alembic_version"
```

The dump keeps the user accounts and their passwords, so everyone signs in with the same password as on iStage.

---

## 6. Code and uploaded files

**6.1 Code**, as the `tbshield` user:

```bash
sudo -iu tbshield
```

```bash
git clone https://github.com/<your-account>/<your-repo>.git app && cd app/backend && python3.13 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

Use the branch `feature/whatsapp-w1-w4`. That is what iStage runs; `main` is older.

**6.2 Web pages.** Copy `web/` to the folder Apache serves, and put the rules file in it:

```bash
sudo mkdir -p /var/www/tbshield && sudo cp -r ~tbshield/app/web/. /var/www/tbshield/ && sudo cp ~tbshield/app/deploy/htaccess /var/www/tbshield/.htaccess
```

**One change in `.htaccess`:** it was written for the `/tbshield/` sub-folder on iStage. At the root of tbshield.in, change this line:

`<If "%{REQUEST_URI} !~ m#^/tbshield/api/#">` → `<If "%{REQUEST_URI} !~ m#^/api/#">`

**6.3 Uploaded files.** Make the folder `/home/tbshield/app/uploads` and copy into it the contents of `~/tbshield-app/uploads/` from iStage (I can make a zip of it). Without these, old X-rays and reports show in the lists but cannot be opened.

---

## 7. Settings, service and web server

**7.1 Settings file** `/home/tbshield/app/backend/.env` (only the `tbshield` user may read it: `chmod 600`):

```
DATABASE_URL=mysql+pymysql://tbshield:A-LONG-RANDOM-PASSWORD@127.0.0.1:3306/tbshield?charset=utf8mb4
JWT_SECRET=<new 64 random hex characters: python3 -c "import secrets;print(secrets.token_hex(32))">
ENVIRONMENT=staging
TRUSTED_PROXIES=127.0.0.1
WEB_ORIGINS=https://tbshield.in,https://www.tbshield.in
PUBLIC_PREFIX=
PUBLIC_BASE_URL=https://tbshield.in/api/v1
WEB_DIR=/var/www/tbshield
UPLOADS_DIR=/home/tbshield/app/uploads
TIMEZONE=Asia/Kolkata

# WhatsApp: start OFF. Switch on only on switch-over day (section 10)
WHATSAPP_MODE=off
WHATSAPP_PROVIDER=none
```

The API refuses to start if a setting is unsafe (weak secret, wrong address and so on), and says which one.

**7.2 Start the API automatically.** Create `/etc/systemd/system/tbshield-api.service`:

```
[Unit]
Description=TB Shield API
After=network.target mysql.service

[Service]
User=tbshield
WorkingDirectory=/home/tbshield/app/backend
Environment=RUN_JOBS=1
ExecStart=/home/tbshield/app/backend/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8017 --workers 1 --proxy-headers --forwarded-allow-ips=127.0.0.1 --no-server-header
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload && sudo systemctl enable --now tbshield-api
```

- `RUN_JOBS=1` runs the reminders, daily jobs and WhatsApp sender. Exactly **one** API process may run.
- Port 8017 is what the `.htaccess` rules point to.

**7.3 Apache site.** Create `/etc/apache2/sites-available/tbshield.conf`:

```
<VirtualHost *:80>
    ServerName tbshield.in
    ServerAlias www.tbshield.in
    DocumentRoot /var/www/tbshield
    <Directory /var/www/tbshield>
        AllowOverride All
        Require all granted
    </Directory>
    ProxyPreserveHost On
</VirtualHost>
```

```bash
sudo a2ensite tbshield && sudo systemctl reload apache2
```

**7.4 HTTPS** (free Let's Encrypt certificate, renews itself):

```bash
sudo certbot --apache -d tbshield.in -d www.tbshield.in --redirect
```

Use Let's Encrypt. The lab app only trusts Let's Encrypt's root certificates, for security. Another provider would need a new app build with that provider's roots.

---

## 8. Test before anyone uses it

1. Open https://tbshield.in/: the sign-in page appears.
2. Sign in with an iStage account and open each menu.
3. Open an old X-ray or report. That checks that the uploaded files were copied.
4. Generate a voucher for a test person; the QR picture shows.
5. Check the API is healthy:

```bash
curl -s https://tbshield.in/api/v1/health
```

The end-to-end check script (`deploy/e2e_staging.py`) is written for iStage. I can adapt it for tbshield.in.

---

## 9. The lab app

The current app talks to iStage, so it must be built again with the new address:

```bash
flutter build apk --release --dart-define=API_BASE=https://tbshield.in/api/v1
```

- Put the new APK in `/var/www/tbshield/downloads/` (any name ending in `.apk`; the newest one is served). Labs install it from `https://tbshield.in/api/v1/downloads/lab-app`, as on iStage.
- Every lab user installs the new app and signs in again; the old app keeps talking to iStage.
- For real use, sign it with the **release key** (not the development key used for iStage). The release key and its password are entered by you.

---

## 10. WhatsApp on switch-over day

Do these steps in this order:

1. **Turn WhatsApp off on iStage** (`WHATSAPP_MODE=off`, restart). This stops double messages.
2. **On tbshield.in**, add the WhatsApp settings to `.env`: mode `test`, provider `directapi`, the API URL, API key, business number and test numbers.
   - Copy them from iStage's `~/tbshield-app/backend/.env` yourself, server to server.
   - Do not paste them into chat, email or Git.
   - Make a **new** webhook secret and a **new** key for the callback address. Do not reuse iStage's.
3. **Ask the gateway (REACH or the gateway team) to change the callback address** from iStage to:
   `https://tbshield.in/api/v1/webhooks/whatsapp/<the new key>`
   Until this is done, outgoing messages go out, but patients' taps ("Taken", "Not taken") and delivery reports still go to iStage and are **not recorded** on tbshield.in.
4. Restart the API, then send one test message to a test number and tap a button. Check it appears in WhatsApp Logs.

---

## 11. Keep it safe after go-live

- **Nightly backup** of the database and `uploads/` to another machine. iStage had none, and that is how files were lost on 3 Dec. A simple cron job running `mysqldump` and `tar` every night is enough to start.
- **Releases:** our release script (`deploy/push_staging.sh`) is written for iStage. I can make the same for tbshield.in, with a backup before every update and automatic roll-back if the new version does not start.
- **Updates only go forward:** never load an older dump over a newer database.
- **Firewall:** only ports 22, 80 and 443 open. MySQL (3306) and the API (8017) must listen on 127.0.0.1 only.

---

## Checklist

- [ ] Decisions in section 2 made
- [ ] Domain points to the server
- [ ] Programs installed, `tbshield` account made
- [ ] Database created, trial dump loaded, version checked
- [ ] Code cloned (branch `feature/whatsapp-w1-w4`), packages installed
- [ ] Web pages copied, `.htaccess` line changed
- [ ] Uploaded files copied
- [ ] `.env` written, API service running
- [ ] Apache site and HTTPS working
- [ ] Tests in section 8 pass
- [ ] New lab app built and uploaded
- [ ] Switch-over: final dump and uploads loaded, iStage WhatsApp off, tbshield.in WhatsApp on, gateway address changed
- [ ] Nightly backups running
