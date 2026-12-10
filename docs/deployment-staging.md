# TB Shield on staging

| | |
|---|---|
| Web MIS | https://istage.indevconsultancy.com/tbshield/ |
| API | https://istage.indevconsultancy.com/tbshield/api/v1 |
| Lab app (Android) | https://istage.indevconsultancy.com/tbshield/downloads/TB-Shield-Staging.apk |
| Prototype (unchanged) | https://istage.indevconsultancy.com/reach/ |
| Sign-in details | `deploy/staging-access.local.md` on the development Mac (not in Git) |

Use the address with the trailing slash (`/tbshield/`).

## What runs where (server `istage`, user `kedar`, no admin rights used)

| Part | Location | How it runs |
|---|---|---|
| Web pages (static) | `/var/www/html/istage.indevconsultancy.com/new/tbshield/` | Served by the existing Apache |
| Folder rules | `.htaccess` in that folder only | Sends `/tbshield/api/...` to the API on `127.0.0.1:8017`; security headers. The site's main `.htaccess` is not changed |
| API | `~/tbshield-app/backend/` (own Python virtual environment) | `systemctl --user` service `tbshield-api` |
| Database | `~/tbshield-app/mysql/` (program in `base/`, data in `data/`, settings `my.cnf`, root sign-in `root.cnf`) | `systemctl --user` service `tbshield-mysql`: a private **MySQL 8.4.13 LTS** on `127.0.0.1:3318` |
| Old database (stopped) | `~/tbshield-app/db/` | MariaDB 11.8 on port 3317, used until 25 Nov 2026; service `tbshield-db` stopped and disabled, data kept for rollback |
| Backups | `~/tbshield-app/backups/` (readable by `kedar` only) | MariaDB dump and the settings as they were before the switch |
| Settings and secrets | `~/tbshield-app/.env` (readable by `kedar` only) | |
| Uploaded X-rays and PDFs | `~/tbshield-app/uploads/` (outside the web folder) | |
| Logs | `~/tbshield-app/logs/api.log`, `mysql.log` | |

| Watchdog | `~/tbshield-app/tbshield-watchdog.sh` (copy in `deploy/watchdog/`) | `systemctl --user` timer `tbshield-watchdog`, every minute: restarts `tbshield-api` after 3 failed health checks in a row, starts `tbshield-mysql` if it is stopped, and logs the public HTTPS check to `logs/uptime.log` |

### The office front server
Outside visitors do not reach this server directly. HTTPS for every istage site is handled by the office front server **192.168.3.112** (Apache on Ubuntu), which passes requests on to this server's port 80. This server has no HTTPS of its own. On 25 Nov 2026 (evening) the front server was overloaded: connections to its port 443 queued and timed out, and its port 80 took 3–15 s, while TB Shield answered instantly. TB Shield sends it only about 5 requests a minute. Only the people who run 192.168.3.112 can fix that machine; `logs/uptime.log` records when it fails (`public_https=[000 …]`).

Lingering is enabled for the user, so `tbshield-mysql` and `tbshield-api` start again after a server reboot.

Both services use `Restart=always` (3 seconds, no limit). The server account `kedar` is shared with other apps; on 25 Nov 2026 at 12:49 IST the API was stopped by a signal from outside systemd (probably a `pkill uvicorn` while another app was restarted) and stayed down until this was changed. Stop it on purpose with `systemctl --user stop tbshield-api`, never with `kill`/`pkill`.

### Database engine on staging
Staging runs **MySQL 8.4.13** (the long-term-support line; 8.0 reached end of support in April 2026), as the specification asks. It was installed without admin rights:

- the official generic Linux archive `mysql-8.4.13.1-linux-glibc2.28-x86_64-minimal.tar.xz` from dev.mysql.com, MD5 checked against Oracle's published value;
- the one system library it needs and the server lacks, `libaio`, taken from Debian's own `libaio1t64` package (`apt-get download`, unpacked into `~/tbshield-app/mysql/lib`, found through `LD_LIBRARY_PATH` in the service).

Character set utf8mb4, collation `utf8mb4_0900_ai_ci`, time zone UTC, X Protocol off, listening on localhost only: the same settings as the development database.

On 25 Nov 2026 the data was moved from MariaDB with `deploy/copy_db.py` (schema made by the migrations, then every table copied and its row count compared: all 38 matched). The API was down for about 3 seconds. Afterwards the 73 server tests and the 31 end-to-end checks passed on MySQL.

To go back to MariaDB: restore `backups/env-before-mysql-*` to `.env` and `backups/tbshield-api.service.before-mysql` to `~/.config/systemd/user/tbshield-api.service`, then `systemctl --user daemon-reload`, `systemctl --user enable --now tbshield-db` and `systemctl --user restart tbshield-api`. Data entered after the switch would have to be copied back with `copy_db.py` the other way round.

## Everyday commands

Deploy the current code (backend + web pages), apply migrations, restart the API:

```bash
deploy/push_staging.sh
```

It sends only committed code. On the server, `deploy/remote_release.sh` then:

1. backs up the database, uploads, code, web pages and `.htaccess` to `~/tbshield-app/backups/release-<date>` and checks the backup is complete;
2. updates the database while the old code is still live. If this fails, it stops and no live file is changed;
3. puts the new files in place, restarts the API and checks it. If it does not answer, the previous files are put back.

It keeps running if the SSH connection drops. The version now on staging is in `~/tbshield-app/run/version`, and each release has a log in `~/tbshield-app/run/releases/`. Never downgrade the staging database: updates only add to it, and a downgrade deletes data. These backups contain personal data once real data is used; agree how long to keep them.

The app file is not part of this. Upload it to `downloads/` separately and keep the previous one in `backups/`.

End-to-end check of the deployed system:

```bash
backend/.venv/bin/python deploy/e2e_staging.py
```

On the server:

```bash
systemctl --user status tbshield-api tbshield-mysql
```

```bash
tail -f ~/tbshield-app/logs/api.log
```

```bash
LD_LIBRARY_PATH=~/tbshield-app/mysql/lib ~/tbshield-app/mysql/base/bin/mysql --defaults-extra-file=$HOME/tbshield-app/mysql/root.cnf tbshield
```

## Removing it completely
Nothing outside these places was changed, so removal is: stop and disable the user services, delete `~/tbshield-app/`, the three unit files in `~/.config/systemd/user/`, and the web folder `/var/www/html/istage.indevconsultancy.com/new/tbshield/`.

## Not set up on staging
- Regular backups of the staging database (sample data only; one dump was taken before the move to MySQL).
- WhatsApp, SMS, calling and Google Meet are not connected: messages are only saved, nothing is sent. On 30 November 2026, version `caacdcf` put the WhatsApp work on staging with sending off, and the webhook not switched on. It was switched on at 20:09 for incoming calls only (see `whatsapp-webhook.md`); the settings from before are in `~/tbshield-app/backups/env-before-webhook-20261130-200922`. Meet links are placeholders. Do not set WHATSAPP_MODE until W5 is finished and approved.
- One API process only: the rate-limit and replay counters are per process.

## Rebuild on 4 December 2026

On 3 December 2026 between 04:56 and 04:57 the whole folder `~/tbshield-app` was deleted. The shell history of the shared `kedar` account shows `rm -rf *` run in the home folder at that time, in a session working on other projects. The API and the database kept running from memory, so the site still answered, but a restart would have lost the database.

What was done on 4 December (10:08 to 10:36):

1. The files the running database still held open were copied out through `/proc` (`~/tbshield-rescue-20261204/rescue.sh`) and brought to the development Mac, with a second copy of the records taken through the API.
2. MySQL 8.4.13 was installed again from Oracle's archive (MD5 equal to the published value) with `libaio` from Debian's package, as before.
3. A trial database was started from the copy on another port. All 46 tables were sound.
4. The API was stopped at 10:33, a final copy was taken, exported with `mysqldump` and imported into a new, clean database. All 46 tables had the same record counts (6,248 in all), and the checksums of `beneficiary`, `voucher` and `message_log` were equal.
5. The old database was stopped and the new one started under the same service. The API was back at 10:35. Down time: about two and a half minutes.

Afterwards 41 of 41 release checks passed. Version on the server: `863132b`, database `b9f4e6a03c82`.

**What changed**

- New database passwords and a new `JWT_SECRET`: everyone has to sign in again, on the web and in the lab app. Account passwords are unchanged.
- `.env` was written again from the values kept on the development Mac. WhatsApp sending is **off** (`WHATSAPP_MODE=off`, `WHATSAPP_PROVIDER=none`) because the API key was lost with the folder. Kedar enters it with `deploy/set_whatsapp_key.sh`; then the mode goes back to `test` with `directapi`.
- The first backup of the rebuilt database is `backups/rescue-20261204-103307/tbshield.sql.gz`; a copy is on the development Mac.

**What was lost**

- Uploaded X-ray images, lab reports and beneficiary documents (`uploads/`): about 77 files. Their records are still in the database, but the files cannot be opened.
- All earlier release backups, the old logs (except `api.log`, which was rescued), the stopped MariaDB data and the `tbshield_test` database.

**To avoid this again:** the app lives in a shared account's home folder, so any `rm -rf *` there removes it. Ask IT for a separate account or a folder outside the shared home, and for a nightly copy of the database and `uploads/` to another machine.
