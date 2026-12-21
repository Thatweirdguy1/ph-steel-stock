# DigitalOcean deployment

This guide deploys the existing Flask/SQLite application on a single Ubuntu 24.04 LTS Droplet using a persistent local disk. Start with the Basic shared-CPU 1 GB plan in Bangalore (`blr1`), and enable daily provider backups if approved. Review the current price before provisioning.

PH Steels has one authoritative stock database. During a cloud migration, retain the old server and a verified backup until the new service has been accepted.

## Prepare the server

Create the Droplet with SSH key authentication. Restrict SSH to administrator addresses and keep port 8765 inaccessible from the Internet. Allow outbound connections required by package updates and Cloudflare Tunnel.

On the new Ubuntu host, install the application at a reviewed Git revision. Substitute its commit SHA for `REVIEWED_COMMIT_SHA` in the checkout command.

```bash
sudo apt-get update
sudo apt-get install -y git python3 python3-venv
sudo useradd --system --user-group --home-dir /var/lib/ph-steels --shell /usr/sbin/nologin phsteels
sudo install -d -m 0755 /opt/ph-steels
sudo install -d -o phsteels -g phsteels -m 0700 /var/lib/ph-steels
sudo git clone https://github.com/Thatweirdguy1/ph-steel-stock.git /opt/ph-steels/src
sudo git -C /opt/ph-steels/src checkout --detach REVIEWED_COMMIT_SHA
sudo python3 -m venv /opt/ph-steels/venv
sudo /opt/ph-steels/venv/bin/python -m pip install -r /opt/ph-steels/src/requirements.txt
sudo install -m 0644 /opt/ph-steels/src/deploy/ph-steels.service /etc/systemd/system/ph-steels.service
sudo systemctl daemon-reload
```

## Restore and verify the stock

Take a consistent SQLite backup using `app.py backup` on the currently authoritative server. Transfer that file directly over authenticated SSH, keeping it in a private directory. Use a disposable working copy during rehearsal. At final cutover, pause writes to the original server and take a fresh snapshot. Keep the original snapshot for rollback.

With the destination service stopped, verify the transferred file and install it with `phsteels` ownership and mode `0600`. The commands below assume the transferred copy is `~/stock-snapshot.sqlite3` on the new host.

```bash
sudo install -o phsteels -g phsteels -m 0600 ~/stock-snapshot.sqlite3 /var/lib/ph-steels/stock.sqlite3
sudo -u phsteels /opt/ph-steels/venv/bin/python - <<'PY'
import sqlite3

with sqlite3.connect('/var/lib/ph-steels/stock.sqlite3') as db:
    assert db.execute('PRAGMA integrity_check').fetchone() == ('ok',)
    assert db.execute('SELECT count(*) FROM roles').fetchone() == (4,)
    for row in db.execute('SELECT register, count(*) FROM stock WHERE deleted=0 GROUP BY register'):
        print(*row)
    for name in ('audit', 'stock_holds', 'nill_requests', 'fields', 'imports'):
        print(name, db.execute(f'SELECT count(*) FROM {name}').fetchone()[0])
    db.execute('DELETE FROM sessions')
    db.execute('DELETE FROM previews')
    db.execute('DELETE FROM attempts')
PY
sudo systemctl enable --now ph-steels
sudo systemctl is-active ph-steels
curl -fsS -o /dev/null http://127.0.0.1:8765/login
```

Compare the counts, sold-out values, audit history, hold and approval records with the source snapshot. The service uses the restored role password hashes. Staff sign in again after migration.

## Browser access over HTTPS

For a public hostname such as a DuckDNS subdomain, point its DNS A record to the Droplet's public IPv4 address. Keep Waitress listening on loopback and terminate HTTPS with Nginx. The application itself authenticates users through its four access modes. Set the upstream Host to the assigned hostname, overwrite `X-Forwarded-For` with `$remote_addr` and set `X-Forwarded-Proto` to `https`. Enable HTTP-to-HTTPS redirection, an ACME HTTP challenge route, and automatic certificate renewal. The public origin must return the sign-in page for unauthenticated users, and all stock and administrative routes must require the appropriate role.

The [Nginx configuration](../deploy/ph-steels-public.conf) illustrates the direct HTTPS deployment. Substitute your hostname and certificate paths, initially enable only the HTTP server block, obtain a certificate using `certbot certonly --webroot -w /var/www/letsencrypt -d YOUR_HOSTNAME`, then enable the HTTPS block and reload Nginx. Install a certificate renewal deploy hook that reloads Nginx, enable `certbot.timer`, and verify renewal with `certbot renew --dry-run`.

### Optional email-restricted gateway

Use a domain or subdomain administered by the owner. Set up a Cloudflare Access self-hosted application for the exact hostname and grant access only to approved staff email addresses. Configure and validate the Access policy before publishing the tunnel route. Use [Cloudflare Tunnel](https://developers.cloudflare.com/tunnel/get-started/) with an HTTP origin at `http://127.0.0.1:8765`, preserving the public Host header. Enable [Access token validation at the tunnel](https://developers.cloudflare.com/tunnel/reference/origin-parameters/) for the protected hostname, and use HTTPS for the browser-facing connection. Keep the tunnel credentials outside Git.

Test an approved account and a denied account in separate browser sessions, then test staff sign-in, roles, filtering, exports and a disposable stock workflow from two networks. Browser users need only the private HTTPS link.

## Backups and cutover

Schedule private application-level SQLite snapshots using the existing backup command. Keep a verified off-host copy as well as provider backups. Periodically test restoration. For example, with the service running:

```bash
sudo -u phsteels mkdir -p /var/lib/ph-steels/backups
sudo -u phsteels env PH_DB=/var/lib/ph-steels/stock.sqlite3 \
  /opt/ph-steels/venv/bin/python /opt/ph-steels/src/app.py backup \
  --output "/var/lib/ph-steels/backups/stock-$(date -u +%Y%m%dT%H%M%SZ).sqlite3"
```

To automate the application backup every day at 02:00 IST, install and enable the supplied systemd timer. Review the backup directory periodically and retain the snapshots required by the inventory owner.

```bash
sudo install -m 0644 /opt/ph-steels/src/deploy/ph-steels-backup.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now ph-steels-backup.timer
sudo systemctl start ph-steels-backup.service
sudo systemctl list-timers ph-steels-backup.timer
```

After the final restore, compare stock and audit counts again and have the owner verify the new link. Keep the original server intact and prevent concurrent writes on both services. If rollback is needed after staff have written to the new service, first reconcile or restore those writes to the original host. Cancel old hosting only after the owner accepts the destination and its recovery procedure.

For later updates, take a backup, fetch and review the new Git revision, install requirements, restart the service and verify the login and registers. The SQLite file stays outside the source checkout.
