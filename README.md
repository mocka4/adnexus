# AdNexus — Self-Serve Ad Platform

A complete advertising network you own and control. Drop one embed snippet into any site and start serving ads.

## Features
- **Self-serve advertisers** — create CPC or CPM campaigns, upload image creatives, set budgets
- **Publisher embed** — one `<div>` + one `<script>` tag, ads load via fetch (no iframes)
- **Admin panel** — approve campaigns, sites, creatives; view network revenue
- **Click fraud protection** — IP-based 10-min dedup window
- **60/40 revenue split** — publishers earn 60% of ad spend automatically

## Quick Start (Termux)

```bash
pip install flask werkzeug gunicorn
python app.py
```

Visit `http://localhost:5000`

**Default admin login:**
- Email: `admin@adnexus.io`
- Password: `admin123`

## Deploy to Render

1. Push to GitHub
2. New Web Service → connect repo
3. Build: `pip install -r requirements.txt`
4. Start: `gunicorn app:app --workers 2 --bind 0.0.0.0:$PORT`
5. Add disk mount at `/opt/render/project/src` (for SQLite + uploads)
6. Set `SECRET_KEY` env var

## How to Embed Ads

Once your site is approved by admin, you get a zone key. Add to any page:

```html
<!-- Where you want the ad -->
<div data-adnexus-zone="YOUR_ZONE_KEY"></div>

<!-- Once before </body> -->
<script src="https://youradnexus.onrender.com/adnexus.js"></script>
```

## Flow

1. **Advertiser** registers → tops up balance → creates campaign → uploads creative
2. **Admin** approves campaign + creative
3. **Publisher** registers site → admin approves → gets embed code
4. Ads serve automatically, spend tracked, publisher earnings accumulate

## Revenue Model

- You keep 40% of all ad spend as platform revenue
- Publishers earn 60% per impression (CPM) or click (CPC)
- Add Stripe/PayFast for real payments; current top-up is demo mode

## Upgrading

- Swap SQLite for Postgres when traffic grows (change `DB` var to a psycopg2 connection)
- Add email verification via Flask-Mail
- Add Stripe for real payment processing
- Add targeting (geo, device, topic) to the ad serving query
# adnexus
# adnexus
