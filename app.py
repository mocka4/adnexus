import os, sqlite3, uuid, json, hashlib
from datetime import datetime, timedelta
from functools import wraps
from flask import (Flask, g, request, redirect, url_for, session,
                   render_template, jsonify, send_from_directory, abort)
from werkzeug.utils import secure_filename

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "adnexus-dev-secret-change-me")
app.config["UPLOAD_FOLDER"] = "uploads"
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024  # 2MB

DB = "adnexus.db"
ALLOWED_EXT = {"png", "jpg", "jpeg", "gif", "webp"}

@app.after_request
def add_cors(response):
    response.headers['Access-Control-Allow-Origin'] = '*'
    response.headers['Access-Control-Allow-Headers'] = 'Content-Type'
    return response

# ── Database ─────────────────────────────────────────────────────────────────

def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA journal_mode=WAL")
    return g.db

@app.teardown_appcontext
def close_db(e=None):
    db = g.pop("db", None)
    if db: db.close()

def init_db():
    db = sqlite3.connect(DB)
    db.row_factory = sqlite3.Row
    db.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        email TEXT UNIQUE NOT NULL,
        password TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'advertiser',  -- admin/advertiser/publisher
        name TEXT,
        balance REAL DEFAULT 0.0,
        created_at TEXT DEFAULT (datetime('now'))
    );
    CREATE TABLE IF NOT EXISTS sites (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        publisher_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        url TEXT NOT NULL,
        zone_key TEXT UNIQUE NOT NULL,
        status TEXT DEFAULT 'pending',  -- pending/approved/suspended
        earnings REAL DEFAULT 0.0,
        created_at TEXT DEFAULT (datetime('now')),
        FOREIGN KEY(publisher_id) REFERENCES users(id)
    );
    CREATE TABLE IF NOT EXISTS campaigns (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        advertiser_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        target_url TEXT NOT NULL,
        budget REAL NOT NULL DEFAULT 0.0,
        spent REAL DEFAULT 0.0,
        cpc REAL DEFAULT 0.10,
        cpm REAL DEFAULT 1.00,
        pricing TEXT DEFAULT 'cpc',  -- cpc/cpm
        status TEXT DEFAULT 'pending',  -- pending/active/paused/completed
        start_date TEXT,
        end_date TEXT,
        created_at TEXT DEFAULT (datetime('now')),
        FOREIGN KEY(advertiser_id) REFERENCES users(id)
    );
    CREATE TABLE IF NOT EXISTS creatives (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        campaign_id INTEGER NOT NULL,
        image_path TEXT NOT NULL,
        alt_text TEXT,
        width INTEGER DEFAULT 728,
        height INTEGER DEFAULT 90,
        status TEXT DEFAULT 'pending',  -- pending/approved/rejected
        created_at TEXT DEFAULT (datetime('now')),
        FOREIGN KEY(campaign_id) REFERENCES campaigns(id)
    );
    CREATE TABLE IF NOT EXISTS impressions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        creative_id INTEGER NOT NULL,
        site_id INTEGER NOT NULL,
        ip_hash TEXT,
        user_agent TEXT,
        ts TEXT DEFAULT (datetime('now')),
        FOREIGN KEY(creative_id) REFERENCES creatives(id),
        FOREIGN KEY(site_id) REFERENCES sites(id)
    );
    CREATE TABLE IF NOT EXISTS clicks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        creative_id INTEGER NOT NULL,
        site_id INTEGER NOT NULL,
        ip_hash TEXT,
        user_agent TEXT,
        ts TEXT DEFAULT (datetime('now')),
        FOREIGN KEY(creative_id) REFERENCES creatives(id),
        FOREIGN KEY(site_id) REFERENCES sites(id)
    );
    """)
    # Seed admin
    pw = hashlib.sha256("admin123".encode()).hexdigest()
    db.execute("INSERT OR IGNORE INTO users(email,password,role,name) VALUES(?,?,?,?)",
               ("admin@adnexus.io", pw, "admin", "Admin"))
    db.commit()
    db.close()

# ── Helpers ───────────────────────────────────────────────────────────────────

def hash_pw(pw): return hashlib.sha256(pw.encode()).hexdigest()

def allowed_file(fn):
    return "." in fn and fn.rsplit(".", 1)[1].lower() in ALLOWED_EXT

def login_required(role=None):
    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            if "user_id" not in session:
                return redirect(url_for("login"))
            if role and session.get("role") != role and session.get("role") != "admin":
                abort(403)
            return f(*args, **kwargs)
        return wrapper
    return decorator

def current_user():
    if "user_id" not in session: return None
    return get_db().execute("SELECT * FROM users WHERE id=?", (session["user_id"],)).fetchone()

def ip_hash():
    ip = request.headers.get("X-Forwarded-For", request.remote_addr).split(",")[0].strip()
    return hashlib.md5(ip.encode()).hexdigest()

# ── Auth ──────────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    if "user_id" in session:
        role = session.get("role")
        if role == "admin": return redirect(url_for("admin_dashboard"))
        if role == "publisher": return redirect(url_for("publisher_dashboard"))
        return redirect(url_for("advertiser_dashboard"))
    return render_template("landing.html")

@app.route("/login", methods=["GET","POST"])
def login():
    error = None
    if request.method == "POST":
        email = request.form.get("email","").strip()
        pw    = hash_pw(request.form.get("password",""))
        user  = get_db().execute("SELECT * FROM users WHERE email=? AND password=?", (email, pw)).fetchone()
        if user:
            session["user_id"] = user["id"]
            session["role"]    = user["role"]
            session["name"]    = user["name"] or user["email"]
            return redirect(url_for("index"))
        error = "Invalid email or password."
    return render_template("login.html", error=error)

@app.route("/register", methods=["GET","POST"])
def register():
    error = None
    if request.method == "POST":
        email = request.form.get("email","").strip()
        pw    = request.form.get("password","")
        name  = request.form.get("name","").strip()
        role  = request.form.get("role","advertiser")
        if role not in ("advertiser","publisher"): role = "advertiser"
        try:
            get_db().execute("INSERT INTO users(email,password,name,role) VALUES(?,?,?,?)",
                             (email, hash_pw(pw), name, role))
            get_db().commit()
            return redirect(url_for("login"))
        except sqlite3.IntegrityError:
            error = "Email already registered."
    return render_template("register.html", error=error)

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))

# ── Ad Serving ────────────────────────────────────────────────────────────────

@app.route("/serve/<zone_key>")
def serve_ad(zone_key):
    db = get_db()
    site = db.execute("SELECT * FROM sites WHERE zone_key=? AND status='approved'", (zone_key,)).fetchone()
    if not site:
        return jsonify({"ad": None}), 404

    now = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    today = datetime.utcnow().strftime("%Y-%m-%d")

    # Pick an active creative from a campaign with budget remaining
    creative = db.execute("""
        SELECT cr.*, c.target_url, c.pricing, c.cpc, c.cpm
        FROM creatives cr
        JOIN campaigns c ON cr.campaign_id = c.id
        WHERE cr.status='approved'
          AND c.status='active'
          AND c.spent < c.budget
          AND (c.start_date IS NULL OR c.start_date <= ?)
          AND (c.end_date   IS NULL OR c.end_date   >= ?)
        ORDER BY RANDOM() LIMIT 1
    """, (today, today)).fetchone()

    if not creative:
        return jsonify({"ad": None})

    # Log impression
    db.execute("INSERT INTO impressions(creative_id,site_id,ip_hash,user_agent) VALUES(?,?,?,?)",
               (creative["id"], site["id"], ip_hash(), request.user_agent.string[:200]))

    # Charge CPM
    if creative["pricing"] == "cpm":
        charge = creative["cpm"] / 1000
        db.execute("UPDATE campaigns SET spent=spent+? WHERE id=?", (charge, creative["campaign_id"]))
        rev = charge * 0.6
        db.execute("UPDATE sites SET earnings=earnings+? WHERE id=?", (rev, site["id"]))

    db.commit()

    click_url = url_for("ad_click", creative_id=creative["id"], site_id=site["id"],
                        dest=creative["target_url"], _external=True)

    return jsonify({
        "ad": {
            "image": url_for("uploaded_file", filename=creative["image_path"], _external=True),
            "click_url": click_url,
            "alt": creative["alt_text"] or "Advertisement",
            "width": creative["width"],
            "height": creative["height"]
        }
    })

@app.route("/click/<int:creative_id>/<int:site_id>")
def ad_click(creative_id, site_id):
    dest = request.args.get("dest", "/")
    db = get_db()

    # Dedup by ip+creative within 10 min
    recent = db.execute("""
        SELECT id FROM clicks WHERE creative_id=? AND ip_hash=?
        AND ts >= datetime('now','-10 minutes')
    """, (creative_id, ip_hash())).fetchone()

    if not recent:
        db.execute("INSERT INTO clicks(creative_id,site_id,ip_hash,user_agent) VALUES(?,?,?,?)",
                   (creative_id, site_id, ip_hash(), request.user_agent.string[:200]))
        cr = db.execute("SELECT c.* FROM creatives cr JOIN campaigns c ON cr.campaign_id=c.id WHERE cr.id=?",
                        (creative_id,)).fetchone()
        if cr and cr["pricing"] == "cpc":
            charge = cr["cpc"]
            db.execute("UPDATE campaigns SET spent=spent+? WHERE id=?", (charge, cr["id"]))
            rev = charge * 0.6
            db.execute("UPDATE sites SET earnings=earnings+? WHERE id=?", (rev, site_id))
        db.commit()

    return redirect(dest)

# ── Advertiser ────────────────────────────────────────────────────────────────

@app.route("/advertiser")
@login_required(role="advertiser")
def advertiser_dashboard():
    db = get_db()
    u = current_user()
    campaigns = db.execute("SELECT * FROM campaigns WHERE advertiser_id=? ORDER BY created_at DESC", (u["id"],)).fetchall()
    stats = db.execute("""
        SELECT COUNT(DISTINCT i.id) as impressions, COUNT(DISTINCT cl.id) as clicks
        FROM campaigns c
        LEFT JOIN creatives cr ON cr.campaign_id=c.id
        LEFT JOIN impressions i  ON i.creative_id=cr.id
        LEFT JOIN clicks cl      ON cl.creative_id=cr.id
        WHERE c.advertiser_id=?
    """, (u["id"],)).fetchone()
    return render_template("advertiser_dashboard.html", user=u, campaigns=campaigns, stats=stats)

@app.route("/advertiser/campaign/new", methods=["GET","POST"])
@login_required(role="advertiser")
def new_campaign():
    u = current_user()
    error = None
    if request.method == "POST":
        name   = request.form.get("name","").strip()
        url    = request.form.get("target_url","").strip()
        budget = float(request.form.get("budget",0))
        pricing= request.form.get("pricing","cpc")
        cpc    = float(request.form.get("cpc", 0.10))
        cpm    = float(request.form.get("cpm", 1.00))
        start  = request.form.get("start_date") or None
        end    = request.form.get("end_date") or None

        if not name or not url or budget <= 0:
            error = "Name, URL and budget are required."
        elif u["balance"] < budget:
            error = f"Insufficient balance. Your balance: ${u['balance']:.2f}"
        else:
            db = get_db()
            db.execute("UPDATE users SET balance=balance-? WHERE id=?", (budget, u["id"]))
            db.execute("""INSERT INTO campaigns(advertiser_id,name,target_url,budget,pricing,cpc,cpm,start_date,end_date,status)
                          VALUES(?,?,?,?,?,?,?,?,?,'pending')""",
                       (u["id"], name, url, budget, pricing, cpc, cpm, start, end))
            db.commit()
            return redirect(url_for("advertiser_dashboard"))
    return render_template("new_campaign.html", user=u, error=error)

@app.route("/advertiser/campaign/<int:cid>")
@login_required(role="advertiser")
def campaign_detail(cid):
    db = get_db()
    u  = current_user()
    c  = db.execute("SELECT * FROM campaigns WHERE id=? AND advertiser_id=?", (cid, u["id"])).fetchone()
    if not c: abort(404)
    creatives = db.execute("SELECT * FROM creatives WHERE campaign_id=?", (cid,)).fetchall()
    stats = db.execute("""
        SELECT cr.id, COUNT(DISTINCT i.id) as imps, COUNT(DISTINCT cl.id) as clicks
        FROM creatives cr
        LEFT JOIN impressions i ON i.creative_id=cr.id
        LEFT JOIN clicks cl ON cl.creative_id=cr.id
        WHERE cr.campaign_id=? GROUP BY cr.id
    """, (cid,)).fetchall()
    stats_map = {r["id"]: r for r in stats}
    return render_template("campaign_detail.html", user=u, campaign=c, creatives=creatives, stats_map=stats_map)

@app.route("/advertiser/campaign/<int:cid>/upload", methods=["POST"])
@login_required(role="advertiser")
def upload_creative(cid):
    db = get_db()
    u  = current_user()
    c  = db.execute("SELECT * FROM campaigns WHERE id=? AND advertiser_id=?", (cid, u["id"])).fetchone()
    if not c: abort(404)
    f = request.files.get("image")
    if f and allowed_file(f.filename):
        fn = secure_filename(f"{uuid.uuid4().hex}_{f.filename}")
        f.save(os.path.join(app.config["UPLOAD_FOLDER"], fn))
        alt = request.form.get("alt_text","")
        db.execute("INSERT INTO creatives(campaign_id,image_path,alt_text) VALUES(?,?,?)", (cid, fn, alt))
        db.commit()
    return redirect(url_for("campaign_detail", cid=cid))

@app.route("/advertiser/topup", methods=["POST"])
@login_required(role="advertiser")
def topup():
    amount = float(request.form.get("amount", 0))
    if 1 <= amount <= 10000:
        db = get_db()
        db.execute("UPDATE users SET balance=balance+? WHERE id=?", (amount, session["user_id"]))
        db.commit()
    return redirect(url_for("advertiser_dashboard"))

# ── Publisher ─────────────────────────────────────────────────────────────────

@app.route("/publisher")
@login_required(role="publisher")
def publisher_dashboard():
    db = get_db()
    u  = current_user()
    sites = db.execute("SELECT * FROM sites WHERE publisher_id=? ORDER BY created_at DESC", (u["id"],)).fetchall()
    return render_template("publisher_dashboard.html", user=u, sites=sites)

@app.route("/publisher/site/new", methods=["POST"])
@login_required(role="publisher")
def new_site():
    name = request.form.get("name","").strip()
    url  = request.form.get("url","").strip()
    if name and url:
        key = uuid.uuid4().hex[:16]
        db = get_db()
        db.execute("INSERT INTO sites(publisher_id,name,url,zone_key) VALUES(?,?,?,?)",
                   (session["user_id"], name, url, key))
        db.commit()
    return redirect(url_for("publisher_dashboard"))

@app.route("/publisher/site/<int:sid>")
@login_required(role="publisher")
def site_detail(sid):
    db = get_db()
    u  = current_user()
    site = db.execute("SELECT * FROM sites WHERE id=? AND publisher_id=?", (sid, u["id"])).fetchone()
    if not site: abort(404)
    stats = db.execute("""
        SELECT COUNT(DISTINCT i.id) as imps, COUNT(DISTINCT cl.id) as clicks
        FROM impressions i
        LEFT JOIN clicks cl ON cl.site_id=i.site_id AND cl.creative_id=i.creative_id
        WHERE i.site_id=?
    """, (sid,)).fetchone()
    daily = db.execute("""
        SELECT date(ts) as day, COUNT(*) as imps FROM impressions WHERE site_id=?
        GROUP BY day ORDER BY day DESC LIMIT 14
    """, (sid,)).fetchall()
    return render_template("site_detail.html", user=u, site=site, stats=stats, daily=daily)

# ── Admin ─────────────────────────────────────────────────────────────────────

@app.route("/admin")
@login_required(role="admin")
def admin_dashboard():
    db = get_db()
    users     = db.execute("SELECT * FROM users ORDER BY created_at DESC").fetchall()
    campaigns = db.execute("SELECT c.*, u.email FROM campaigns c JOIN users u ON c.advertiser_id=u.id ORDER BY c.created_at DESC").fetchall()
    sites     = db.execute("SELECT s.*, u.email FROM sites s JOIN users u ON s.publisher_id=u.id ORDER BY s.created_at DESC").fetchall()
    creatives = db.execute("SELECT cr.*, c.name as campaign_name FROM creatives cr JOIN campaigns c ON cr.campaign_id=c.id ORDER BY cr.created_at DESC").fetchall()
    stats     = db.execute("""
        SELECT
          (SELECT COUNT(*) FROM impressions) as total_imps,
          (SELECT COUNT(*) FROM clicks) as total_clicks,
          (SELECT COALESCE(SUM(spent),0) FROM campaigns) as total_spend,
          (SELECT COALESCE(SUM(earnings),0) FROM sites) as total_pub_earnings
    """).fetchone()
    return render_template("admin_dashboard.html", users=users, campaigns=campaigns,
                           sites=sites, creatives=creatives, stats=stats)

@app.route("/admin/approve/<string:kind>/<int:oid>", methods=["POST"])
@login_required(role="admin")
def admin_approve(kind, oid):
    db = get_db()
    status = request.form.get("status","approved")
    if kind == "campaign":
        db.execute("UPDATE campaigns SET status=? WHERE id=?", (status, oid))
    elif kind == "site":
        db.execute("UPDATE sites SET status=? WHERE id=?", (status, oid))
    elif kind == "creative":
        db.execute("UPDATE creatives SET status=? WHERE id=?", (status, oid))
    db.commit()
    return redirect(url_for("admin_dashboard"))

# ── Static uploads ────────────────────────────────────────────────────────────

@app.route("/uploads/<path:filename>")
def uploaded_file(filename):
    return send_from_directory(app.config["UPLOAD_FOLDER"], filename)

# ── Ad embed script ───────────────────────────────────────────────────────────

@app.route("/adnexus.js")
def embed_script():
    base = request.host_url.rstrip("/")
    js = f"""
(function(){{
  var zones = document.querySelectorAll('[data-adnexus-zone]');
  zones.forEach(function(el){{
    var key = el.getAttribute('data-adnexus-zone');
    fetch('{base}/serve/'+key)
      .then(function(r){{return r.json()}})
      .then(function(d){{
        if(!d.ad) return;
        var a = document.createElement('a');
        a.href = d.ad.click_url;
        a.target = '_blank';
        a.rel = 'noopener';
        var img = document.createElement('img');
        img.src = d.ad.image;
        img.alt = d.ad.alt;
        img.width = d.ad.width;
        img.height = d.ad.height;
        img.style.maxWidth='100%';
        a.appendChild(img);
        el.appendChild(a);
      }});
  }});
}})();
""".strip()
    return js, 200, {"Content-Type": "application/javascript"}

if __name__ == "__main__":
    os.makedirs("uploads", exist_ok=True)
    init_db()
    app.run(debug=True, port=5004)
