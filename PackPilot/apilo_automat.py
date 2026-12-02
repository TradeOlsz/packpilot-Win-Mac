import csv, io, unicodedata, re, sqlite3, sys, subprocess, json, time, os, shutil, urllib.request, urllib.parse, threading, queue, webbrowser, hashlib, textwrap
from html.parser import HTMLParser
import html
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox
import ttkbootstrap as tb
import customtkinter as ctk
from PIL import Image, ImageTk
from tkinter import ttk  # Native ttk tables and tabs; CustomTkinter provides rounded action buttons.

APP_DIR = Path.home() / "ApiloAutomat"
APP_DIR.mkdir(exist_ok=True)
DB_PATH = APP_DIR / "produkty.db"


def bundled_resource_path(name):
    """Locate a bundled resource in source runs and PyInstaller macOS app bundles."""
    candidates = [Path(__file__).resolve().parent / name]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / name)
    if sys.platform == "darwin" and getattr(sys, "frozen", False):
        # PyInstaller .app resources are stored in Contents/Resources.
        candidates.append(Path(sys.executable).resolve().parent.parent / "Resources" / name)
    return next((candidate for candidate in candidates if candidate.exists()), candidates[0])


def carrier_logo_path(name):
    """Find carrier artwork in source folders and frozen Windows/macOS builds.

    Assets are duplicated beside the source module intentionally: users often
    launch apilo_automat.py directly instead of using the packaged installer.
    """
    relative = Path("branding") / "carriers" / name
    module_dir = Path(__file__).resolve().parent
    candidates = [
        module_dir / relative,
        module_dir / "carriers" / name,
        Path.cwd() / relative,
        Path.cwd() / "carriers" / name,
    ]
    # Search all parent folders (project root, source/, extracted ZIP root).
    for parent in module_dir.parents:
        candidates.extend([parent / relative, parent / "carriers" / name])
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.extend([
            Path(meipass) / relative,
            Path(meipass) / "carriers" / name,
        ])
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.extend([
            exe_dir / relative,
            exe_dir / "carriers" / name,
            exe_dir.parent / "Resources" / relative,
            exe_dir.parent / "Frameworks" / relative,
        ])
    # macOS app bundle: Contents/Resources/branding/carriers
    if sys.platform == "darwin":
        for parent in Path(sys.executable).resolve().parents:
            if parent.name == "MacOS":
                candidates.append(parent.parent / "Resources" / relative)
                break
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            pass
    return candidates[0]


def open_local_path(path):
    """Open a local folder/file with the platform's default file manager."""
    path = str(path)
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", path])
        elif os.name == "nt":
            os.startfile(path)
        else:
            subprocess.Popen(["xdg-open", path])
        return True
    except Exception:
        return False


def chrome_profile_paths():
    """Return the default Chrome user-data directory for the current OS."""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Google" / "Chrome"
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "User Data"
    return Path.home() / ".config" / "google-chrome"


def chrome_executable_candidates():
    """Known Chrome executable locations for supported desktop platforms."""
    if sys.platform == "darwin":
        return [
            Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        ]
    if os.name == "nt":
        return [
            Path(r"C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"),
            Path(r"C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe"),
            Path.home() / r"AppData\\Local\\Google\\Chrome\\Application\\chrome.exe",
        ]
    return [
        Path("/usr/bin/google-chrome"),
        Path("/usr/bin/google-chrome-stable"),
        Path("/usr/bin/chromium"),
        Path("/usr/bin/chromium-browser"),
    ]


def open_chrome_url(url):
    """Open a URL in Google Chrome when available, otherwise use the system browser."""
    chrome = next((item for item in chrome_executable_candidates() if item.exists()), None)
    if chrome:
        subprocess.Popen([str(chrome), str(url)])
        return True
    return webbrowser.open(str(url))


def db():
    c = sqlite3.connect(DB_PATH)
    c.execute("""CREATE TABLE IF NOT EXISTS products(
        product_key TEXT, sku TEXT, ean TEXT, name TEXT,
        unit_weight REAL, updated_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    # Migrate older Apilo Automat databases in-place.
    cols = {row[1] for row in c.execute("PRAGMA table_info(products)").fetchall()}
    migrations = {
        "product_key": "TEXT",
        "sku": "TEXT",
        "ean": "TEXT",
        "name": "TEXT",
        "unit_weight": "REAL",
        "length_cm": "REAL",
        "width_cm": "REAL",
        "height_cm": "REAL",
        "package_class": "TEXT",
        "carrier_inpost": "TEXT",
        "carrier_orlen": "TEXT",
        "carrier_dpd": "TEXT",
        "carrier_dhl": "TEXT",
        "carrier_one_allegro": "TEXT",
        "carrier_pocztex": "TEXT",
        "updated_at": "TEXT"
    }
    for col, typ in migrations.items():
        if col not in cols:
            c.execute(f"ALTER TABLE products ADD COLUMN {col} {typ}")
    cols = {row[1] for row in c.execute("PRAGMA table_info(products)").fetchall()}
    # Carry values forward from the v1 schema (weight_kg / sku / ean).
    if "weight_kg" in cols:
        c.execute("UPDATE products SET unit_weight=weight_kg WHERE unit_weight IS NULL AND weight_kg IS NOT NULL")
    c.execute("""UPDATE products SET product_key =
        CASE WHEN sku IS NOT NULL AND TRIM(sku)<>'' THEN sku
             WHEN ean IS NOT NULL AND TRIM(ean)<>'' THEN 'EAN:' || ean
             ELSE 'NAME:' || COALESCE(name,'') END
        WHERE product_key IS NULL OR TRIM(product_key)=''""")
    # Avoid unique-index creation failing if a legacy DB has duplicate keys.
    c.execute("CREATE INDEX IF NOT EXISTS idx_products_product_key ON products(product_key)")
    c.execute("""CREATE TABLE IF NOT EXISTS learning_examples(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        carrier_family TEXT NOT NULL,
        composition_signature TEXT NOT NULL,
        chosen_dimension TEXT NOT NULL,
        order_id TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_learning_signature ON learning_examples(carrier_family, composition_signature)")
    c.execute("""CREATE TABLE IF NOT EXISTS manual_order_rules(
        carrier_family TEXT NOT NULL, composition_signature TEXT NOT NULL,
        weight REAL, dimension TEXT, updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(carrier_family, composition_signature)
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS composition_packaging_rules(
        composition_signature TEXT PRIMARY KEY,
        package_class TEXT NOT NULL,
        updated_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS product_packaging_rules(
        product_key TEXT PRIMARY KEY, package_class TEXT NOT NULL,
        carrier_inpost TEXT, carrier_orlen TEXT, carrier_dpd TEXT,
        carrier_dhl TEXT, carrier_one_allegro TEXT, carrier_pocztex TEXT,
        updated_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""")
    packaging_cols = {row[1] for row in c.execute("PRAGMA table_info(product_packaging_rules)").fetchall()}
    if "carrier_one_allegro" not in packaging_cols:
        c.execute("ALTER TABLE product_packaging_rules ADD COLUMN carrier_one_allegro TEXT")
    # Persistent local processing history. Successful orders are archived here;
    # failed orders remain in the active queue with their last error.
    c.execute("""CREATE TABLE IF NOT EXISTS order_processing(
        record_id TEXT PRIMARY KEY,
        order_id TEXT NOT NULL,
        signature TEXT NOT NULL,
        state TEXT NOT NULL,
        message TEXT DEFAULT '',
        snapshot_json TEXT NOT NULL,
        updated_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_order_processing_state ON order_processing(state, updated_at)")
    # Product research queue is internal only; confirmed results are saved automatically.
    # No approval dialog is shown during normal imports.
    c.execute("""CREATE TABLE IF NOT EXISTS product_research(
        product_key TEXT PRIMARY KEY, sku TEXT, ean TEXT, name TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending', results_json TEXT DEFAULT '[]',
        last_searched TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    product_cols = {row[1] for row in c.execute("PRAGMA table_info(products)").fetchall()}
    for col, typ in {"source_url":"TEXT", "source_title":"TEXT", "verified":"INTEGER DEFAULT 0", "weight_note":"TEXT", "weight_manual":"INTEGER DEFAULT 0", "dimensions_manual":"INTEGER DEFAULT 0", "package_class":"TEXT", "carrier_inpost":"TEXT", "carrier_orlen":"TEXT", "carrier_dpd":"TEXT", "carrier_dhl":"TEXT", "carrier_one_allegro":"TEXT", "carrier_pocztex":"TEXT"}.items():
        if col not in product_cols:
            c.execute(f"ALTER TABLE products ADD COLUMN {col} {typ}")
    # Legacy imports sometimes stored a missing SKU as an empty string.
    # Convert it to NULL so UNIQUE(sku) allows multiple products without SKU.
    c.execute("UPDATE products SET sku=NULL WHERE sku IS NOT NULL AND TRIM(sku)=''")

    c.commit()
    return c

def s(v):
    return "" if v is None else str(v).strip()

def order_signature(order):
    """Stable identity for one imported order revision (order number + contents)."""
    items=[]
    for it in order.get("items", []):
        items.append({
            "key": str(it.get("key") or it.get("sku") or it.get("ean") or it.get("name") or ""),
            "name": str(it.get("name") or ""),
            "qty": round(float(it.get("qty", 0) or 0), 4)
        })
    items.sort(key=lambda x: (x["key"], x["name"], x["qty"]))
    payload={"delivery": str(order.get("delivery", "")), "items": items}
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()

def processing_record_id(order_id, signature):
    return hashlib.sha256((str(order_id) + "\0" + str(signature)).encode("utf-8")).hexdigest()

def save_order_processing(order_id, order, state, message=""):
    signature=order_signature(order)
    record_id=processing_record_id(order_id, signature)
    snapshot=json.dumps(order, ensure_ascii=False)
    c=db()
    c.execute("""INSERT INTO order_processing(record_id,order_id,signature,state,message,snapshot_json,updated_at)
                 VALUES(?,?,?,?,?,?,CURRENT_TIMESTAMP)
                 ON CONFLICT(record_id) DO UPDATE SET
                 state=CASE WHEN order_processing.state='success' AND excluded.state='error'
                            THEN order_processing.state ELSE excluded.state END,
                 message=CASE WHEN order_processing.state='success' AND excluded.state='error'
                              THEN order_processing.message ELSE excluded.message END,
                 snapshot_json=CASE WHEN order_processing.state='success' AND excluded.state='error'
                                    THEN order_processing.snapshot_json ELSE excluded.snapshot_json END,
                 updated_at=CURRENT_TIMESTAMP""",
              (record_id, str(order_id), signature, state, str(message or ""), snapshot))
    c.commit(); c.close()
    return record_id

def get_order_processing(order_id, order):
    signature=order_signature(order)
    record_id=processing_record_id(order_id, signature)
    c=db()
    row=c.execute("SELECT state,message,updated_at FROM order_processing WHERE record_id=?",(record_id,)).fetchone()
    c.close()
    return (record_id, row) if row else (record_id, None)

def cleanup_expired_completed_orders():
    """Permanently remove completed-history rows older than 12 hours only."""
    c = db()
    cur = c.execute("""DELETE FROM order_processing
                       WHERE state IN ('success','success_review','success_review_critical')
                         AND updated_at <= datetime('now', '-12 hours')""")
    removed = cur.rowcount if cur.rowcount is not None else 0
    c.commit()
    c.close()
    return removed


def load_completed_orders():
    c=db()
    rows=c.execute("SELECT record_id,order_id,snapshot_json,message,updated_at,state FROM order_processing WHERE state IN ('success','success_review','success_review_critical') ORDER BY updated_at DESC").fetchall()
    c.close()
    out={}
    for record_id, order_id, snapshot, message, updated_at, state in rows:
        try: order=json.loads(snapshot)
        except Exception: continue
        out[record_id]={"id":order_id,"order":order,"message":message,"updated_at":updated_at,"state":state}
    return out

def num(v, default=0.0):
    try: return float(s(v).replace(",", "."))
    except: return default

def package_multiplier_from_name(name):
    """Read units contained in one sold product/set title.

    Supports common Apilo wording: 'zestaw 2 szt.', '12 sztuk',
    'CX XBrake 600ml x6', '400g kartusz x12 karton'.
    A leading order quantity is handled separately by the CSV quantity field.
    """
    t = (name or "").lower().replace(",", ".")
    patterns = [
        # Carton pack markers must be checked before a leading order/set quantity.
        r"\bkarton\s*[x×]\s*(\d+)\b",
        r"\bkarton\s+(\d+)\s*(?:szt|sztuk|sztuki)\b",
        # Generic offer multipliers in either direction: '6x product',
        # 'product x6', 'sztuk 6'. The order quantity from Apilo is multiplied later.
        r"^\s*(\d+)\s*[x×]\s*\S+",
        r"\b[x×]\s*(\d+)\s*(?:szt|sztuk|sztuki)?\s*$",
        r"\b(?:szt|sztuk|sztuki)\s+(\d+)\s*$",
        # Apilo product titles sometimes include the ordered multiplier at the start,
        # e.g. "6x Woda demineralizowana ... 5L".
        r"^\s*(\d+)\s*[x×]\s*(?=.*?(?:\b[45]\s*l\b|\b[45]000\s*ml\b))",
        # "ZESTAW x2 ... 500ml" is also a quantity marker; the word DUO
        # elsewhere in the title is a product feature, never a quantity marker.
        r"\bzestaw\s*[x×]\s*(\d+)\b",
        r"zestaw\s*(\d+)\s*(?:[x×]\s*)?(?:szt|sztuk|sztuki)\b",
        # Apilo titles often use "ZESTAW 2X ... 4L"; allow X directly
        # after the number (there is no word boundary between 2 and X).
        r"\bzestaw\s*(\d+)\s*[x×](?=\s|$)",
        # Apilo listings may write "ZESTAW 12 [product]" without the word "szt."
        r"\bzestaw\s*(\d+)(?=\s|$)",
        # Multipliers may be written in either direction around the unit marker:
        # "2x szt", "2 szt", "szt x2", "sztuki x 3".
        r"(?:^|\s)(\d+)\s*[x×]\s*szt(?:uk|uki)?\b",
        r"(?:^|\s)(\d+)\s*(?:szt|sztuk|sztuki)\b",
        r"\b(?:szt|sztuk|sztuki)\s*[x×]\s*(\d+)\b",
        r"(?:kartusz|tuba|butel\w*)[^,;]{0,35}?[x×]\s*(\d+)\b",
        r"[0-9]+(?:\.[0-9]+)?\s*(?:kg|g|ml|l)\b[^,;]{0,35}?[x×]\s*(\d+)\s*(?:karton|szt|sztuk)?\b",
        r"(?:^|\s)(\d+)\s*[x×]\s*(?:[0-9]+(?:\.[0-9]+)?\s*(?:kg|g|ml|l)\b)",
        r"(?:[0-9]+(?:\.[0-9]+)?\s*(?:kg|g|ml|l)\b)\s*[x×]\s*(\d+)\b",
    ]
    for pattern in patterns:
        m = re.search(pattern, t)
        if m:
            return max(1, int(m.group(1)))
    return 1


def physical_unit_count(name, quantity=1):
    """Number of physical pieces represented by a CSV line."""
    try:
        ordered = max(1, int(float(quantity or 1)))
    except (TypeError, ValueError):
        ordered = 1
    return package_multiplier_from_name(name) * ordered


def is_small_accessory_name(name):
    """Recognize known tiny accessories; never infer this from unknown names."""
    t = unicodedata.normalize("NFKD", (name or "").lower())
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    known_small = any(word in t for word in (
        "zawieszk", "wunder baum", "zapach", "odswiezacz", "odświeżacz",
        "air freshener", "car perfume", "perfum samochod", "perfum do auta",
        "recznik", "mikrofibr", "snieg", "śnieg",
        "rekawiczk", "glove", "szpachel", "klej", "glue", "adhesive", "epoksyd"
    ))
    silicone_seal_care = "silikon" in t and "uszczelek" in t
    return known_small or silicone_seal_care


def is_small_glue_name(name):
    """Recognize small glue/epoxy products that fit InPost A up to five units."""
    t = unicodedata.normalize("NFKD", (name or "").lower())
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    return any(token in t for token in (
        "klej", "glue", "adhesive", "epoksyd", "epoxy", "epoks"
    ))


def mixed_order_requires_c(items, liquid_4_5l=0, carton_count=0):
    """Return True for mixed orders that should be safely upsized to parcel C.

    Rules requested for warehouse packing:
    - Any 4-5 L canister together with another product line/unit => C.
    - CX80 XBrake 600 ml x12 (or larger) together with a grease carton => C.
    The rule is intentionally conservative and does not apply to a lone small item.
    """
    if not items:
        return False
    # Count distinct physical units represented by the order lines.
    physical_total = sum(physical_unit_count(it.get("name", ""), it.get("qty", 1)) for it in items)
    if liquid_4_5l >= 1 and physical_total > liquid_4_5l:
        return True
    has_xbrake_multipack = False
    has_grease_carton = False
    for it in items:
        title = unicodedata.normalize("NFKD", str(it.get("name", "")).lower())
        title = "".join(ch for ch in title if not unicodedata.combining(ch))
        qty = max(1, int(float(it.get("qty", 1) or 1)))
        multiplier = package_multiplier_from_name(title) * qty
        if ("xbrake" in title or "x brake" in title) and multiplier >= 12:
            has_xbrake_multipack = True
        grease_pack_marker = bool(re.search(r"(?:karton|(?:12|24)\s*[x×]\s*szt|[x×]\s*(?:12|24)\s*szt)", title))
        if ("smar" in title or "grease" in title) and (multiplier >= 12 or grease_pack_marker):
            has_grease_carton = True
    return has_xbrake_multipack and has_grease_carton


def is_small_glue_order(items):
    """True only when the order consists exclusively of 1–5 glue items."""
    if not items:
        return False
    count = 0
    for item in items:
        title = str(item.get("name", ""))
        if not is_small_glue_name(title):
            return False
        count += physical_unit_count(title, item.get("qty", 1))
    return 1 <= count <= 5


def is_tiny_scent_name(name):
    t = (name or "").lower().replace(",", ".")
    return bool(re.search(r"(?<![0-9])50\s*ml\b", t)) or any(
        token in t for token in (
            "zawieszka", "zawieszki", "wunder baum", "zapach",
            "odswiezacz", "odświeżacz", "air freshener", "car perfume",
            "perfum samochod", "perfum do auta"
        )
    )


def liquid_container_count_4_5l(name, quantity=1):
    """Count 4-5 L containers; pack rule is max four containers per parcel."""
    t = (name or "").lower().replace(",", ".")
    if not re.search(r"(?<![0-9])(?:4|5)\s*l\b|(?<![0-9])(?:4000|5000)\s*ml\b", t):
        return 0
    # A title multiplier describes the number of containers in one sold set.
    return physical_unit_count(name, quantity)

def carton_count_from_name(name, quantity=1):
    """Count shipping cartons separately from units inside a carton.

    '1x KARTON X12' means one carton containing 12 units, not 12 cartons.
    '2x KARTON X12' means two shipping cartons.
    """
    t = (name or "").lower().replace(",", ".")
    qty = max(1, int(float(quantity or 1)))
    # Grease multipacks such as '400g 12x sztuk' are one carton per ordered line.
    grease_pack = any(word in t for word in ("smar", "grease")) and package_multiplier_from_name(t) > 1 and bool(re.search(r"[x×]\s*szt", t))
    if grease_pack:
        return qty
    if "karton" not in t and "kartony" not in t and "kartonow" not in t:
        return 0
    # Leading '2x karton' is the number of cartons. 'karton x12' is pack size.
    leading = re.search(r"^\s*(\d+)\s*[x×]\s*karton\b", t)
    if leading:
        cartons = int(leading.group(1))
    else:
        plural = re.search(r"\b(\d+)\s+karton(?:y|ów|ow)\b", t)
        # 'karton x12' / 'karton 12x' describes units per carton, not carton count.
        cartons = int(plural.group(1)) if plural else 1
    return max(1, cartons) * qty


def diesel_skydd_carton_total_weight(name, quantity=1):
    """Black Arrow Diesel Skydd 1L multipacks: calculate every physical bottle.

    SKU identifies the bottle, not the offer pack size. The title multiplier
    determines how many bottles are in one offer; Apilo quantity is multiplied
    separately. Carrier limits are applied later and must not falsify this weight.
    """
    t = (name or "").lower()
    if not ("skydd" in t and "diesel" in t):
        return None
    pack_multiplier = package_multiplier_from_name(t)
    has_12_pack = bool(
        re.search(r"karton\s*[x×]\s*12\b", t)
        or re.search(r"\b12\s*[x×]\s*szt", t)
        or re.search(r"\b12\s+szt(?:uk|uki)?\b", t)
        or re.search(r"\b12\s*(?:butel(?:ek|ki)|szt\.)\b", t)
        or (pack_multiplier >= 12 and re.search(r"(?<![0-9])1\s*l\b|(?<![0-9])1000\s*ml\b", t))
    )
    if not has_12_pack:
        return None
    qty = max(1, int(float(quantity or 1)))
    leading = re.search(r"^\s*(\d+)\s*[x×]\s*karton\b", t)
    cartons_in_title = int(leading.group(1)) if leading else 1
    # One 1 L bottle weighs approximately 1 kg: x12 = 12 kg, x12 ordered twice = 24 kg.
    bottles_per_offer = 12 if ("karton" in t and pack_multiplier == 1) else max(12, pack_multiplier)
    return float(bottles_per_offer * cartons_in_title * qty)


def diesel_skydd_individual_total_weight(name, quantity=1):
    """Individually sold Black Arrow Diesel Skydd 1L bottles: 1 kg each.
    The x12 carton rule is handled separately and always takes precedence.
    """
    t = (name or "").lower().replace(",", ".")
    if not ("skydd" in t and "diesel" in t):
        return None
    # Do not apply the individual-bottle rule to carton/multipack titles.
    if "karton" in t or package_multiplier_from_name(t) >= 12 or re.search(r"\b12\s*[x×]\s*szt", t) or re.search(r"\b12\s+sztuk\b", t):
        return None
    if not re.search(r"(?<![0-9])1\s*l\b|(?<![0-9])1000\s*ml\b", t):
        return None
    qty = max(1, int(float(quantity or 1)))
    return float(qty)  # 1 L = 1 kg per separately sold bottle

def is_grease_cartridge(name):
    """True only for a clearly identified 400 g grease cartridge/tube.

    Do not apply the cartridge rule to tubs, cans, buckets or other weights.
    """
    t = (name or "").lower().replace(",", ".")
    grease = any(word in t for word in ("smar", "grease"))
    cartridge = any(word in t for word in ("kartusz", "kartusze", "kartusza", "kartuszy", "tuba", "tubie"))
    weight_400g = bool(re.search(r"(?<![0-9])400\s*g\b|(?<![0-9])0\.4\s*kg\b", t))
    return grease and cartridge and weight_400g and carton_count_from_name(t, 1) == 0 and package_multiplier_from_name(t) == 1


def grease_400g_pack_count(name, price=None):
    """Return physical 400 g grease cartridges per sold offer, using price bands.

    The user's confirmed shop rule for Mobilgrease XHP 222 400 g:
    26.90-29.90 PLN = single cartridge; 329.90-599.99 PLN = carton of 12;
    600 PLN or more = two cartons (24). Ambiguous prices are not guessed.
    """
    t = str(name or "").lower().replace(",", ".")
    if not (any(word in t for word in ("smar", "grease"))
            and re.search(r"(?<![0-9])400\s*g\b|(?<![0-9])0\.4\s*kg\b", t)):
        return None
    try:
        p = float(str(price or "").replace("PLN", "").replace("zł", "").replace(" ", "").replace(",", "."))
    except (TypeError, ValueError):
        return None
    if 26.90 <= p <= 29.90:
        return 1
    if 329.90 <= p < 600.00:
        return 12
    if p >= 600.00:
        return 24
    return None


def grease_cartridge_count(items):
    """Physical count of 400 g grease cartridges; price distinguishes pack sizes."""
    total = 0
    for item in items or []:
        per_offer = grease_400g_pack_count(item.get("name", ""), item.get("price"))
        if per_offer is None:
            continue
        total += per_offer * max(1, int(float(item.get("qty", 1) or 1)))
    return total


def volume_from_name(name):
    """Infer a practical kg value from an explicit mass/capacity in the title.

    For liquids, use the shop's simple 1 L ~= 1 kg rule. Explicit g/kg values
    are treated as mass. A recognized pack multiplier is applied to one sold
    offer (CSV order quantity is multiplied later by recalc()).
    """
    t = (name or "").lower().replace(",", ".")
    hits = re.findall(r"(?<![\d])([0-9]+(?:\.[0-9]+)?)\s*(kg|g|ml|l)\b", t)
    if not hits:
        return None
    vals = []
    for number, unit in hits:
        value = float(number)
        if unit in ("g", "ml"):
            value /= 1000.0
        vals.append(value)
    # Product titles can contain several specifications (e.g. model numbers
    # plus a capacity); use the largest explicit mass/capacity, not dimensions.
    amount = max(vals)
    multiplier = package_multiplier_from_name(t)
    result = amount * multiplier
    return round(result, 3) if result > 0 else None


def title_has_explicit_weight(name):
    """True when a title contains a usable kg/g/L/ml amount."""
    return volume_from_name(name) is not None

def count_20l_units(name, quantity=1):
    """Count separate 20-litre containers; every container needs its own label."""
    t = (name or "").lower().replace(",", ".")
    has_20l = bool(re.search(r"(?<![\d])20\s*l\b", t))
    if not has_20l:
        return 0
    return package_multiplier_from_name(t) * max(1, int(float(quantity or 1)))

def normalize_header(value):
    text = s(value).replace("\ufeff", "").strip().lower()
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[\s_\-]+", " ", text)
    return text.strip()

def detect_csv_delimiter(sample):
    candidates = [";", ",", "\t", "|"]
    try:
        return csv.Sniffer().sniff(sample, delimiters=";,\t|").delimiter
    except csv.Error:
        lines = [line for line in sample.splitlines()[:30] if line.strip()]
        scores = {}
        for delimiter in candidates:
            counts = [len(next(csv.reader([line], delimiter=delimiter))) for line in lines]
            useful = [count for count in counts if count > 1]
            scores[delimiter] = (len(useful), max(useful, default=0), len(set(useful)) == 1)
        return max(candidates, key=lambda d: scores[d])

def load_csv(path):
    # Read using a real CSV stream (newline='') so quoted fields containing
    # line breaks do not split records. Try common Apilo/Windows encodings.
    last_error = None
    raw = None
    for encoding in ("utf-8-sig", "cp1250", "latin-1"):
        try:
            with open(path, "r", encoding=encoding, newline="") as handle:
                raw = handle.read()
            break
        except UnicodeDecodeError as exc:
            last_error = exc
    if raw is None:
        raise ValueError("Nie można odczytać pliku CSV: " + str(last_error))

    sample = raw[:50000]
    delim = detect_csv_delimiter(sample)
    rows = list(csv.reader(io.StringIO(raw, newline=""), delimiter=delim, quotechar='"', strict=False))
    rows = [row for row in rows if any(s(cell) for cell in row)]
    if not rows:
        raise ValueError("Plik CSV jest pusty.")

    required = {
        "Nr zamówienia": {"nr zamowienia", "numer zamowienia", "id zamowienia", "order id", "order number"},
        "Nazwa produktu": {"nazwa produktu", "produkt", "product name", "item name"},
        "Ilość produktu": {"ilosc produktu", "ilosc", "quantity", "qty"},
        "SKU produktu": {"sku produktu", "sku", "product sku"},
        "EAN produktu": {"ean produktu", "ean", "barcode"},
        "Cena produktu": {"cena produktu", "cena", "price", "unit price", "cena brutto", "wartosc produktu", "wartosc brutto"},
        "Nazwa wysyłki": {"nazwa wysylki", "metoda dostawy", "sposob dostawy", "delivery method", "shipping method"}
    }
    header_row_index = None
    header_map = None
    best_score = -1
    for index, row in enumerate(rows[:100]):
        normalized = [normalize_header(cell) for cell in row]
        mapped = {}
        for canonical, aliases in required.items():
            for col_index, header in enumerate(normalized):
                if header in aliases:
                    mapped[canonical] = col_index
                    break
        score = (3 if "Nr zamówienia" in mapped else 0) + (3 if "Nazwa produktu" in mapped else 0) + len(mapped)
        if score > best_score:
            best_score, header_row_index, header_map = score, index, mapped
        if "Nr zamówienia" in mapped and "Nazwa produktu" in mapped:
            break
    if not header_map or "Nr zamówienia" not in header_map:
        raise ValueError("Nie znaleziono kolumny z numerem zamówienia. Wykryte nagłówki: " + " | ".join(s(x) for x in rows[0][:20]))
    if "Nazwa produktu" not in header_map:
        raise ValueError("Znaleziono numer zamówienia, ale nie znaleziono kolumny nazwy produktu.")

    headers = [s(x) for x in rows[header_row_index]]
    result = []
    for row_number, row in enumerate(rows[header_row_index + 1:], start=header_row_index + 2):
        if len(row) < len(headers):
            row = row + [""] * (len(headers) - len(row))
        item = {}
        for canonical, column_index in header_map.items():
            item[canonical] = s(row[column_index]) if column_index < len(row) else ""
        # Preserve all other columns for compatibility with future exports.
        for column_index, header in enumerate(headers):
            if header and header not in item and column_index < len(row):
                item[header] = s(row[column_index])
        item["_csv_row"] = row_number
        result.append(item)
    return result

def load_excel(path):
    ext=Path(path).suffix.lower()
    if ext==".xlsx":
        from openpyxl import load_workbook
        ws=load_workbook(path,read_only=True,data_only=True).active
        rows=list(ws.iter_rows(values_only=True))
    else:
        import xlrd
        sh=xlrd.open_workbook(path,on_demand=True).sheet_by_index(0)
        rows=[[sh.cell_value(r,c) for c in range(sh.ncols)] for r in range(sh.nrows)]
    hi=next((i for i,r in enumerate(rows) if "Nr zamówienia" in [s(x) for x in r]),None)
    if hi is None: raise ValueError("Nie znaleziono kolumny 'Nr zamówienia'.")
    headers=[s(x) for x in rows[hi]]
    out=[]
    for r in rows[hi+1:]:
        vals=[s(x) for x in r]
        if not any(vals): continue
        vals += [""]*max(0,len(headers)-len(vals))
        out.append(dict(zip(headers,vals[:len(headers)])))
    return out

class _SearchParser(HTMLParser):
    """Small standard-library parser for DuckDuckGo HTML search results."""
    def __init__(self):
        super().__init__(); self.items=[]; self._current=None; self._capture=None
    def handle_starttag(self, tag, attrs):
        attrs=dict(attrs)
        classes=attrs.get("class", "")
        if tag == "a" and "result__a" in classes:
            self._current={"title":"", "url":attrs.get("href", "")}
            self.items.append(self._current); self._capture="title"
        elif self._current is not None and tag in ("a", "div", "span") and "result__snippet" in classes:
            self._capture="snippet"
    def handle_endtag(self, tag):
        if tag == "a" and self._capture == "title": self._capture=None
        if tag in ("div", "span") and self._capture == "snippet": self._capture=None
    def handle_data(self, data):
        if self._current is not None and self._capture:
            key=self._capture
            self._current[key]=(self._current.get(key, "") + data).strip()

def search_product_web(query, limit=8):
    """Search public web results. Search results are suggestions, never auto-approved facts."""
    url="https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query)
    req=urllib.request.Request(url, headers={"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"})
    with urllib.request.urlopen(req, timeout=18) as response:
        html=response.read().decode("utf-8", "replace")
    parser=_SearchParser(); parser.feed(html)
    cleaned=[]
    for item in parser.items:
        link=item.get("url", "")
        if link.startswith("//"): link="https:"+link
        if "uddg=" in link:
            try: link=urllib.parse.parse_qs(urllib.parse.urlparse(link).query).get("uddg", [link])[0]
            except Exception: pass
        if link.startswith("http") and item.get("title"):
            cleaned.append({"title":item["title"], "url":link, "snippet":item.get("snippet", "")})
        if len(cleaned)>=limit: break
    return cleaned



class _PageTextParser(HTMLParser):
    """Extract visible text and product metadata from a product page."""
    def __init__(self):
        super().__init__(); self.parts=[]; self.meta={}; self._skip=0
    def handle_starttag(self, tag, attrs):
        attrs=dict(attrs)
        if tag in ("script", "style", "noscript"): self._skip += 1
        if tag == "meta":
            key=(attrs.get("property") or attrs.get("name") or "").lower()
            value=attrs.get("content", "")
            if key and value: self.meta[key]=value
    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self._skip: self._skip -= 1
    def handle_data(self, data):
        if not self._skip and data.strip(): self.parts.append(data.strip())

def _weight_candidates(text):
    """Return weights only when explicitly labelled as mass/weight, not capacity."""
    t=html.unescape(str(text or "")).replace("\xa0", " ")
    patterns=(
        r"(?:waga\s*(?:brutto|netto|produktu|opakowania)?|masa\s*(?:brutto|netto|produktu)?|weight)\s*[:：\-]?\s*(\d+(?:[.,]\d+)?)\s*(kg|g)\b",
        r"(?:gross\s*weight|net\s*weight)\s*[:：\-]?\s*(\d+(?:[.,]\d+)?)\s*(kg|g)\b",
    )
    found=[]
    for pat in patterns:
        for m in re.finditer(pat, t, re.I):
            value=float(m.group(1).replace(",", ".")); unit=m.group(2).lower()
            kg=value/1000 if unit=="g" else value
            if 0.001 <= kg <= 1000: found.append(round(kg,3))
    return found

def _fetch_product_page(url):
    if not url.startswith("https://") and not url.startswith("http://"): return ""
    req=urllib.request.Request(url, headers={"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"})
    with urllib.request.urlopen(req, timeout=6) as response:
        raw=response.read(900000).decode("utf-8", "replace")
    parser=_PageTextParser(); parser.feed(raw)
    meta_text=" ".join(parser.meta.values())
    return html.unescape(" ".join(parser.parts) + " " + meta_text + " " + raw[:250000])

def research_product_weight(row):
    """Search Allegro first, then other public sources; save reliable weights automatically."""
    name=s(row.get("Nazwa produktu")); sku=s(row.get("SKU produktu")); ean=s(row.get("EAN produktu"))
    if not name: return None
    identity = f'"{ean}"' if ean else (f'"{sku}"' if sku else f'"{name}"')
    queries = [f'site:allegro.pl {identity} {name} waga']
    # Broaden only if Allegro did not provide a usable result.
    queries.append((f'{identity} {name} waga produktu' if ean or sku else f'"{name}" waga produktu'))
    key=sku or ("EAN:"+ean if ean else "NAME:"+name)
    all_results=[]; candidates=[]
    for query in queries:
        try: results=search_product_web(query, limit=8)
        except Exception: results=[]
        for result in results:
            if result.get("url") not in {x.get("url") for x in all_results}:
                all_results.append(result)
        for result in results[:8]:
            url=result.get("url", "")
            try: page=_fetch_product_page(url)
            except Exception: page=result.get("snippet", "")
            combined=(result.get("title", "") + " " + result.get("snippet", "") + " " + page)
            # Exact barcode is the strongest identity check when available.
            if ean and ean not in combined:
                continue
            # Allegro listing titles often carry the quantity (e.g. 5L, 500ml, 1kg)
            # even when the page does not label it as a separate "weight" field.
            title_amount=volume_from_name(result.get("title", ""))
            if title_amount is not None:
                candidates.append((title_amount,url,result.get("title", ""),"tytuł oferty"))
            for weight in _weight_candidates(combined):
                candidates.append((weight,url,result.get("title", ""),"jawna waga na stronie"))
        # If Allegro has produced a strong exact-EAN result, don't dilute it with unrelated pages.
        if candidates and ean:
            break
    c=db(); c.execute("UPDATE product_research SET results_json=?,last_searched=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP WHERE product_key=?",(json.dumps(all_results,ensure_ascii=False),key)); c.commit(); c.close()
    if not candidates: return None
    if ean:
        chosen=candidates[0]
        confidence="dokładny EAN + waga/pojemność z oferty lub strony"
    else:
        # Without EAN, require two independent domains to agree on the same weight.
        buckets={}
        for item in candidates:
            w,u,title,kind=item; host=urllib.parse.urlparse(u).netloc.lower()
            if host: buckets.setdefault(host,[]).append(item)
        chosen_group=None
        for item in candidates:
            agreeing=[host for host,items in buckets.items() if any(abs(x[0]-item[0]) <= max(0.05,item[0]*0.05) for x in items)]
            if len(agreeing)>=2:
                chosen_group=[x for x in candidates if abs(x[0]-item[0]) <= max(0.05,item[0]*0.05)]
                break
        if not chosen_group: return None
        chosen=chosen_group[0]; confidence="zgodność wagi w dwóch niezależnych źródłach"
    weight,url,title,kind=chosen
    # Store only weight; dimensions remain unknown unless separately verified.
    c=db()
    values=(sku,ean,name,weight,url,title,1,"Automatycznie znaleziono: "+confidence,key)
    cur=c.execute("""UPDATE products SET sku=NULLIF(TRIM(?),''),ean=?,name=?,
                     unit_weight=CASE WHEN unit_weight IS NULL OR unit_weight<=0 THEN ? ELSE unit_weight END,
                     source_url=?,source_title=?,verified=CASE WHEN unit_weight IS NULL OR unit_weight<=0 THEN 1 ELSE verified END,
                     weight_note=CASE WHEN unit_weight IS NULL OR unit_weight<=0 THEN ? ELSE weight_note END,
                     updated_at=CURRENT_TIMESTAMP WHERE product_key=?""",values)
    if cur.rowcount == 0:
        c.execute("INSERT INTO products(product_key,sku,ean,name,unit_weight,source_url,source_title,verified,weight_note,weight_manual,dimensions_manual,updated_at) VALUES(?,NULLIF(?,''),?,?,?,?,?,?,?,0,0,CURRENT_TIMESTAMP)",(key,sku,ean,name,weight,url,title,1,"Automatycznie znaleziono: "+confidence))
    # Weight research alone is not enough to approve a new product: if its
    # dimensions/package class are unknown, leave it in the knowledge queue.
    c.execute("UPDATE product_research SET status='pending',updated_at=CURRENT_TIMESTAMP WHERE product_key=?",(key,)); c.commit(); c.close()
    return {"weight":weight,"source":url,"confidence":confidence}


def save_estimated_product_record(row, estimated_weight, source_note):
    """Persist an unverified estimate so the product is visible in the product database.
    Never overwrite an existing non-empty/manual product weight.
    """
    name=s(row.get("Nazwa produktu")); sku=s(row.get("SKU produktu")); ean=s(row.get("EAN produktu"))
    if not name:
        return
    key=sku or ("EAN:"+ean if ean else "NAME:"+name)
    c=db()
    existing=c.execute("SELECT rowid,unit_weight FROM products WHERE product_key=? LIMIT 1",(key,)).fetchone()
    if existing:
        if existing[1] is None:
            c.execute("UPDATE products SET sku=NULLIF(TRIM(?),''),ean=?,name=?,unit_weight=?,weight_note=?,updated_at=CURRENT_TIMESTAMP WHERE rowid=? AND COALESCE(weight_manual,0)=0",
                      (sku,ean,name,float(estimated_weight),source_note,existing[0]))
    else:
        c.execute("""INSERT INTO products(product_key,sku,ean,name,unit_weight,weight_note,updated_at)
                     VALUES(?,NULLIF(?,''),?,?,?, ?,CURRENT_TIMESTAMP)""",
                  (key,sku,ean,name,float(estimated_weight),source_note))
    c.commit(); c.close()


def enqueue_product_research(row):
    name=s(row.get("Nazwa produktu")); sku=s(row.get("SKU produktu")); ean=s(row.get("EAN produktu"))
    if not name: return False
    # Products with an explicit amount in the title (e.g. 1L, 4L, 500ml,
    # 400g, 1kg) already have a usable weight estimate and do not belong
    # in the manual "to complete" queue.
    if title_has_explicit_weight(name):
        return False
    key=sku or ("EAN:"+ean if ean else "NAME:"+name)
    c=db()
    exists=c.execute("""SELECT 1 FROM products WHERE (product_key=? OR (?<>'' AND ean=?))
                      AND (package_class IS NOT NULL OR (length_cm IS NOT NULL AND width_cm IS NOT NULL AND height_cm IS NOT NULL)) LIMIT 1""",(key,ean,ean)).fetchone()
    if not exists:
        exists=c.execute("""SELECT 1 FROM product_packaging_rules WHERE product_key=?
                           AND (package_class IS NOT NULL OR carrier_inpost IS NOT NULL OR carrier_orlen IS NOT NULL
                                OR carrier_dpd IS NOT NULL OR carrier_dhl IS NOT NULL OR carrier_pocztex IS NOT NULL)""",(key,)).fetchone()
    if not exists:
        c.execute("""INSERT INTO product_research(product_key,sku,ean,name,status)
                     VALUES(?,?,?,?,'pending') ON CONFLICT(product_key) DO UPDATE SET
                     sku=CASE WHEN excluded.sku<>'' THEN excluded.sku ELSE product_research.sku END,
                     ean=CASE WHEN excluded.ean<>'' THEN excluded.ean ELSE product_research.ean END,
                     name=excluded.name, updated_at=CURRENT_TIMESTAMP""",(key,sku,ean,name))
    c.commit(); c.close()
    return not bool(exists)

def product_key_from_row(row):
    sku=s(row.get("SKU produktu")); ean=s(row.get("EAN produktu")); name=s(row.get("Nazwa produktu"))
    return sku or ("EAN:"+ean if ean else "NAME:"+name)


def get_product_packaging_rule(product_key):
    c=db()
    row=c.execute("SELECT package_class,carrier_inpost,carrier_orlen,carrier_dpd,carrier_dhl,carrier_pocztex FROM product_packaging_rules WHERE product_key=?",(product_key,)).fetchone()
    c.close()
    if not row:
        c=db(); row=c.execute("SELECT package_class,carrier_inpost,carrier_orlen,carrier_dpd,carrier_dhl,carrier_pocztex FROM products WHERE product_key=?",(product_key,)).fetchone(); c.close()
    if not row: return None
    return dict(zip(("package_class","inpost","orlen","dpd","dhl","pocztex"),row))


def carrier_dimension_from_class(package_class, delivery):
    d=(delivery or "").lower()
    if "inpost" in d:
        return package_class if package_class in ("A","B","C") else None
    return {"A":"30x20x5","B":"30x20x15","C":"30x30x30"}.get(package_class)


def mass_from_sku(sku):
    """Read explicit unit mass/capacity from SKU, e.g. .../0,4KG."""
    t=(sku or "").lower().replace(",", ".")
    hits=re.findall(r"(?<![0-9])([0-9]+(?:\.[0-9]+)?)\s*(kg|g|ml|l)(?![a-z])", t)
    if not hits:
        return None
    # SKU usually contains the physical unit size; use the last explicit mass token.
    number,unit=hits[-1]
    value=float(number)
    if unit in ("g","ml"):
        value/=1000.0
    return round(value,3) if value>0 else None


def package_count_for_sku_mass(name, quantity=1):
    """Multiply SKU's per-piece mass by pieces included in one sold carton/set."""
    try:
        ordered=max(1.0,float(quantity or 1))
    except (TypeError,ValueError):
        ordered=1.0
    multiplier=package_multiplier_from_name(name)
    return max(1.0,float(multiplier))*ordered


def get_saved_product(row):
    sku=s(row.get("SKU produktu")); ean=s(row.get("EAN produktu"))
    key=sku or ("EAN:"+ean if ean else "NAME:"+s(row.get("Nazwa produktu")))
    c=db()
    found=c.execute("SELECT unit_weight,length_cm,width_cm,height_cm,weight_manual,dimensions_manual FROM products WHERE product_key=?",(key,)).fetchone()
    if not found and sku:
        found=c.execute("SELECT unit_weight,length_cm,width_cm,height_cm,weight_manual,dimensions_manual FROM products WHERE sku=? AND sku<>'' LIMIT 1",(sku,)).fetchone()
    if not found and ean:
        found=c.execute("SELECT unit_weight,length_cm,width_cm,height_cm,weight_manual,dimensions_manual FROM products WHERE ean=? AND ean<>'' LIMIT 1",(ean,)).fetchone()
    name=s(row.get("Nazwa produktu"))
    if not found and name:
        # SKU/EAN may be absent or newly added in a later CSV. Exact product
        # name is the final stable fallback so manual corrections are reused.
        found=c.execute("SELECT unit_weight,length_cm,width_cm,height_cm,weight_manual,dimensions_manual FROM products WHERE lower(trim(name))=lower(trim(?)) LIMIT 1",(name,)).fetchone()
    c.close()
    vol=volume_from_name(name)
    sku_mass=mass_from_sku(sku)
    # A SKU such as ".../0,4KG" is the mass of one cartridge. If the offer title
    # says "12 szt karton", calculate the full sold carton as 12 x 0.4 kg.
    if vol is None and sku_mass is not None:
        pack_marked=bool(re.search(r"karton|\b\d+\s*(?:szt|sztuk|sztuki)\b|[x×]\s*\d+",name.lower()))
        vol=sku_mass*package_multiplier_from_name(name) if pack_marked else sku_mass
        vol=round(vol,3)
    if found:
        weight = found[0] if found[0] is not None else vol
        source = "RĘCZNIE ZATWIERDZONA WAGA — PRIORYTET" if found[0] is not None and len(found)>4 and found[4] else ("zapisana w bazie" if found[0] is not None else ("waga/pojemność odczytana z nazwy lub SKU" if vol is not None else "brak wagi"))
        return weight, found[1], found[2], found[3], source
    return vol, None, None, None, ("waga odczytana z SKU / szacunek z pojemności" if vol is not None else "brak wagi")


def automatic_inpost_guess(group):
    """Always return an A/B/C estimate when exact product dimensions are missing.
    The estimate is deliberately editable and the user's correction is learned.
    """
    items = group.get("items", [])
    names = [str(it.get("name", "")).lower() for it in items]
    # User-provided pattern: grease cartons and individual grease tubes are usually B.
    if any("smar" in name or "grease" in name for name in names):
        return "B", "szacunek: smary zwykle B"
    total_volume = 0.0
    found_volume = False
    for it in items:
        amount = it.get("unit")
        if amount is not None:
            total_volume += float(amount) * float(it.get("qty", 0) or 0)
            found_volume = True
    total_weight = float(group.get("weight", 0) or 0)
    if found_volume and total_volume >= 8.0:
        return "C", "szacunek: łączna rozpoznana pojemność co najmniej 8 l"
    if total_weight >= 15.0 or (found_volume and total_volume >= 12.0):
        return "C", "szacunek orientacyjny: duża masa lub pojemność"
    if found_volume and total_volume <= 0.5 and total_weight <= 1.5 and len(items) <= 2:
        return "A", "szacunek orientacyjny: małe, lekkie produkty"
    if found_volume and total_volume <= 2.0 and total_weight <= 3.0 and len(items) == 1:
        return "B", "szacunek orientacyjny: pojedynczy produkt"
    return "B", "szacunek domyślny: B; popraw jeśli będzie trzeba"


def normalized_delivery_compact(delivery):
    raw = str(delivery or "").lower().replace("ł", "l")
    normalized = unicodedata.normalize("NFKD", raw)
    normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]", "", normalized)


def is_allegro_mini_kurier24(delivery):
    compact = normalized_delivery_compact(delivery)
    return "minikurier24" in compact or "minikurier" in compact


def is_allegro_mini_przesylka(delivery):
    return "miniprzesylka" in normalized_delivery_compact(delivery)


def carrier_weight_limit(delivery):
    compact = normalized_delivery_compact(delivery)
    if "miniprzesylka" in compact:
        return 0.5
    if "pocztex" in compact and "kurier" in compact:
        return 20.0
    return 10.0


def is_automated_locker_delivery(delivery):
    """True only for parcel-locker/automated-machine services, not ordinary couriers."""
    raw = str(delivery or "").lower().replace("ł", "l")
    normalized = unicodedata.normalize("NFKD", raw)
    normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    compact = re.sub(r"[^a-z0-9]", "", normalized)
    # User's rule: InPost services are treated as Paczkomat; for other carriers
    # require the service name to explicitly identify an automated locker.
    has_automated_service = (
        is_allegro_mini_kurier24(delivery)
        or any(token in compact for token in (
            "paczkomat", "automat", "parcellocker", "locker", "automatodbioru"
        ))
    )
    # InPost is counted as a locker only when the delivery label identifies
    # Paczkomat/locker/automated service, not for an InPost courier service.
    return has_automated_service


def is_shipping_service_line(product_name):
    """Exclude carrier/delivery service rows globally, but preserve actual product names."""
    raw = str(product_name or "").strip().lower().replace("ł", "l")
    # Marketplace exports may prefix a service row with quantity, e.g. 2xAllegro Paczkomaty InPost.
    raw = re.sub(r"^\s*\d+(?:[.,]\d+)?\s*x\s*", "", raw)
    normalized = unicodedata.normalize("NFKD", raw)
    normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    compact = re.sub(r"[^a-z0-9]", "", normalized)

    # Any order line explicitly containing the word "kurier" is a delivery
    # service row, not a physical product. Exclude it globally before product
    # lookup, weight/dimension calculations, research and database writes.
    if "kurier" in normalized.split():
        return True

    # Exact carrier and shipping-service labels.
    exact_labels = {
        # Apilo may expose the delivery fee as a separate order line.
        # It is a charge/service, never a physical product.
        "kosztdostawy", "kosztdostawyinpost", "kosztdostawydpd",
        "kosztdostawydhl", "kosztdostawyorlen", "kosztdostawypocztex",
        "kosztwysylki", "kosztprzesylki", "kosztdostarczenia",
        "inpost", "orlen", "orlenpaczka", "dpd", "dhl", "pocztex",
        "oneallegro", "allegro", "allegropaczkomaty", "allegropaczkomatinpost",
        "allegropaczkomatyinpost", "paczkomatyinpost", "paczkomatallegro",
        "allegrokurier", "allegrokurierpocztex", "allegrokurierpocztexpobranie",
        "allegrokurierdpd", "allegrokurierdhl", "allegrokurierorlen",
        "allegrominikurier", "allegrominikurier24", "allegrominikurier24inpost",
        "allegrominiprzesylka", "minikurier", "minikurier24", "minikurier24inpost",
        "minikurierinpost", "miniprzesylka", "miniprzesylkainpost",
        "kurierpocztex", "kurierdpd", "kurierdhl", "kurierinpost", "kurierorlen",
        "uslugadostawy", "uslugawysylki",
    }
    if compact in exact_labels:
        return True

    # Prefixes for service labels with extra suffixes (e.g. COD, carrier name).
    service_prefixes = (
        "allegropaczkomat", "allegrokurier", "allegrominikurier",
        "allegrominiprzesylka", "paczkomatyinpost", "paczkomatinpost",
        "kurierpocztex", "kurierdpd", "kurierdhl", "kurierinpost", "kurierorlen",
        "pocztexkurier", "orlenpaczka", "inpostpaczkomat",
        "minikurier", "miniprzesylka",
    )
    if any(compact.startswith(prefix) for prefix in service_prefixes):
        return True

    # Recognize carrier followed by an explicit delivery-service term.
    if re.fullmatch(
        r"(?:inpost|orlen|dpd|dhl|pocztex)"
        r"(?:paczka|kurier|paczkomat(?:y)?|automat(?:y)?|parcel|locker)"
        r"(?:pobranie|cod)?",
        compact,
    ):
        return True
    return False


def carrier_family(delivery):
    d=(delivery or "").lower()
    return "inpost" if "inpost" in d else "other"

def composition_signature(group):
    # Signature is stable across order IDs and based on SKU/EAN/name key plus quantity.
    parts=[]
    for it in group.get("items",[]):
        qty=round(float(it.get("qty",0)),3)
        parts.append((str(it.get("key") or it.get("sku") or it.get("ean") or it.get("name")),qty))
    parts.sort()
    return json.dumps(parts,ensure_ascii=False,separators=(",",":"))

def get_manual_order_rule(group):
    c=db()
    row=c.execute("SELECT weight,dimension FROM manual_order_rules WHERE carrier_family=? AND composition_signature=?",
                  (carrier_family(group.get("delivery")),composition_signature(group))).fetchone()
    c.close()
    return row


def save_manual_order_rule(group, save_weight=True, save_dimension=True):
    """Persist only fields the operator actually changed in the order editor."""
    carrier = carrier_family(group.get("delivery"))
    signature = composition_signature(group)
    c = db()
    existing = c.execute(
        "SELECT weight, dimension FROM manual_order_rules WHERE carrier_family=? AND composition_signature=?",
        (carrier, signature)
    ).fetchone()
    old_weight, old_dimension = existing if existing else (None, None)
    weight_value = float(group.get("weight") or 0) if save_weight else old_weight
    dimension_value = str(group.get("dimension") or "") if save_dimension else old_dimension
    if save_weight or save_dimension:
        c.execute("""INSERT INTO manual_order_rules(carrier_family,composition_signature,weight,dimension,updated_at)
                     VALUES(?,?,?,?,CURRENT_TIMESTAMP)
                     ON CONFLICT(carrier_family,composition_signature) DO UPDATE SET
                     weight=excluded.weight, dimension=excluded.dimension, updated_at=CURRENT_TIMESTAMP""",
                  (carrier, signature, weight_value, dimension_value))
    items = group.get("items", [])
    if save_weight and len(items) == 1:
        it = items[0]
        qty = max(float(it.get("qty") or 1), 1.0)
        unit_weight = round(float(group.get("weight") or 0) / qty, 3)
        key = str(it.get("key") or it.get("sku") or it.get("ean") or it.get("name") or "")
        if key and unit_weight > 0:
            existing_product = c.execute("SELECT rowid FROM products WHERE product_key=? LIMIT 1", (key,)).fetchone()
            if existing_product:
                c.execute("UPDATE products SET unit_weight=?,weight_manual=1,updated_at=CURRENT_TIMESTAMP WHERE rowid=?",
                          (unit_weight, existing_product[0]))
            else:
                c.execute("""INSERT INTO products(product_key,sku,ean,name,unit_weight,weight_manual,updated_at)
                             VALUES(?,NULLIF(?,''),?,?,?,1,CURRENT_TIMESTAMP)""",
                          (key, str(it.get("sku") or ""), str(it.get("ean") or ""),
                           str(it.get("name") or ""), unit_weight))
    c.commit()
    c.close()


def remember_decision(group, order_id):
    c=db()
    c.execute("""INSERT INTO learning_examples(carrier_family,composition_signature,chosen_dimension,order_id)
                 VALUES(?,?,?,?)""",
              (carrier_family(group.get("delivery")),composition_signature(group),group.get("dimension",""),order_id))
    # A manual decision on a single product / one physical unit becomes a
    # product-level packing profile shared across carriers. Mixed orders are
    # deliberately NOT generalized to every item in the order.
    items=group.get("items",[])
    if len(items)==1 and physical_unit_count(items[0].get("name",""),items[0].get("qty",1))==1:
        it=items[0]; key=str(it.get("key") or it.get("sku") or it.get("ean") or it.get("name") or "")
        chosen=str(group.get("dimension","")).strip()
        carrier=(group.get("delivery") or "").lower()
        if "inpost" in carrier:
            package_class=chosen if chosen in ("A","B","C") else None
        else:
            package_class={"30x20x5":"A","30x20x15":"B","30x30x30":"C"}.get(chosen)
        if key and package_class:
            carrier_key=next((name for name in ("inpost","orlen","dpd","dhl","pocztex") if name in carrier),None)
            carrier_column=f"carrier_{carrier_key}" if carrier_key else None
            if carrier_column:
                c.execute(f"""INSERT INTO product_packaging_rules(product_key,package_class,{carrier_column},updated_at)
                             VALUES(?,?,?,CURRENT_TIMESTAMP) ON CONFLICT(product_key) DO UPDATE SET
                             package_class=excluded.package_class,{carrier_column}=excluded.{carrier_column},updated_at=CURRENT_TIMESTAMP""",
                          (key,package_class,chosen))
                c.execute(f"UPDATE products SET package_class=?,{carrier_column}=?,updated_at=CURRENT_TIMESTAMP WHERE product_key=?",(package_class,chosen,key))
            else:
                c.execute("""INSERT INTO product_packaging_rules(product_key,package_class,updated_at)
                             VALUES(?,?,CURRENT_TIMESTAMP) ON CONFLICT(product_key) DO UPDATE SET
                             package_class=excluded.package_class,updated_at=CURRENT_TIMESTAMP""",(key,package_class))
                c.execute("UPDATE products SET package_class=?,updated_at=CURRENT_TIMESTAMP WHERE product_key=?",(package_class,key))
            cur=c.execute("SELECT 1 FROM products WHERE product_key=?",(key,)).fetchone()
            if cur is None:
                c.execute("INSERT INTO products(product_key,sku,ean,name,unit_weight,length_cm,width_cm,height_cm,package_class,updated_at) VALUES(?,NULLIF(?,''),?,?,?,?,?,?,?,CURRENT_TIMESTAMP)",
                          (key,str(it.get("sku", "")),str(it.get("ean", "")),str(it.get("name", "")),it.get("unit"),it.get("length"),it.get("width"),it.get("height"),package_class))
    else:
        # Multi-product composition: persist the selected package class for
        # this exact set of product identifiers and quantities, without
        # changing any individual product profile.
        chosen=str(group.get("dimension","")).strip()
        carrier=(group.get("delivery") or "").lower()
        if "inpost" in carrier:
            package_class=chosen if chosen in ("A","B","C") else None
        else:
            package_class={"30x20x5":"A","30x20x15":"B","30x30x30":"C"}.get(chosen)
        if package_class:
            c.execute("""INSERT INTO composition_packaging_rules(composition_signature,package_class,updated_at)
                         VALUES(?,?,CURRENT_TIMESTAMP)
                         ON CONFLICT(composition_signature) DO UPDATE SET
                         package_class=excluded.package_class,updated_at=CURRENT_TIMESTAMP""",
                      (composition_signature(group),package_class))
    c.commit(); c.close()

def learned_decision(group):
    c=db()
    saved=c.execute("SELECT package_class FROM composition_packaging_rules WHERE composition_signature=?",
                    (composition_signature(group),)).fetchone()
    if saved:
        package_class=saved[0]
        if carrier_family(group.get("delivery"))=="inpost":
            c.close()
            return package_class
        mapped={"A":"30x20x5","B":"30x20x15","C":"30x30x30"}
        c.close()
        return mapped.get(package_class)
    row=c.execute("""SELECT chosen_dimension, COUNT(*) AS n
                     FROM learning_examples
                     WHERE carrier_family=? AND composition_signature=?
                     GROUP BY chosen_dimension ORDER BY n DESC, MAX(created_at) DESC LIMIT 1""",
                  (carrier_family(group.get("delivery")),composition_signature(group))).fetchone()
    c.close()
    return row[0] if row else None


# Local bridge: the Chrome extension talks only to this local application.
BRIDGE_QUEUE = queue.Queue()
BRIDGE_TOKEN = None

class BridgeHandler(__import__("http.server").server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass
    def _headers(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Apilo-Token")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()
    def do_OPTIONS(self):
        self._headers()
    def do_GET(self):
        self._headers()
        if self.path.startswith("/next"):
            try:
                cmd = BRIDGE_QUEUE.get_nowait()
            except queue.Empty:
                cmd = None
            self.wfile.write(json.dumps(cmd).encode("utf-8"))
        elif self.path.startswith("/health"):
            self.wfile.write(b'{"ok":true}')
        else:
            self.wfile.write(b'{}')
    def do_POST(self):
        self._headers()
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length) or b"{}")
        if self.path.startswith("/result"):
            app = getattr(self.server, "app", None)
            if app:
                app.root.after(0, lambda p=payload: app.bridge_result(p))
            self.wfile.write(b'{"ok":true}')
        elif self.path.startswith("/frame-status"):
            app = getattr(self.server, "app", None)
            if app:
                app.last_frame_status = payload
                app.root.after(0, lambda p=payload: app.show_frame_status(p))
            self.wfile.write(b'{"ok":true}')
        else:
            self.wfile.write(b'{}')

def start_bridge(app):
    try:
        server = __import__("http.server").server.ThreadingHTTPServer(("127.0.0.1", 8765), BridgeHandler)
        server.daemon_threads = True
        server.app = app
        threading.Thread(target=server.serve_forever, daemon=True).start()
        app.bridge_server = server
        return True
    except OSError:
        app.bridge_server = None
        return False


class RoundedButton(ctk.CTkButton):
    """Premium rounded action button with native CustomTkinter hover handling."""
    def __init__(self, master, text, command, width=150, height=42,
                 bg_color="#7657F6", hover_color="#6547DF",
                 pressed_color="#3C45A5", text_color="#FFFFFF",
                 font=("Aptos", 13, "bold"), radius=12):
        family, size, *weight = font
        ctk_font = ctk.CTkFont(family=family, size=size,
                               weight=(weight[0] if weight else "bold"))
        super().__init__(
            master, text=text, command=command, width=width, height=height,
            corner_radius=radius, border_width=0, fg_color=bg_color,
            hover_color=hover_color, text_color=text_color, font=ctk_font,
            bg_color="#20232D", anchor="center", state="normal", hover=True
        )
        self._pressed_color = pressed_color
        self.bind("<ButtonPress-1>", self._on_button_press, add="+")
        self.bind("<ButtonRelease-1>", self._on_button_release, add="+")

    def _on_button_press(self, _event):
        self.configure(fg_color=self._pressed_color)

    def _on_button_release(self, _event):
        if self.winfo_exists():
            self.after(40, lambda: self.configure(
                fg_color=self._hover_color if self.winfo_exists() else self._fg_color
            ))


class App:
    def __init__(self, root):
        self.root=root
        root.title("PackPilot v77.8")
        # Keep the legacy data folder (ApiloAutomat) so existing product weights
        # and learned rules are preserved when upgrading to PackPilot.
        # No rocket artwork is applied to the main window or its title bar.
        root.geometry("1500x900")
        root.minsize(1180, 700)
        root.configure(bg="#11131A")
        self.orders={}; self.order_ids=[]; self.chrome_match=None
        self.checked_orders=set()
        self.select_all_var=tk.BooleanVar(value=False)
        self.selected_carriers={"Wszystkie"}
        self.carrier_vars={}
        self.carrier_logo_images=[]
        self.bridge_server = None
        self.last_frame_status = None
        self.progress_window = None
        self.progress_started_at = None
        self.progress_after_id = None
        self.progress_count = 0
        self.order_fill_status = {}
        self.order_errors = {}
        cleanup_expired_completed_orders()
        self.completed_orders = load_completed_orders()
        self.checked_completed_records = set()
        self.completed_filter_count = 0
        self.inflight_signatures = {}
        self.build()
        self.root.after(60000, self.cleanup_completed_periodically)
        if not start_bridge(self):
            self.status.set("Nie można uruchomić lokalnego połączenia. Zamknij inne kopie programu i uruchom ponownie.")
        self.root.after(900, self.prepare_extension_once)

    def prepare_extension_once(self):
        source = bundled_resource_path("chrome_extension")
        target = APP_DIR / "chrome_extension"
        version_marker = APP_DIR / "extension_sync_version.txt"
        if not source.exists():
            self.status.set("Brak plików rozszerzenia Chrome w folderze programu.")
            return
        try:
            # IMPORTANT: always synchronize the packaged extension into the
            # persistent Chrome extension folder. Older builds copied it only
            # when the folder did not exist, so updates silently kept running
            # stale content.js forever.
            shutil.copytree(source, target, dirs_exist_ok=True)
            packaged_version = "50"
            previous_version = version_marker.read_text(encoding="utf-8").strip() if version_marker.exists() else ""
            version_marker.write_text(packaged_version, encoding="utf-8")
            if previous_version != packaged_version:
                messagebox.showinfo(
                    "Aktualizacja rozszerzenia Apilo",
                    "Pliki rozszerzenia zostały zaktualizowane.\n\n"
                    "Aby Chrome uruchomił nowy kod, otworzy się strona chrome://extensions.\n"
                    "Znajdź „Apilo Automat — połączenie” i kliknij ikonę Odśwież. "
                    "Nie wybieraj ponownie folderu, jeśli rozszerzenie jest już załadowane z folderu ApiloAutomat/chrome_extension.\n\n"
                    + ("Następnie wróć do Apilo i odśwież kartę Cmd+Shift+R." if sys.platform == "darwin"
                       else "Następnie wróć do Apilo i odśwież kartę Ctrl+F5.")
                )
                open_chrome_url("chrome://extensions")
                open_local_path(target)
                self.status.set("Rozszerzenie v44 skopiowane. Kliknij Odśwież przy „Apilo Automat — połączenie” w chrome://extensions.")
            else:
                self.status.set("Rozszerzenie v44 jest aktualne.")
        except Exception as e:
            self.status.set("Nie udało się zaktualizować rozszerzenia: " + str(e))


    def build(self):
        # ttkbootstrap provides a consistent modern dark theme while keeping
        # the existing ttk widgets and application logic intact.
        style = tb.Style()
        style.theme_use("darkly")
        bg = "#11131A"
        panel = "#1B1E27"
        ink = "#F4F5FA"
        muted = "#AEB6C7"
        blue = "#7657F6"
        blue_dark = "#6547DF"
        teal = "#3BA55D"
        teal_dark = "#2D7D46"
        red = "#ED4245"
        red_dark = "#C03537"
        border = "#343B4B"

        style.configure("App.TFrame", background=bg)
        style.configure("Panel.TFrame", background="#1B1E27")
        style.configure("Title.TLabel", background=bg, foreground=ink,
                        font=("Aptos Display", 30, "bold"))
        style.configure("Subtitle.TLabel", background=bg, foreground=muted,
                        font=("Aptos", 10))
        style.configure("Section.TLabel", background=panel, foreground=ink,
                        font=("Aptos", 10, "bold"))
        style.configure("Hint.TLabel", background=panel, foreground=muted,
                        font=("Aptos", 9))
        style.configure("Status.TLabel", background="#222631", foreground="#C7D0E0",
                        font=("Aptos", 9), padding=(15, 12))
        style.configure("Primary.TButton", font=("Aptos", 10, "bold"),
                        foreground="#1B2632", background=blue, padding=(20, 11), borderwidth=0,
                        relief="flat")
        style.map("Primary.TButton",
                  background=[("active", blue_dark), ("pressed", blue_dark), ("disabled", "#465565")],
                  foreground=[("disabled", "#D5DEE7")])
        style.configure("Secondary.TButton", font=("Aptos", 10, "bold"),
                        foreground="#1B2632", background=teal, padding=(16, 10),
                        borderwidth=0, relief="flat")
        style.map("Secondary.TButton",
                  background=[("active", teal_dark), ("pressed", teal_dark), ("disabled", "#465565")],
                  foreground=[("disabled", "#D5DEE7")])
        style.configure("Danger.TButton", font=("Aptos", 10, "bold"),
                        foreground="#1B2632", background=red, padding=(15, 10),
                        borderwidth=0, relief="flat")
        style.map("Danger.TButton", background=[("active", red_dark), ("pressed", red_dark)],
                  foreground=[("active", "#FFFFFF"), ("pressed", "#FFFFFF")])
        style.configure("App.TCheckbutton", background=panel, foreground=ink,
                        font=("Aptos", 10), padding=(8, 5))
        style.map("App.TCheckbutton", background=[("active", panel)])
        # Carrier filters are true multi-select checkbuttons, not radio buttons.
        style.configure("Carrier.TCheckbutton", background=panel, foreground=ink,
                        font=("Aptos", 9, "bold"), padding=(9, 7), indicatorcolor="#1B2632")
        style.map("Carrier.TCheckbutton",
                  background=[("selected", "#263C4C"), ("active", "#223342")],
                  foreground=[("selected", blue), ("active", ink)])
        style.configure("Orders.Treeview", background="#171B25", fieldbackground="#171B25",
                        foreground=ink, rowheight=116, font=("Aptos", 11), borderwidth=0,
                        relief="flat", padding=(12, 12))
        style.configure("Orders.Treeview.Heading", background="#252B39",
                        foreground="#F4F5FA", font=("Aptos", 10, "bold"),
                        padding=(12, 13), relief="flat")
        style.map("Orders.Treeview.Heading", background=[("active", "#34304D"), ("pressed", "#302A4B")])
        style.map("Orders.Treeview",
                  background=[("selected", "#30394A")],
                  foreground=[("selected", "#FFFFFF")])
        # Refined hover/focus states for controls that use the standard ttk styles.
        style.configure("TEntry", fieldbackground="#222631", foreground=ink,
                        insertcolor=ink, bordercolor=border, padding=7)
        style.map("TEntry", bordercolor=[("focus", blue)])
        style.configure("TCombobox", fieldbackground="#222631", foreground=ink,
                        background="#292E3A", arrowcolor=blue, padding=7)
        style.map("TCombobox", fieldbackground=[("readonly", "#202D39"), ("focus", "#263442")],
                  foreground=[("readonly", ink)])
        style.configure("TNotebook", background="#191D28", borderwidth=0, tabmargins=(3, 5, 3, 0))
        style.configure("TNotebook.Tab", background="#252B39", foreground=muted,
                        padding=(18, 11), font=("Aptos", 10, "bold"))
        style.map("TNotebook.Tab", background=[("selected", "#4B3590"), ("active", "#34304D")],
                  foreground=[("selected", "#FFFFFF"), ("active", ink)])

        outer = ttk.Frame(self.root, style="App.TFrame", padding=(18, 14, 18, 12))
        outer.pack(fill="both", expand=True)

        header = ttk.Frame(outer, style="App.TFrame")
        header.pack(fill="x", pady=(0, 22))
        title_box = ttk.Frame(header, style="App.TFrame")
        title_box.pack(side="left", fill="x", expand=True)
        brand_line = ttk.Frame(title_box, style="App.TFrame")
        brand_line.pack(anchor="w")
        # Text-only wordmark: the main window deliberately has no rocket symbol.
        ttk.Label(brand_line, text="PACK", style="Title.TLabel").pack(side="left")
        ttk.Label(brand_line, text="PILOT", background=bg, foreground="#9277FF",
                  font=("Aptos Display", 29, "bold")).pack(side="left")
        ttk.Label(title_box, text="Automatyczne obliczanie wagi i gabarytów • ręczna kontrola przed nadaniem",
                  style="Subtitle.TLabel").pack(anchor="w", pady=(3, 0))
        ttk.Label(header, text="LOKALNIE  •  BEZ TWORZENIA ETYKIET",
                  background=bg, foreground=blue, font=("Aptos", 8, "bold")).pack(side="right", anchor="center")

        # Main workspace: all controls stay in a compact left rail; the order
        # list receives the remaining width and height.
        workspace = ttk.Frame(outer, style="App.TFrame")
        workspace.pack(fill="both", expand=True)

        left_panel = ttk.Frame(workspace, style="Panel.TFrame", padding=(14, 16))
        left_panel.pack(side="left", fill="y", padx=(0, 14))
        left_panel.configure(width=250)
        left_panel.pack_propagate(False)

        ttk.Label(left_panel, text="STEROWANIE", style="Section.TLabel").pack(anchor="w", pady=(0, 12))
        RoundedButton(left_panel, text="＋  Dodaj plik", command=self.import_file,
                      width=215, height=48, font=("Aptos", 11, "bold"), radius=12,
                      bg_color="#397FD6", hover_color="#5295E8",
                      pressed_color="#2D65B0", text_color="#FFFFFF").pack(fill="x", pady=(0, 9))
        RoundedButton(left_panel, text="✦  Generuj", command=self.fill_apilo,
                      width=215, height=48, font=("Aptos", 11, "bold"), radius=12,
                      bg_color="#7657F6", hover_color="#8A70FF",
                      pressed_color="#6547DF").pack(fill="x", pady=(0, 12))
        ttk.Separator(left_panel).pack(fill="x", pady=(0, 12))
        ttk.Checkbutton(left_panel, text="Zaznacz wszystkie", variable=self.select_all_var,
                        command=self.toggle_all, style="App.TCheckbutton").pack(anchor="w", pady=(0, 10))
        RoundedButton(left_panel, text="Usuń zaznaczone", command=self.delete_checked,
                      width=215, height=42, font=("Aptos", 10, "bold"), radius=11,
                      bg_color="#C94B63", hover_color="#E05E75",
                      pressed_color="#AD3B52", text_color="#FFFFFF").pack(fill="x", pady=(0, 9))
        RoundedButton(left_panel, text="Baza produktów", command=self.open_product_knowledge,
                      width=215, height=42, font=("Aptos", 10, "bold"), radius=11,
                      bg_color="#7657F6", hover_color="#8B74FF",
                      pressed_color="#6547DF", text_color="#FFFFFF").pack(fill="x", pady=(0, 14))

        ttk.Separator(left_panel).pack(fill="x", pady=(0, 12))
        ttk.Label(left_panel, text="PRZEWOŹNIK", style="Section.TLabel").pack(anchor="w", pady=(0, 8))
        # Prosta lista przewoźników bez małych grafik/logotypów.
        # Pozostawiamy te same zmienne i callbacki filtrów — zmiana jest wyłącznie wizualna.
        for label in ("Wszystkie", "InPost", "Orlen", "DPD", "DHL", "One Allegro", "Pocztex"):
            var=tk.BooleanVar(value=(label=="Wszystkie"))
            self.carrier_vars[label]=var
            carrier_row=ttk.Frame(left_panel, style="Panel.TFrame")
            carrier_row.pack(fill="x", pady=3)
            ttk.Checkbutton(carrier_row, text=label, variable=var,
                            command=lambda name=label: self.on_carrier_filter(name),
                            style="Carrier.TCheckbutton").pack(side="left", anchor="w")

        right_panel = ttk.Frame(workspace, style="App.TFrame")
        right_panel.pack(side="left", fill="both", expand=True)

        status_panel = ttk.Frame(right_panel, style="Panel.TFrame", padding=(12, 8))
        status_panel.pack(fill="x", pady=(0, 8))
        self.status = tk.StringVar(value=f"Baza lokalna: {DB_PATH}")
        ttk.Label(status_panel, textvariable=self.status, style="Status.TLabel").pack(fill="x")
        self.progress_panel=ttk.Frame(right_panel,style="Panel.TFrame",padding=(12,8))
        self.progress_message=tk.StringVar(value="")
        self.progress_time=tk.StringVar(value="Czas: 00:00")
        ttk.Label(self.progress_panel,textvariable=self.progress_message,style="Section.TLabel").pack(anchor="w")
        self.progress_bar=ttk.Progressbar(self.progress_panel,mode="indeterminate",length=420)
        self.progress_bar.pack(fill="x",pady=(6,4))
        ttk.Label(self.progress_panel,textvariable=self.progress_time,style="Hint.TLabel").pack(anchor="w")
        self.progress_panel.pack_forget()

        table_panel = ttk.Frame(right_panel, style="Panel.TFrame", padding=(12, 12, 12, 10))
        self.table_panel = table_panel
        table_panel.pack(fill="both", expand=True)
        self.tabs = ttk.Notebook(table_panel)
        self.tabs.pack(fill="both", expand=True)
        active_tab = ttk.Frame(self.tabs, style="Panel.TFrame", padding=8)
        done_tab = ttk.Frame(self.tabs, style="Panel.TFrame", padding=8)
        self.tabs.add(active_tab, text="Zamówienia do obsłużenia")
        self.tabs.add(done_tab, text="Wykonane / uzupełnione")
        cols=("check","order","delivery","products","weight","dimension","status")
        self.tree_style = style
        # Wyszukiwarka jest pakowana przed rozwijaną listą, aby była zawsze widoczna na dole.
        self.order_search_var = tk.StringVar()
        active_search_bar = ttk.Frame(active_tab, style="Panel.TFrame", padding=(2, 9, 2, 0))
        active_search_bar.pack(side="top", fill="x", pady=(0, 8))
        ttk.Label(active_search_bar, text="SZUKAJ ZAMÓWIENIA:", style="Section.TLabel").pack(side="left", padx=(2, 10))
        self.order_search_entry = ttk.Entry(active_search_bar, textvariable=self.order_search_var)
        self.order_search_entry.pack(side="left", fill="x", expand=True, ipady=5)
        ttk.Label(active_search_bar, text="Numer zamówienia", style="Hint.TLabel").pack(side="left", padx=(10, 4))
        self.order_search_var.trace_add("write", lambda *_: self.refresh())
        self.tree = self.create_orders_tree(active_tab, cols, active=True)

        self.completed_search_var = tk.StringVar()
        done_search_bar = ttk.Frame(done_tab, style="Panel.TFrame", padding=(2, 9, 2, 0))
        done_search_bar.pack(side="top", fill="x", pady=(0, 8))
        ttk.Label(done_search_bar, text="SZUKAJ ZAMÓWIENIA:", style="Section.TLabel").pack(side="left", padx=(2, 10))
        self.completed_search_entry = ttk.Entry(done_search_bar, textvariable=self.completed_search_var)
        self.completed_search_entry.pack(side="left", fill="x", expand=True, ipady=5)
        ttk.Label(done_search_bar, text="Numer zamówienia", style="Hint.TLabel").pack(side="left", padx=(10, 4))
        self.completed_search_var.trace_add("write", lambda *_: self.refresh())
        self.completed_tree = self.create_orders_tree(done_tab, cols, active=False)
        self.tabs.bind("<<NotebookTabChanged>>", self.on_orders_tab_changed, add="+")
        done_actions=ttk.Frame(done_tab, style="Panel.TFrame")
        done_actions.pack(fill="x", pady=(8,0))
        ttk.Label(done_actions, text="To archiwum jest lokalne — nie oznacza fizycznego nadania paczki.",
                  style="Hint.TLabel").pack(side="left")
        RoundedButton(done_actions, text="Edytuj wagę / gabaryt",
                      command=self.edit_completed_selected, width=210,
                      bg_color="#7657F6", hover_color="#8A70FF",
                      pressed_color="#6547DF", text_color="#FFFFFF").pack(side="right", padx=(8, 0))
        self.completed_select_all_button = RoundedButton(
            done_actions, text="☑  Zaznacz wszystkie",
            command=self.toggle_all_completed, width=190,
            bg_color="#397FD6", hover_color="#5295E8",
            pressed_color="#2D65B0", text_color="#FFFFFF"
        )
        self.completed_select_all_button.pack(side="right", padx=(8, 0))
        RoundedButton(done_actions, text="Usuń zaznaczone",
                      command=self.delete_checked_completed, width=170,
                      bg_color="#C94B63", hover_color="#E05E75",
                      pressed_color="#AD3B52", text_color="#FFFFFF").pack(side="right", padx=(8, 0))
        RoundedButton(done_actions, text="Przywróć do głównych",
                      command=self.restore_completed_selected, width=194,
                      bg_color="#397FD6", hover_color="#5295E8",
                      pressed_color="#2D65B0").pack(side="right")

        footer = ttk.Frame(outer, style="App.TFrame")
        footer.pack(fill="x", pady=(15, 0))
        ttk.Label(footer, text="Dane klientów są pomijane. Baza produktów i poprawek pozostaje na tym komputerze.",
                  style="Subtitle.TLabel").pack(side="left")
        ttk.Label(footer, text="NADANIE I ETYKIETY ZAWSZE ZATWIERDZASZ SAM",
                  background=bg, foreground="#E9B86C",
                  font=("Aptos", 8, "bold")).pack(side="right")

    def _order_checkbox_image(self, checked=False):
        """Return a large crisp checkbox image for the order list."""
        cache = getattr(self, "_order_checkbox_images", None)
        if cache is None:
            self._order_checkbox_images = {}
            cache = self._order_checkbox_images
        key = bool(checked)
        if key in cache:
            return cache[key]
        size = 28
        img = tk.PhotoImage(width=size, height=size)
        # Transparent canvas with a softly rounded, thick outlined square.
        outer = "#8E9AAF" if not key else "#8B6BFF"
        inner = "#202633" if not key else "#7657F6"
        for y in range(size):
            for x in range(size):
                dx = min(x, size - 1 - x)
                dy = min(y, size - 1 - y)
                if 3 <= x <= 24 and 3 <= y <= 24:
                    if dx <= 2 or dy <= 2:
                        img.put(outer, (x, y))
                    else:
                        img.put(inner, (x, y))
        if key:
            # White tick, drawn as a bold pixel path.
            for x, y in [(8,14),(9,15),(10,16),(11,17),(12,16),(13,15),
                         (14,14),(15,13),(16,12),(17,11),(18,10),(19,9),
                         (20,8),(21,7)]:
                for ox in (0,1):
                    for oy in (0,1):
                        img.put("#FFFFFF", (x+ox, y+oy))
        cache[key] = img
        return img

    def create_orders_tree(self, parent, cols, active=True):
        # Card-like order list: order number + products + shipment details in
        # one spacious cell, with the status isolated in its own column.
        tree_cols = ("card", "status")
        wrap = ttk.Frame(parent, style="Panel.TFrame")
        wrap.pack(fill="both", expand=True)
        # Use the Treeview tree column for a real, high-resolution checkbox
        # image. This keeps selection behavior intact while making the control
        # visually similar to the larger product-database checkboxes.
        tree = ttk.Treeview(wrap, columns=tree_cols, show="tree headings",
                            height=18, style="Orders.Treeview")
        tree.tag_configure("checked_order", background="#263A3A", foreground="#F2FAF7")
        tree.tag_configure("fill_success", background="#1B302B", foreground="#E5F6ED")
        tree.tag_configure("fill_error", background="#432630", foreground="#FFE7EA")
        tree.tag_configure("review_required", background="#252D3B", foreground="#E5EAF3")
        tree.tag_configure("completed_review", background="#252D3B", foreground="#E5EAF3")
        tree.tag_configure("product_detail", background="#20232D", foreground="#A8B8C7")
        tree.tag_configure("product_success", background="#1D493C", foreground="#9ADBB2")
        tree.tag_configure("product_error", background="#4A2938", foreground="#FFADB4")
        tree.tag_configure("order_hover", background="#35445B", foreground="#FFFFFF")
        tree.heading("#0", text="")
        tree.heading("card", text="ZAMÓWIENIE  •  PRODUKTY  •  SZCZEGÓŁY PRZESYŁKI")
        tree.heading("status", text="STATUS")
        tree.column("#0", width=64, minwidth=64,
                    anchor="center", stretch=False)
        tree.column("card", width=780, minwidth=420, anchor="w", stretch=True)
        tree.column("status", width=160, minwidth=145, anchor="center", stretch=False)
        tree.pack(side="left", fill="both", expand=True)
        scrollbar = ttk.Scrollbar(wrap, orient="vertical", command=tree.yview)
        scrollbar.pack(side="right", fill="y")
        tree.configure(yscrollcommand=scrollbar.set)
        if not hasattr(self, "_hovered_order_groups"):
            self._hovered_order_groups = {}
        tree.bind("<Motion>", lambda event, t=tree: self._on_order_tree_hover(event, t), add="+")
        tree.bind("<Leave>", lambda event, t=tree: self._clear_order_tree_hover(t), add="+")
        if active:
            tree.bind("<Double-1>", lambda e: self.edit_selected())
            tree.bind("<Button-1>", self.on_tree_click, add="+")
        else:
            tree.bind("<Double-1>", lambda e: self.edit_completed_selected())
            tree.bind("<Button-1>", self.on_completed_tree_click, add="+")
        return tree

    def _clear_order_tree_hover(self, tree):
        previous = getattr(self, "_hovered_order_groups", {}).pop(str(tree), None)
        if not previous:
            return
        for iid in previous:
            try:
                if tree.exists(iid):
                    tags = tuple(tag for tag in tree.item(iid, "tags") if tag != "order_hover")
                    tree.item(iid, tags=tags)
            except Exception:
                pass

    def _on_order_tree_hover(self, event, tree):
        iid = tree.identify_row(event.y)
        # Each order is now represented by exactly one Treeview row.
        group = iid
        key = str(tree)
        previous = getattr(self, "_hovered_order_groups", {}).get(key, [])
        if group and group == (previous[0] if previous else None):
            return
        self._clear_order_tree_hover(tree)
        if not group or not tree.exists(group):
            return
        members = [group]
        for member in members:
            tags = tuple(tag for tag in tree.item(member, "tags") if tag != "order_hover")
            tree.item(member, tags=tags + ("order_hover",))
        self._hovered_order_groups[key] = members

    def on_completed_tree_click(self, event):
        region = self.completed_tree.identify("region", event.x, event.y)
        col = self.completed_tree.identify_column(event.x)
        iid = self.completed_tree.identify_row(event.y)
        if region in ("tree", "cell") and col == "#0" and iid and iid in self.completed_orders:
            if iid in self.checked_completed_records:
                self.checked_completed_records.remove(iid)
            else:
                self.checked_completed_records.add(iid)
            self.refresh()
            return "break"

    def toggle_all_completed(self):
        """Select or deselect all currently visible completed orders."""
        visible_ids = set(self.completed_tree.get_children())
        if not visible_ids:
            self.status.set("Brak wykonanych zamówień do zaznaczenia w tym widoku.")
            return
        if visible_ids.issubset(self.checked_completed_records):
            self.checked_completed_records.difference_update(visible_ids)
            label = "☑  Zaznacz wszystkie"
        else:
            self.checked_completed_records.update(visible_ids)
            label = "☑  Odznacz wszystkie"
        self.refresh()
        try:
            self.completed_select_all_button.configure(text=label)
        except Exception:
            pass
        self.status.set(f"Zaznaczono {len(visible_ids & self.checked_completed_records)} z {len(visible_ids)} widocznych wykonanych zamówień.")

    def delete_checked_completed(self):
        targets = [rid for rid in self.checked_completed_records if rid in self.completed_orders]
        if not targets:
            messagebox.showinfo("Brak zaznaczeń", "Zaznacz checkboxem wykonane zamówienia, które chcesz usunąć.")
            return
        if not messagebox.askyesno(
            "Potwierdź usuwanie",
            f"Czy na pewno trwale usunąć {len(targets)} zaznaczonych zamówień z historii wykonanych?\n\n"
            "Baza produktów, wagi, gabaryty i ręczne poprawki pozostaną bez zmian."
        ):
            return
        c = db()
        c.executemany("DELETE FROM order_processing WHERE record_id=? AND state IN ('success','success_review','success_review_critical')",
                      [(rid,) for rid in targets])
        c.commit()
        c.close()
        for rid in targets:
            self.completed_orders.pop(rid, None)
        self.checked_completed_records.clear()
        self.refresh()
        self.status.set(f"Usunięto {len(targets)} zamówień z historii wykonanych.")

    def cleanup_completed_periodically(self):
        try:
            cleanup_expired_completed_orders()
            before = len(self.completed_orders)
            self.completed_orders = load_completed_orders()
            if len(self.completed_orders) != before:
                self.checked_completed_records.intersection_update(self.completed_orders.keys())
                self.refresh()
        except Exception as exc:
            self.status.set(f"Nie udało się oczyścić historii wykonanych: {exc}")
        finally:
            self.root.after(60000, self.cleanup_completed_periodically)

    def restore_completed_selected(self):
        selected=self.completed_tree.selection()
        if not selected:
            messagebox.showinfo("Wybierz zamówienie", "Zaznacz zamówienie w archiwum.")
            return
        restored=0
        for iid in selected:
            entry=self.completed_orders.get(iid)
            if not entry: continue
            oid=entry["id"]
            order=entry["order"]
            # Explicit restore removes the success marker for this revision.
            c=db(); c.execute("DELETE FROM order_processing WHERE record_id=?",(iid,)); c.commit(); c.close()
            self.orders[oid]=order
            self.order_fill_status.pop(oid,None)
            self.order_errors.pop(oid,None)
            self.completed_orders.pop(iid,None)
            self.checked_completed_records.discard(iid)
            restored+=1
        self.refresh()
        self.status.set(f"Przywrócono {restored} zamówień do głównej listy.")

    def open_product_knowledge(self):
        """Modern product knowledge editor. One shared package profile drives carrier defaults."""
        win = ctk.CTkToplevel(self.root)
        win.title("PackPilot – Baza wiedzy produktów")
        # Compact product database window. Keep control dimensions and fonts intact;
        # only reduce the outer window and let the existing panels scroll.
        try:
            win.update_idletasks()
            screen_w = win.winfo_screenwidth()
            screen_h = win.winfo_screenheight()
            db_w = min(980, max(900, int(screen_w * 0.72)))
            db_h = min(660, max(600, int(screen_h * 0.76)))
            db_w = min(db_w, max(880, screen_w - 48))
            db_h = min(db_h, max(560, screen_h - 100))
            win.geometry(f"{db_w}x{db_h}")
            win.minsize(min(900, max(860, screen_w - 80)),
                        min(580, max(540, screen_h - 120)))
            win.update_idletasks()
            win.geometry(f"{db_w}x{db_h}+{max(0,(screen_w-db_w)//2)}+{max(0,(screen_h-db_h)//2)}")
        except Exception:
            win.geometry("1000x640")
            win.minsize(900, 580)
        win.configure(fg_color="#11131A")
        try:
            win.transient(self.root)
        except Exception:
            pass

        C = {
            "bg": "#11131A", "panel": "#1B1E27", "panel2": "#222631",
            "panel3": "#292E3A", "border": "#343B4B", "text": "#F4F5FA",
            "muted": "#AEB6C7", "purple": "#7657F6", "purple_hover": "#8B74FF",
            "green": "#16A765", "green_hover": "#138B56", "red": "#D94B63",
            "yellow": "#E7B85C", "blue": "#397FD6"
        }
        font_family = "Aptos"
        selected = {"key": None, "results": [], "saved": set()}
        checked = set()
        # Unsaved edits are kept per product while the user moves through the list.
        # Checkboxes only control bulk approval and never control draft persistence.
        draft_cache = {}
        product_rows = {}
        product_cards = {}
        carrier_names = (("InPost", "inpost"), ("ORLEN", "orlen"), ("DPD", "dpd"), ("DHL", "dhl"), ("One Allegro", "one_allegro"), ("Pocztex", "pocztex"))
        class_dims = {"A": "30x20x5", "B": "30x20x15", "C": "30x30x30"}
        logo_colors = {
            "InPost": ("#F6A623", "#17191F"), "ORLEN": ("#E52B32", "#FFFFFF"),
            "DPD": ("#D9272E", "#FFFFFF"), "DHL": ("#F6D51F", "#B20D18"),
            "One Allegro": ("#7657F6", "#FFFFFF"), "Pocztex": ("#E51D35", "#FFFFFF")
        }

        root = ctk.CTkFrame(win, fg_color=C["bg"], corner_radius=0)
        root.pack(fill="both", expand=True, padx=12, pady=10)
        header = ctk.CTkFrame(root, fg_color="transparent")
        header.pack(fill="x", pady=(0, 10))
        title_area = ctk.CTkFrame(header, fg_color="transparent")
        title_area.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(title_area, text="🚀  Baza wiedzy produktów", text_color=C["text"],
                     font=ctk.CTkFont(family=font_family, size=22, weight="bold")).pack(anchor="w")
        ctk.CTkLabel(title_area, text="Produkty, których PackPilot nie potrafił jeszcze pewnie sklasyfikować. Ustaw wagę i gabaryt, a resztę uzupełnimy automatycznie.",
                     text_color=C["muted"], font=ctk.CTkFont(family=font_family, size=12),
                     wraplength=560, justify="left").pack(anchor="w", pady=(4, 0))
        help_card = ctk.CTkFrame(header, fg_color=C["panel2"], corner_radius=14, border_width=1, border_color=C["border"])
        help_card.pack(side="right", padx=(14, 0))
        ctk.CTkLabel(help_card, text="🚀  Jak to działa?", text_color=C["text"],
                     font=ctk.CTkFont(family=font_family, size=13, weight="bold")).pack(anchor="w", padx=15, pady=(10, 0))
        ctk.CTkLabel(help_card, text="Wybierz produkt → ustaw wagę i gabaryt (A/B/C) → zatwierdź.",
                     text_color=C["muted"], font=ctk.CTkFont(family=font_family, size=10)).pack(anchor="w", padx=15, pady=(2, 10))

        content = ctk.CTkFrame(root, fg_color="transparent")
        content.pack(fill="both", expand=True)
        content.grid_columnconfigure(0, weight=44, uniform="content")
        content.grid_columnconfigure(1, weight=56, uniform="content")
        content.grid_rowconfigure(0, weight=1)

        left = ctk.CTkFrame(content, fg_color=C["panel"], corner_radius=18, border_width=1, border_color=C["border"])
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        right = ctk.CTkFrame(content, fg_color=C["panel"], corner_radius=18, border_width=1, border_color=C["border"])
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 0))

        search_var = tk.StringVar()
        search_box = ctk.CTkEntry(left, textvariable=search_var, placeholder_text="⌕  Szukaj produktu, EAN lub SKU…",
                                  height=44, corner_radius=11, fg_color=C["panel2"], border_color=C["border"],
                                  text_color=C["text"], placeholder_text_color=C["muted"],
                                  font=ctk.CTkFont(family=font_family, size=13))
        search_box.pack(fill="x", padx=16, pady=(16, 10))
        select_all_var = tk.BooleanVar(value=False)
        select_bar = ctk.CTkFrame(left, fg_color="transparent")
        select_bar.pack(fill="x", padx=16, pady=(0, 8))
        select_all_button = ctk.CTkButton(
            select_bar, text="☑  Zaznacz wszystkie", width=190, height=34, corner_radius=9,
            fg_color=C["panel3"], hover_color=C["purple_hover"], border_width=1,
            border_color=C["border"], text_color=C["text"],
            font=ctk.CTkFont(family=font_family, size=11, weight="bold"))
        select_all_button.pack(side="left")
        selected_count = ctk.CTkLabel(select_bar, text="Do zatwierdzenia: 0", text_color=C["muted"],
                                      font=ctk.CTkFont(family=font_family, size=12, weight="bold"))
        selected_count.pack(side="right")
        ctk.CTkLabel(left, text="Kliknij kartę produktu, aby edytować jeden produkt. Checkboxy służą tylko do zbiorczego zatwierdzania.",
                     text_color=C["muted"], font=ctk.CTkFont(family=font_family, size=9),
                     wraplength=340, justify="left").pack(anchor="w", padx=18, pady=(0, 7))
        scroll = ctk.CTkScrollableFrame(left, fg_color="transparent", corner_radius=0)
        scroll.pack(fill="both", expand=True, padx=8, pady=(0, 10))

        # Right detail area
        detail_scroll = ctk.CTkScrollableFrame(right, fg_color="transparent", corner_radius=0)
        detail_scroll.pack(fill="both", expand=True, padx=14, pady=14)
        product_title = ctk.CTkLabel(detail_scroll, text="Wybierz produkt z listy", text_color=C["text"],
                                     font=ctk.CTkFont(family=font_family, size=20, weight="bold"),
                                     wraplength=560, justify="left")
        product_title.pack(anchor="w", pady=(4, 2))
        product_meta = ctk.CTkLabel(detail_scroll, text="EAN / SKU pojawią się tutaj", text_color=C["muted"],
                                    font=ctk.CTkFont(family=font_family, size=11))
        product_meta.pack(anchor="w", pady=(0, 14))

        top_fields = ctk.CTkFrame(detail_scroll, fg_color="transparent")
        top_fields.pack(fill="x", pady=(0, 12))
        weight_card = ctk.CTkFrame(top_fields, fg_color=C["panel2"], corner_radius=14, border_width=1, border_color=C["border"], width=205)
        weight_card.pack(side="left", fill="both", expand=False, padx=(0, 6))
        ctk.CTkLabel(weight_card, text="⚖  Waga (kg)", text_color=C["muted"],
                     font=ctk.CTkFont(family=font_family, size=12, weight="bold")).pack(anchor="w", padx=14, pady=(12, 4))
        weight_var = tk.StringVar()
        weight_entry = ctk.CTkEntry(weight_card, textvariable=weight_var, height=42, corner_radius=10,
                                    fg_color=C["panel3"], border_color=C["border"], text_color=C["text"],
                                    font=ctk.CTkFont(family=font_family, size=18, weight="bold"))
        weight_entry.pack(fill="x", padx=10, pady=(0, 12))

        class_card = ctk.CTkFrame(top_fields, fg_color=C["panel2"], corner_radius=14, border_width=1, border_color=C["border"])
        class_card.pack(side="left", fill="both", expand=True, padx=(6, 0))
        ctk.CTkLabel(class_card, text="▣  Gabaryt InPost", text_color=C["muted"],
                     font=ctk.CTkFont(family=font_family, size=12, weight="bold")).pack(anchor="w", padx=14, pady=(12, 7))
        package_var = tk.StringVar(value="")
        class_buttons = ctk.CTkFrame(class_card, fg_color="transparent")
        class_buttons.pack(fill="x", padx=10, pady=(0, 12))
        class_button_map = {}
        dims_preview = ctk.CTkFrame(detail_scroll, fg_color=C["panel2"], corner_radius=14, border_width=1, border_color=C["border"])
        dims_preview.pack(fill="x", pady=(0, 12))
        ctk.CTkLabel(dims_preview, text="✓  Wymiary dla przewoźników (uzupełniane automatycznie)",
                     text_color=C["text"], font=ctk.CTkFont(family=font_family, size=13, weight="bold")).pack(anchor="w", padx=15, pady=(12, 8))
        carrier_preview = ctk.CTkFrame(dims_preview, fg_color="transparent")
        carrier_preview.pack(fill="x", padx=12, pady=(0, 10))
        preview_labels = {}

        logo_images = {}
        logo_files = {"InPost": "inpost.png", "ORLEN": "orlen.png", "DPD": "dpd.png",
                      "DHL": "dhl.png", "One Allegro": "one_allegro.png", "Pocztex": "pocztex.png"}
        for carrier, filename in logo_files.items():
            try:
                logo_images[carrier] = ctk.CTkImage(
                    light_image=Image.open(carrier_logo_path(filename)).convert("RGBA"),
                    dark_image=Image.open(carrier_logo_path(filename)).convert("RGBA"),
                    size=(72, 22))
            except Exception:
                logo_images[carrier] = None

        def wordmark(parent, carrier):
            logo = logo_images.get(carrier)
            if logo is not None:
                return ctk.CTkLabel(parent, text="", image=logo, width=72, height=24)
            bgc, fgc = logo_colors[carrier]
            return ctk.CTkLabel(parent, text=carrier, fg_color=bgc, text_color=fgc,
                                corner_radius=5, width=72, height=23,
                                font=ctk.CTkFont(family=font_family, size=10, weight="bold"))

        for carrier, key in carrier_names:
            row = ctk.CTkFrame(carrier_preview, fg_color=C["panel2"], corner_radius=8)
            row.pack(fill="x", pady=3)
            wordmark(row, carrier).pack(side="left", padx=(7, 8), pady=4)
            ctk.CTkLabel(row, text=carrier, text_color=C["text"], width=66, anchor="w",
                         font=ctk.CTkFont(family=font_family, size=11, weight="bold")).pack(side="left")
            val = ctk.CTkLabel(row, text="—", text_color=C["text"], anchor="w",
                               font=ctk.CTkFont(family=font_family, size=12))
            val.pack(side="left", padx=10, fill="x", expand=True)
            preview_labels[key] = val

        advanced = ctk.CTkFrame(detail_scroll, fg_color=C["panel2"], corner_radius=12, border_width=1, border_color=C["border"])
        advanced.pack(fill="x", pady=(0, 12))
        advanced_open = {"value": False}
        advanced_button = ctk.CTkButton(advanced, text="⚙  Wyjątki dla konkretnego przewoźnika  ▾", height=34,
                                        fg_color="transparent", hover_color=C["panel3"], text_color=C["muted"],
                                        anchor="w", font=ctk.CTkFont(family=font_family, size=11, weight="bold"))
        advanced_button.pack(fill="x", padx=8, pady=5)
        advanced_body = ctk.CTkFrame(advanced, fg_color="transparent")
        carrier_vars = {key: tk.StringVar(value="") for _, key in carrier_names}
        for idx, (carrier, key) in enumerate(carrier_names):
            r = ctk.CTkFrame(advanced_body, fg_color="transparent")
            r.pack(fill="x", padx=10, pady=3)
            wordmark(r, carrier).pack(side="left", padx=(0, 12))
            options = ("A", "B", "C") if key == "inpost" else ("30x20x5", "30x20x15", "30x30x30")
            ctk.CTkOptionMenu(r, variable=carrier_vars[key], values=list(options), width=150, height=30,
                              fg_color=C["panel3"], button_color=C["purple"], button_hover_color=C["purple_hover"],
                              dropdown_fg_color=C["panel2"], text_color=C["text"]).pack(side="left")

        # Keep internet research available but out of the primary workflow.
        research_frame = ctk.CTkFrame(detail_scroll, fg_color="transparent")
        research_frame.pack(fill="x", pady=(0, 10))
        query_var = tk.StringVar()
        ctk.CTkLabel(research_frame, text="Wyszukiwanie danych (opcjonalnie)", text_color=C["muted"],
                     font=ctk.CTkFont(family=font_family, size=11, weight="bold")).pack(anchor="w")
        query_entry = ctk.CTkEntry(research_frame, textvariable=query_var, height=34, placeholder_text="Nazwa / EAN / SKU",
                                   fg_color=C["panel2"], border_color=C["border"], text_color=C["text"])
        query_entry.pack(side="left", fill="x", expand=True, pady=(4, 0))
        search_results = []
        source_var = tk.StringVar(value="Dane można wpisać ręcznie, jeśli wyszukiwanie niczego nie znajdzie.")
        source_label = ctk.CTkLabel(research_frame, textvariable=source_var, text_color=C["muted"],
                                    font=ctk.CTkFont(family=font_family, size=10), wraplength=500, justify="left")
        source_label.pack(anchor="w", pady=(5, 0))
        search_button = ctk.CTkButton(research_frame, text="Szukaj", width=95, height=34, fg_color=C["blue"],
                                      hover_color="#5295E8", command=lambda: run_search())
        search_button.pack(side="right", padx=(8, 0), pady=(4, 0))

        note_var = tk.StringVar()
        ctk.CTkLabel(detail_scroll, text="Notatka (opcjonalnie)", text_color=C["muted"],
                     font=ctk.CTkFont(family=font_family, size=11, weight="bold")).pack(anchor="w")
        note_entry = ctk.CTkEntry(detail_scroll, textvariable=note_var, height=34, fg_color=C["panel2"],
                                  border_color=C["border"], text_color=C["text"], placeholder_text="Np. waga zaokrąglona / opakowanie producenta")
        note_entry.pack(fill="x", pady=(4, 10))

        def update_preview(*_):
            cls = package_var.get().strip().upper()
            default = class_dims.get(cls, "—")
            for carrier, key in carrier_names:
                val = carrier_vars[key].get().strip() or (cls if key == "inpost" else default)
                if key == "inpost" and val in ("A", "B", "C"):
                    text = f"{val}   •   {class_dims[val].replace('x', ' × ')} cm"
                elif val and val != "—":
                    text = val.replace("x", " × ") + " cm"
                else:
                    text = "Ustaw gabaryt produktu"
                preview_labels[key].configure(text=text)
            for cls_name, btn in class_button_map.items():
                active = cls == cls_name
                btn.configure(fg_color=C["purple"] if active else C["panel3"],
                              hover_color=C["purple_hover"], text_color="#FFFFFF")
        def choose_class(cls):
            package_var.set(cls)
            # A common profile maps to each carrier's standard dimensional preset.
            for _, key in carrier_names:
                carrier_vars[key].set(cls if key == "inpost" else class_dims[cls])
            update_preview()
        for cls in ("A", "B", "C"):
            b = ctk.CTkButton(class_buttons, text=cls, width=64, height=44, corner_radius=10,
                              fg_color=C["panel3"], hover_color=C["purple_hover"],
                              font=ctk.CTkFont(family=font_family, size=18, weight="bold"),
                              command=lambda x=cls: choose_class(x))
            b.pack(side="left", fill="x", expand=True, padx=4)
            class_button_map[cls] = b

        def toggle_advanced():
            advanced_open["value"] = not advanced_open["value"]
            if advanced_open["value"]:
                advanced_body.pack(fill="x", padx=4, pady=(0, 8))
                advanced_button.configure(text="⚙  Wyjątki dla konkretnego przewoźnika  ▴")
            else:
                advanced_body.pack_forget()
                advanced_button.configure(text="⚙  Wyjątki dla konkretnego przewoźnika  ▾")
        advanced_button.configure(command=toggle_advanced)

        def clear_detail():
            selected["key"] = None
            selected["results"] = []
            product_title.configure(text="Wybierz produkt z listy")
            product_meta.configure(text="EAN / SKU pojawią się tutaj")
            for v in (weight_var, package_var, query_var, note_var, source_var): v.set("")
            for v in carrier_vars.values(): v.set("")
            update_preview()

        def update_product_card_highlights():
            # The active product is independent from bulk approval checkboxes.
            # Selecting all products must never replace or clear the right-hand editor.
            for card_key, card in product_cards.items():
                active = (card_key == selected["key"])
                card.configure(border_color=C["purple"] if active else C["border"],
                               border_width=2 if active else 1)

        def refresh_bulk_selection_ui():
            visible_keys = set(product_rows)
            visible_checked = visible_keys.intersection(checked)
            all_visible = bool(visible_keys) and len(visible_checked) == len(visible_keys)
            select_all_var.set(all_visible)
            selected_count.configure(text=f"Do zatwierdzenia: {len(checked)}")
            select_all_button.configure(
                text="☑  Odznacz wszystkie" if all_visible else "☑  Zaznacz wszystkie",
                fg_color=C["purple"] if all_visible else C["panel3"],
                hover_color=C["purple_hover"],
                border_color=C["purple"] if all_visible else C["border"])

        def capture_active_draft():
            key = selected.get("key")
            if not key:
                return
            draft_cache[key] = {
                "weight": weight_var.get().strip(),
                "package_class": package_var.get().strip().upper(),
                "carriers": {k: v.get().strip() for k, v in carrier_vars.items()},
                "note": note_var.get().strip(),
                "results": list(selected.get("results") or []),
            }

        def load_selected(key):
            # Save the previous product's current form values before changing selection.
            if selected.get("key") and selected.get("key") != key:
                capture_active_draft()
            c = db()
            row = c.execute("SELECT product_key,sku,ean,name,results_json FROM product_research WHERE product_key=?", (key,)).fetchone()
            saved = c.execute("SELECT unit_weight,length_cm,width_cm,height_cm,weight_note FROM products WHERE product_key=?", (key,)).fetchone()
            c.close()
            if not row: return
            selected["key"] = row[0]
            selected["results"] = json.loads(row[4] or "[]")
            product_title.configure(text=row[3] or "Produkt bez nazwy")
            product_meta.configure(text=f"EAN: {row[2] or '—'}    |    SKU: {row[1] or '—'}")
            query_var.set(" ".join(x for x in (row[3], row[2], row[1]) if x))
            rule = get_product_packaging_rule(key) or {}
            draft = draft_cache.get(key)
            if draft is not None:
                weight_var.set(draft.get("weight", ""))
                note_var.set(draft.get("note", ""))
                package_var.set(draft.get("package_class", ""))
                for _, carrier in carrier_names:
                    carrier_vars[carrier].set(draft.get("carriers", {}).get(carrier, ""))
                selected["results"] = draft.get("results", selected["results"])
            else:
                weight_var.set(str(saved[0]) if saved and saved[0] is not None else "")
                note_var.set(saved[4] or "" if saved else "")
                cls = (rule.get("package_class") or "").upper()
                package_var.set(cls)
                for _, carrier in carrier_names:
                    carrier_vars[carrier].set(rule.get(carrier) or "")
            if saved and all(x is not None for x in saved[1:4]):
                # Preserve actual product dimensions; common profile remains the primary selector.
                source_var.set(f"Zapisane wymiary produktu: {saved[1]} × {saved[2]} × {saved[3]} cm")
            else:
                source_var.set("Ustaw gabaryt A/B/C. Wymiary przewoźników uzupełnią się automatycznie.")
            update_preview()
            update_product_card_highlights()

        def render_list():
            for child in scroll.winfo_children(): child.destroy()
            product_rows.clear()
            product_cards.clear()
            c = db()
            c.execute("""UPDATE product_research SET status='approved',updated_at=CURRENT_TIMESTAMP
                         WHERE status='pending' AND product_key IN (
                           SELECT p.product_key FROM products p WHERE p.package_class IS NOT NULL
                           OR (p.length_cm IS NOT NULL AND p.width_cm IS NOT NULL AND p.height_cm IS NOT NULL)
                           OR p.carrier_inpost IS NOT NULL OR p.carrier_orlen IS NOT NULL
                           OR p.carrier_dpd IS NOT NULL OR p.carrier_dhl IS NOT NULL OR p.carrier_pocztex IS NOT NULL
                         )""")
            rows = c.execute("SELECT product_key,name,ean,sku,status FROM product_research WHERE status<>'approved' ORDER BY updated_at DESC").fetchall()
            # Clean up older pending entries created before the title-weight filter.
            title_weight_keys = [r[0] for r in rows if title_has_explicit_weight(r[1] or "")]
            if title_weight_keys:
                c.executemany("UPDATE product_research SET status='approved',updated_at=CURRENT_TIMESTAMP WHERE product_key=?",
                              [(key,) for key in title_weight_keys])
            c.commit(); c.close()
            term = search_var.get().strip().lower()
            visible = [r for r in rows
                       if not title_has_explicit_weight(r[1] or "")
                       and (not term or term in " ".join(str(x or "") for x in r[:4]).lower())]
            for key, name, ean, sku, status in visible:
                row_frame = ctk.CTkFrame(scroll, fg_color=C["panel2"], corner_radius=12,
                                         border_width=1, border_color=C["border"])
                row_frame.pack(fill="x", padx=4, pady=4)
                var = tk.BooleanVar(value=key in checked)
                cb = ctk.CTkCheckBox(row_frame, text="", variable=var, width=24, checkbox_width=20,
                                     checkbox_height=20, fg_color=C["purple"], hover_color=C["purple_hover"],
                                     border_color=C["muted"], command=lambda k=key, v=var: toggle_product_checkbox(k, v.get()))
                cb.pack(side="left", padx=(10, 4), pady=12)
                body = ctk.CTkFrame(row_frame, fg_color="transparent")
                body.pack(side="left", fill="x", expand=True, padx=(2, 8), pady=7)
                name_label = ctk.CTkLabel(body, text=name or "Produkt bez nazwy", text_color=C["text"], anchor="w",
                                          font=ctk.CTkFont(family=font_family, size=11, weight="bold"),
                                          wraplength=360, justify="left")
                name_label.pack(anchor="w")
                meta_label = ctk.CTkLabel(body, text=f"EAN: {ean or '—'}   SKU: {sku or '—'}", text_color=C["muted"], anchor="w",
                                          font=ctk.CTkFont(family=font_family, size=9))
                meta_label.pack(anchor="w", pady=(2, 0))
                badge_text = "Zapisany – do zatwierdzenia" if status == "reviewed" else "Do uzupełnienia"
                ctk.CTkLabel(body, text=badge_text,
                             fg_color="#44377F" if status == "reviewed" else "#343947",
                             text_color="#D9D0FF" if status == "reviewed" else C["muted"],
                             corner_radius=7, padx=7, pady=3,
                             font=ctk.CTkFont(family=font_family, size=9, weight="bold")).pack(anchor="w", pady=(5, 0))
                select_row = lambda e=None, k=key: load_selected(k)
                for clickable in (row_frame, body, name_label, meta_label):
                    clickable.bind("<Button-1>", select_row, add="+")
                product_rows[key] = var
                product_cards[key] = row_frame
            if selected["key"] not in product_rows and visible:
                load_selected(visible[0][0])
            elif not visible:
                clear_detail()
            else:
                update_product_card_highlights()
            refresh_bulk_selection_ui()

        def toggle_checked(key, value):
            if value: checked.add(key)
            else: checked.discard(key)
            refresh_bulk_selection_ui()

        def toggle_product_checkbox(key, value):
            # Checkbox is only an approval flag; it must not change the active editor.
            toggle_checked(key, value)

        def select_all():
            # Toggle only the bulk-approval checkboxes for currently visible rows.
            # Keep the active product in the right-hand editor unchanged.
            visible_keys = set(product_rows)
            all_visible_checked = bool(visible_keys) and visible_keys.issubset(checked)
            if all_visible_checked:
                for key in visible_keys:
                    checked.discard(key)
                    if key in product_rows:
                        product_rows[key].set(False)
            else:
                for key in visible_keys:
                    checked.add(key)
                    if key in product_rows:
                        product_rows[key].set(True)
            refresh_bulk_selection_ui()

        def deselect_all():
            for key, var in product_rows.items(): var.set(False)
            checked.clear()
            refresh_bulk_selection_ui()

        select_all_button.configure(command=select_all)

        def run_search():
            if not selected["key"]: return
            query = query_var.get().strip() or product_title.cget("text")
            search_button.configure(state="disabled", text="Szukam…")
            key = selected["key"]
            def worker():
                try: found = search_product_web(query)
                except Exception as exc: found = exc
                def done():
                    search_button.configure(state="normal", text="Szukaj")
                    if isinstance(found, Exception):
                        source_var.set("Nie udało się wyszukać danych. Możesz wpisać wagę ręcznie.")
                        return
                    selected["results"] = found
                    if found:
                        first = found[0]
                        source_var.set("Znaleziono źródło: " + first.get("title", "") + " | " + first.get("url", ""))
                        # Search result title/URL are saved for later verification; never guess a weight from a snippet.
                    else:
                        source_var.set("Nie znaleziono źródeł. Wpisz wagę i gabaryt ręcznie.")
                    c = db(); c.execute("UPDATE product_research SET results_json=?,last_searched=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP WHERE product_key=?",
                                        (json.dumps(found, ensure_ascii=False), key)); c.commit(); c.close()
                self.root.after(0, done)
            threading.Thread(target=worker, daemon=True).start()

        def persist_product_draft(key, draft, show_errors=False):
            """Persist one product's cached form values without changing UI selection."""
            try:
                weight = float(str(draft.get("weight", "")).strip().replace(",", "."))
                if weight <= 0:
                    raise ValueError("waga musi być większa od zera")
            except Exception:
                return False, "Wpisz prawidłową wagę produktu w kilogramach."
            cls = str(draft.get("package_class", "")).strip().upper()
            if cls not in class_dims:
                return False, "Wybierz gabaryt A, B lub C."
            dims = class_dims[cls]
            carrier_values = []
            carrier_data = draft.get("carriers", {})
            for _, carrier in carrier_names:
                val = str(carrier_data.get(carrier, "")).strip()
                carrier_values.append(val or (cls if carrier == "inpost" else dims))
            c = db()
            try:
                q = c.execute("SELECT sku,ean,name FROM product_research WHERE product_key=?", (key,)).fetchone()
                sku_value, ean_value, name_value = q if q else ("", "", "Produkt")
                length_cm, width_cm, height_cm = (float(x) for x in dims.split("x"))
                results = draft.get("results") or []
                chosen_source = results[0] if results else {}
                cur = c.execute("""UPDATE products SET sku=NULLIF(TRIM(?),''),ean=?,name=?,unit_weight=?,length_cm=?,width_cm=?,height_cm=?,
                             package_class=?,carrier_inpost=?,carrier_orlen=?,carrier_dpd=?,carrier_dhl=?,carrier_one_allegro=?,carrier_pocztex=?,
                             source_url=?,source_title=?,verified=1,weight_note=?,weight_manual=1,dimensions_manual=1,updated_at=CURRENT_TIMESTAMP
                             WHERE product_key=?""",
                          (sku_value, ean_value, name_value, weight, length_cm, width_cm, height_cm, cls,
                           *carrier_values, chosen_source.get("url", ""), chosen_source.get("title", ""),
                           str(draft.get("note", "")), key))
                if cur.rowcount == 0:
                    c.execute("""INSERT INTO products(product_key,sku,ean,name,unit_weight,length_cm,width_cm,height_cm,package_class,
                             carrier_inpost,carrier_orlen,carrier_dpd,carrier_dhl,carrier_one_allegro,carrier_pocztex,source_url,source_title,verified,weight_note,weight_manual,dimensions_manual,updated_at)
                             VALUES(?,NULLIF(?,''),?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,1,1,CURRENT_TIMESTAMP)""",
                          (key, sku_value, ean_value, name_value, weight, length_cm, width_cm, height_cm, cls,
                           *carrier_values, chosen_source.get("url", ""), chosen_source.get("title", ""),
                           str(draft.get("note", ""))))
                c.execute("""INSERT INTO product_packaging_rules(product_key,package_class,carrier_inpost,carrier_orlen,
                             carrier_dpd,carrier_dhl,carrier_one_allegro,carrier_pocztex,updated_at) VALUES(?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)
                             ON CONFLICT(product_key) DO UPDATE SET package_class=excluded.package_class,
                             carrier_inpost=excluded.carrier_inpost,carrier_orlen=excluded.carrier_orlen,carrier_dpd=excluded.carrier_dpd,
                             carrier_dhl=excluded.carrier_dhl,carrier_one_allegro=excluded.carrier_one_allegro,
                             carrier_pocztex=excluded.carrier_pocztex,updated_at=CURRENT_TIMESTAMP""",
                          (key, cls, *carrier_values))
                c.execute("UPDATE product_research SET status='reviewed',updated_at=CURRENT_TIMESTAMP WHERE product_key=?", (key,))
                c.commit()
                return True, ""
            except Exception as exc:
                c.rollback()
                return False, str(exc)
            finally:
                c.close()

        def save_current():
            key = selected.get("key")
            if not key:
                messagebox.showinfo("Wybierz produkt", "Najpierw wybierz produkt z listy.", parent=win)
                return False
            capture_active_draft()
            ok, error = persist_product_draft(key, draft_cache[key])
            if not ok:
                messagebox.showwarning("Nie zapisano produktu", error, parent=win)
                return False
            source_var.set("Zapisano dane produktu. Możesz przejść do następnego produktu.")
            render_list()
            return True

        def delete_checked_products():
            # Remove only selected entries from the pending research queue.
            # Do not touch saved product weights, dimensions, or packaging rules.
            targets = [key for key in checked if key in product_rows]
            if not targets:
                messagebox.showinfo(
                    "Brak zaznaczenia",
                    "Zaznacz checkboxem produkt, który chcesz usunąć.",
                    parent=win
                )
                return
            if not messagebox.askyesno(
                "Potwierdź usuwanie",
                f"Czy na pewno usunąć {len(targets)} zaznaczonych pozycji z listy bazy wiedzy?",
                parent=win
            ):
                return
            c = db()
            c.executemany(
                "DELETE FROM product_research WHERE product_key=?",
                [(key,) for key in targets]
            )
            c.commit()
            c.close()
            for key in targets:
                checked.discard(key)
                draft_cache.pop(key, None)
                if selected.get("key") == key:
                    selected["key"] = None
                    selected["results"] = []
            render_list()
            source_var.set(f"Usunięto {len(targets)} pozycji z listy do uzupełnienia. Zapisane produkty i reguły pakowania nie zostały zmienione.")

        def approve_checked():
            # Capture the active editor even if its checkbox is currently off.
            # It remains a draft until its checkbox is selected for approval.
            capture_active_draft()
            if not checked:
                messagebox.showinfo("Brak zaznaczenia", "Zaznacz produkty, które chcesz zatwierdzić.", parent=win)
                return
            # Persist every selected product's own draft before validating the batch.
            for key in list(checked):
                draft = draft_cache.get(key)
                if draft is not None:
                    ok, error = persist_product_draft(key, draft)
                    if not ok:
                        messagebox.showwarning("Produkt wymaga uzupełnienia", f"{key}: {error}", parent=win)
                        return
            c = db()
            invalid = []
            for key in list(checked):
                row = c.execute("SELECT unit_weight,package_class FROM products WHERE product_key=?", (key,)).fetchone()
                if not row or row[0] is None or row[1] not in ("A", "B", "C"):
                    invalid.append(key)
            if invalid:
                c.close()
                messagebox.showwarning("Produkty wymagają uzupełnienia", f"{len(invalid)} zaznaczonych produktów nie ma zapisanej wagi i gabarytu A/B/C. Uzupełnij je przed zatwierdzeniem.", parent=win)
                return
            c.executemany("UPDATE product_research SET status='approved',updated_at=CURRENT_TIMESTAMP WHERE product_key=?", [(k,) for k in checked])
            c.commit()
            c.close()
            approved_keys = set(checked)
            count = len(approved_keys)
            checked.clear()
            for key in approved_keys:
                # Approved products no longer need an in-memory draft.
                draft_cache.pop(key, None)
            render_list()
            messagebox.showinfo("Zatwierdzono", f"Zatwierdzono {count} produktów. Ich waga i gabaryt zostały zapisane.", parent=win)

        search_var.trace_add("write", lambda *_: render_list())
        package_var.trace_add("write", lambda *_: update_preview())
        for _carrier_var in carrier_vars.values():
            _carrier_var.trace_add("write", lambda *_: update_preview())
        bottom = ctk.CTkFrame(root, fg_color="transparent")
        bottom.pack(fill="x", pady=(12, 0))
        ctk.CTkButton(bottom, text="☑  Zaznacz / odznacz wszystkie", width=225, height=44, corner_radius=11,
                      fg_color=C["panel3"], hover_color=C["purple_hover"], border_width=1, border_color=C["border"],
                      text_color=C["text"], command=select_all).pack(side="left")
        ctk.CTkButton(bottom, text="□  Odznacz wszystkie", width=190, height=44, corner_radius=11,
                      fg_color=C["panel3"], hover_color="#3A4150", border_width=1, border_color=C["border"],
                      text_color=C["text"], command=deselect_all).pack(side="left", padx=10)
        ctk.CTkButton(bottom, text="🗑  Usuń zaznaczone", width=190, height=44, corner_radius=11,
                      fg_color=C["red"], hover_color="#B93D55", text_color="#FFFFFF",
                      command=delete_checked_products).pack(side="left", padx=(0, 10))
        ctk.CTkButton(bottom, text="Anuluj", width=130, height=44, corner_radius=11,
                      fg_color=C["panel3"], hover_color="#3A4150", text_color=C["text"],
                      command=win.destroy).pack(side="right", padx=(10, 0))
        ctk.CTkButton(bottom, text="✓  Zatwierdź zaznaczone", width=245, height=44, corner_radius=11,
                      fg_color=C["green"], hover_color=C["green_hover"], text_color="#FFFFFF",
                      font=ctk.CTkFont(family=font_family, size=13, weight="bold"),
                      command=approve_checked).pack(side="right")

        advanced_button.configure(command=toggle_advanced)
        render_list()

    def import_file(self):
        p=filedialog.askopenfilename(filetypes=[("Eksport Apilo","*.csv *.xls *.xlsx"),("Wszystkie pliki","*.*")])
        if not p:return
        try:
            ext=Path(p).suffix.lower()
            rows=load_csv(p) if ext==".csv" else load_excel(p)
            groups={}
            skipped_no_id=0
            skipped_no_product=0
            for r in rows:
                oid=s(r.get("Nr zamówienia")); name=s(r.get("Nazwa produktu"))
                if not oid:
                    skipped_no_id += 1
                    continue
                if not name:
                    skipped_no_product += 1
                    continue
                # Global exclusion: delivery/carrier service rows are not products.
                # Keep the order's delivery method (Nazwa wysyłki) intact for carrier rules.
                if is_shipping_service_line(name):
                    skipped_no_product += 1
                    continue
                sku=s(r.get("SKU produktu")); ean=s(r.get("EAN produktu"))
                # First use an amount already present in the product title.
                # Only products with no explicit kg/g/L/ml value are sent to web search.
                title_weight = volume_from_name(name)
                # Queue products whose weight or packing data is not fully known.
                # This is asynchronous knowledge tracking; CSV import remains immediate.
                is_new_product = enqueue_product_research(r)
                qty=num(r.get("Ilość produktu"),1)
                unit, length, width, height, source=get_saved_product(r)
                manual_weight_confirmed = "RĘCZNIE ZATWIERDZONA WAGA" in str(source)
                manually_saved_unit = unit
                # Explicit quantities in the offer title (e.g. "ZESTAW 2X ... 4L",
                # "2 sztuki 4L", "12 sztuk 1L") define the weight of one sold
                # offer. Prefer this parsed value over an older automatic/catalog
                # estimate, but never overwrite a weight explicitly confirmed by
                # the user in the product database. CSV order quantity is applied
                # later by recalc(), so title_weight is per sold offer.
                if title_weight is not None and not manual_weight_confirmed:
                    unit = title_weight
                    source = "waga automatyczna z nazwy produktu i liczby sztuk"
                # Apilo shipment weight fields are expressed in kg and handled to
                # three decimal places (0.001 kg = 1 g). A 0.1 g value becomes
                # 0.000 kg after formatting and is rejected as an empty/zero weight.
                # Therefore the smallest representable non-zero fallback is 1 g.
                # Apply it to tiny accessories and otherwise unrecognized products.
                normalized_product = unicodedata.normalize("NFKD", name.lower())
                normalized_product = "".join(ch for ch in normalized_product if not unicodedata.combining(ch))
                normalized_product = re.sub(r"[^a-z0-9]+", " ", normalized_product).strip()
                tiny_item_patterns = (
                    r"\bzawieszk", r"\bwunder baum\b", r"\brekawiczk",
                    r"\bgloves?\b", r"\bszpachel",
                    r"\brecznik", r"\bmikrofibr", r"\bsnieg",
                )
                parsed_amounts = re.findall(r"(?<![0-9])([0-9]+(?:[.,][0-9]+)?)\s*(kg|g|ml|l)\b", name.lower())
                has_carton_pack = ("karton" in normalized_product and package_multiplier_from_name(name) > 1)
                has_real_400g_or_more = any(float(v.replace(",", ".")) >= 100 for v, u in parsed_amounts if u in ("g", "ml")) or any(float(v.replace(",", ".")) >= 0.1 for v, u in parsed_amounts if u in ("kg", "l"))
                is_tiny_named = any(re.search(pattern, normalized_product) for pattern in tiny_item_patterns)
                if has_carton_pack and unit is not None:
                    source = "waga przeliczona z liczby sztuk w kartonie"
                elif (is_tiny_named or is_tiny_scent_name(name)) and title_weight is None and not has_real_400g_or_more:
                    unit = 0.1
                    source = "reguła sklepu: drobny produkt — 0,1 kg/szt."
                elif unit is None:
                    # Apilo requires a positive weight. Use a visible conservative
                    # placeholder rather than sending an empty/zero field; mark it
                    # for mandatory human review so it is never treated as verified.
                    unit = 0.1
                    source = "waga szacunkowa 0,1 kg/szt. — wymaga sprawdzenia"
                # A title such as "Woda demineralizowana 4x5L" describes
                # one sold set containing four physical 5 L containers. Some
                # product records store 5 kg per container, others 20 kg for
                # the complete set; normalize both to the complete set weight.
                liquid_count_line = liquid_container_count_4_5l(name, qty)
                ordered_line_qty = max(float(qty or 1), 1.0)
                containers_per_set = liquid_count_line / ordered_line_qty if liquid_count_line else 0
                if unit is not None and containers_per_set > 1 and unit < containers_per_set * 4:
                    unit *= containers_per_set
                    source = "waga zestawu 4–5 L przeliczona z liczby kanistrów"
                # Price is used only as a corroborating shop rule for 400 g grease offers.
                # Apilo exports may label it differently, so inspect normalized row headers.
                grease_price = ""
                for price_key, price_value in r.items():
                    normalized_price_key = normalize_header(price_key)
                    if normalized_price_key in {"cena produktu", "cena", "price", "unit price", "cena brutto", "wartosc produktu", "wartosc brutto"}:
                        grease_price = s(price_value)
                        break
                grease_pack = grease_400g_pack_count(name, grease_price)
                if grease_pack is not None:
                    # The CSV quantity is the number of sold offers; each offer is
                    # one cartridge, one 12-pack carton, or two cartons (24).
                    unit = 0.4 * grease_pack
                    source = f"reguła sklepu: smar 400 g, cena {grease_price} zł = {grease_pack} kartuszy/ofertę"
                delivery_name = s(r.get("Nazwa wysyłki"))
                is_locker_delivery = is_automated_locker_delivery(delivery_name)
                special_skydd_total = diesel_skydd_carton_total_weight(name, qty) if is_locker_delivery else None
                if special_skydd_total is not None:
                    # recalc() multiplies unit by order quantity, so store a per-line
                    # value that yields the requested total (10 kg for a 12-unit carton).
                    unit = special_skydd_total / max(qty, 1)
                    source = "reguła sklepu: Diesel Skydd karton x12"
                else:
                    individual_skydd_total = diesel_skydd_individual_total_weight(name, qty)
                    if individual_skydd_total is not None:
                        unit = individual_skydd_total / max(qty, 1)
                        source = "reguła sklepu: Diesel Skydd 1L — 1 kg na butelkę"
                # Manual product weight has priority for ordinary products. Black Arrow
                # Diesel Skydd is a special SKU where single bottle and carton offers
                # share the same SKU; the title must determine the offer composition.
                # A stale/manual SKU value (e.g. 5 kg) must not turn two 1 L bottles
                # into 10 kg. Use the known 1 kg physical bottle weight, then apply
                # title multiplier and Apilo ordered quantity independently.
                is_skydd_1l = (
                    "black arrow" in name.lower()
                    and "diesel" in name.lower()
                    and "skydd" in name.lower()
                    and bool(re.search(r"(?<![0-9])1\s*l\b|(?<![0-9])1000\s*ml\b", name.lower().replace(",", ".")))
                )
                if is_skydd_1l:
                    title_multiplier = package_multiplier_from_name(name)
                    unit = 1.0 * max(1, title_multiplier)
                    source = "reguła produktu: Black Arrow Diesel Skydd 1L = 1 kg/szt. × mnożnik oferty"
                elif manual_weight_confirmed and manually_saved_unit is not None:
                    # A manually learned weight is per physical product unit.
                    # The offer multiplier and Apilo quantity are applied separately.
                    title_multiplier = package_multiplier_from_name(name)
                    unit = float(manually_saved_unit) * max(1, title_multiplier)
                    source = "RĘCZNIE ZATWIERDZONA WAGA JEDNOSTKOWA × LICZBA SZTUK W NAZWIE"
                key=sku or ("EAN:"+ean if ean else "NAME:"+name)
                if unit is not None and ("szacunkowa" in str(source).lower() or "domyślna" in str(source).lower() or "brak wagi" in str(source).lower()):
                    save_estimated_product_record(r, unit, "WAGA SZACUNKOWA — wymaga ręcznego potwierdzenia w Bazie produktów. Źródło: " + str(source))
                saved_rule=get_product_packaging_rule(key)
                known_by_name=(title_weight is not None or is_small_accessory_name(name) or is_small_glue_name(name) or is_small_glue_order([{"name":name,"qty":qty}]) or is_tiny_scent_name(name))
                weight_is_estimated = ("szacunkowa" in str(source).lower() or "domyślna" in str(source).lower() or "brak wagi" in str(source).lower())
                knowledge_pending = weight_is_estimated or not (all(v is not None for v in (length,width,height)) or (saved_rule and saved_rule.get("package_class")) or known_by_name)
                g=groups.setdefault(oid,{"delivery":s(r.get("Nazwa wysyłki")),"items":[],"weight":0.0,"unknown":False,"dimension":"DO USTALENIA","parcel_dims":None})
                # Do not store any customer name, address, phone or email.
                g["items"].append({"key":key,"sku":sku,"ean":ean,"name":name,"qty":qty,"unit":unit,"length":length,"width":width,"height":height,"source":source,"estimated_weight":("szacunkowa" in str(source).lower() or "domyślna" in str(source).lower()),"price":grease_price,"knowledge_pending":knowledge_pending})
            if not groups:
                raise ValueError(
                    f"Nie udało się utworzyć żadnego zamówienia z {len(rows)} wierszy CSV. "
                    f"Pominięto: {skipped_no_id} bez numeru zamówienia, "
                    f"{skipped_no_product} bez nazwy produktu. "
                    "Bieżąca lista zamówień nie została zmieniona."
                )
            for oid,g in groups.items():
                self.recalc(g)
                manual_rule=get_manual_order_rule(g)
                if manual_rule:
                    if manual_rule[0] is not None:
                        g["weight"]=float(manual_rule[0]); g["manual_weight"]=True
                        g["weight_source"]="ręczna korekta — najwyższy priorytet"
                        g["estimated_weight"]=False; g["review_level"]="normal"; g["review_reason"]=""
                    if manual_rule[1]:
                        g["dimension"]=str(manual_rule[1]); g["learned"]=True
                        g["dimension_source"]="ręczna korekta — najwyższy priorytet"
                        g["estimated_dimension"]=False
                        g["dimension_reason"]="ręcznie zapamiętana korekta zamówienia"
                # Recheck the carrier limit after applying saved manual weights.
                delivery_norm = unicodedata.normalize("NFKD", (g.get("delivery") or "").lower().replace("ł", "l"))
                delivery_norm = "".join(ch for ch in delivery_norm if not unicodedata.combining(ch))
                if is_allegro_mini_przesylka(g.get("delivery")):
                    limit = 0.5
                    limit_name = "Mini Przesyłka Pocztex"
                elif "pocztex" in delivery_norm and "kurier" in delivery_norm:
                    limit = 20.0
                    limit_name = "Kurier Pocztex"
                else:
                    limit = 10.0
                    limit_name = "pozostali przewoźnicy"
                g["carrier_weight_limit"] = limit
                if float(g.get("weight") or 0) > limit:
                    g["review_level"] = "critical"
                    g["review_reason"] = (
                        f"Waga {float(g.get('weight') or 0):.3f} kg przekracza limit "
                        f"{limit:.1f} kg dla usługi {limit_name}. Sprawdź podział na paczki przed nadaniem."
                    )
                remembered=learned_decision(g)
                if remembered and not manual_rule:
                    if carrier_family(g["delivery"]) != "inpost":
                        g["dimension"] = remembered
                        g["learned"] = True
            # Every import is a new work session. Historical success records remain
            # visible in the archive, but must NEVER remove orders from a newly imported
            # file. Each imported order starts in the active queue and must be processed
            # and verified again before it can be archived in this session.
            active=dict(groups)
            for oid in active:
                self.order_fill_status.pop(oid,None)
                self.order_errors.pop(oid,None)
            self.orders=active; self.checked_orders.clear(); self.select_all_var.set(False); self.refresh()
            self.status.set(
                f"Wczytano {len(groups)} zamówień z {len(rows)} wierszy: "
                f"{len(active)} do obsłużenia. Poprzednie statusy nie blokują ponownego importu. "
                f"Pominięto {skipped_no_id} wierszy bez numeru i {skipped_no_product} bez produktu."
            )
            # New products are queued for optional research; no synchronous web
            # lookup is allowed to delay the import or the start of Apilo filling.
        except Exception as e: messagebox.showerror("Błąd importu",str(e))

    def show_professional_dialog(self, title, lead, details, footer, icon="info"):
        win=tk.Toplevel(self.root)
        win.title(title); win.transient(self.root); win.resizable(False, False)
        win.configure(bg="#15171E")
        win.grab_set()
        outer=tk.Frame(win,bg="#15171E",padx=22,pady=18); outer.pack(fill="both",expand=True)
        accent="#D97706" if icon=="warning" else "#2563EB"
        head=tk.Frame(outer,bg="#15171E"); head.pack(fill="x",pady=(0,12))
        tk.Label(head,text="!" if icon=="warning" else "i",font=("Aptos",15,"bold"),fg="white",bg=accent,width=2,height=1).pack(side="left",padx=(0,11))
        tk.Label(head,text=title,font=("Aptos",13,"bold"),fg="#F4F5FA",bg="#15171E").pack(side="left",anchor="w")
        tk.Label(outer,text=lead,font=("Aptos",10),fg="#D6D9E2",bg="#15171E",wraplength=520,justify="left").pack(fill="x",anchor="w",pady=(0,10))
        if details:
            panel=tk.Frame(outer,bg="#EAF2FC",padx=12,pady=10,highlightthickness=1,highlightbackground="#D2E1F5")
            panel.pack(fill="x",pady=(0,10))
            tk.Label(panel,text=details,font=("Aptos",10),fg="#164E8A",bg="#EAF2FC",justify="left",wraplength=510).pack(anchor="w")
        tk.Label(outer,text=footer,font=("Aptos",9),fg="#AEB5C4",bg="#15171E",wraplength=520,justify="left").pack(fill="x",anchor="w",pady=(0,14))
        btn=tk.Button(outer,text="Rozumiem",font=("Aptos",10,"bold"),bg="#2563EB",fg="white",activebackground="#1D4ED8",activeforeground="white",bd=0,padx=24,pady=8,cursor="hand2",command=win.destroy)
        btn.pack(anchor="e")
        win.update_idletasks()
        # Center relative to the visible PackPilot window, with a screen-center
        # fallback if the main window has not completed its initial layout.
        w,h=win.winfo_reqwidth(),win.winfo_reqheight()
        self.root.update_idletasks()
        rw,rh=self.root.winfo_width(),self.root.winfo_height()
        rx,ry=self.root.winfo_rootx(),self.root.winfo_rooty()
        if rw < 100 or rh < 100:
            sw,sh=win.winfo_screenwidth(),win.winfo_screenheight()
            x,y=(sw-w)//2,(sh-h)//2
        else:
            x=rx+(rw-w)//2; y=ry+(rh-h)//2
        x=max(0,min(x,win.winfo_screenwidth()-w))
        y=max(0,min(y,win.winfo_screenheight()-h))
        win.geometry(f"{w}x{h}+{x}+{y}")
        win.bind("<Return>",lambda e:win.destroy()); win.bind("<Escape>",lambda e:win.destroy())
        btn.focus_set()

    def recalc(self,g):
        total=0; unknown=False; missing_dims=False
        max_l=max_w=sum_h=0.0
        separate_20l=0
        liquid_4_5l=0
        carton_count=0
        for it in g["items"]:
            if it["unit"] is None: unknown=True
            else: total += it["qty"]*it["unit"]
            separate_20l += count_20l_units(it.get("name",""), it.get("qty",1))
            liquid_4_5l += liquid_container_count_4_5l(it.get("name",""), it.get("qty",1))
            carton_count += carton_count_from_name(it.get("name",""), it.get("qty",1))
            grease_pack = grease_400g_pack_count(it.get("name",""), it.get("price"))
            if grease_pack in (12, 24):
                carton_count += (grease_pack // 12) * max(1, int(float(it.get("qty", 1) or 1)))
            if not all(it.get(k) is not None for k in ("length","width","height")):
                missing_dims=True
            else:
                max_l=max(max_l,float(it["length"]))
                max_w=max(max_w,float(it["width"]))
                sum_h += float(it["height"])*float(it["qty"])
        inpost = "inpost" in (g.get("delivery") or "").lower()
        locker_delivery = is_automated_locker_delivery(g.get("delivery"))
        # Paczkomaty InPost i automaty paczkowe innych przewoźników mają limit 10 kg.
        # Nie zaniżamy rzeczywistej wagi; przekroczenie oznaczamy do ręcznej decyzji.
        liquid_parcels = (liquid_4_5l + 3) // 4 if liquid_4_5l else 0
        weight_parcels = 0
        advisory_parcels = 1
        g["multi_label_count"] = 1
        g["multi_reason"] = ""
        g["liquid_4_5l_count"] = liquid_4_5l
        g["carton_count"] = carton_count
        # Each 20 L container is a separate parcel/list. The displayed weight is
        # the weight of one such parcel, not the combined weight of all containers.
        # Waga nie jest automatycznie dzielona na sugerowane paczki.
        # Operator sam decyduje o liczbie listów w Apilo.
        # Weight is always populated for the Apilo form. If any line had no
        # reliable weight, keep the 0.1 kg/item placeholder assigned during
        # import and mark the order red for mandatory review.
        g["estimated_weight"] = bool(unknown or any(it.get("estimated_weight") for it in g.get("items", [])))
        # Always retain the real calculated weight. Carrier limits are checked
        # separately below; never falsify the shipment weight by clipping it.
        g["weight"] = round(total, 3)
        g["unknown"]=False; g["parcel_dims"]=None
        g["review_level"] = "critical" if g["estimated_weight"] else "normal"
        g["review_reason"] = "Waga zawiera wartość zastępczą 0,1 kg/szt. — sprawdź przed nadaniem." if g["estimated_weight"] else ""
        g["dimension_reason"] = ""
        g["estimated_dimension"] = False
        # Explicit shop rule: exactly one 1 L oil bottle as the only order line.
        # This is a special case; do not generalize it to all 1 L products.
        only_item = g.get("items", [None])[0] if len(g.get("items", [])) == 1 else None
        only_name = str((only_item or {}).get("name", "")).lower().replace(",", ".")
        single_1l_oil = bool(
            only_item is not None
            and float(only_item.get("qty", 0) or 0) == 1
            and (
                "olej" in only_name
                or bool(re.search(r"\b\d{1,2}\s*w\s*\d{2}\b", only_name))  # e.g. Shell Helix 5W30
            )
            and not ("black arrow" in only_name or "diesel skydd" in only_name)
            and re.search(r"(?<![0-9])1\s*l\b|(?<![0-9])1000\s*ml\b", only_name)
        )
        delivery_text=(g.get("delivery") or "").lower()
        # Allegro labels this service simply "Allegro MiniPrzesyłka" in some
        # Apilo exports, without the word Pocztex. Normalize Polish diacritics
        # and detect the service name itself; ordinary "Allegro Kurier Pocztex"
        # must NOT be treated as MiniPrzesyłka.
        delivery_normalized=unicodedata.normalize("NFKD", delivery_text.replace("ł", "l"))
        delivery_normalized="".join(ch for ch in delivery_normalized if not unicodedata.combining(ch))
        delivery_compact=re.sub(r"[^a-z0-9]", "", delivery_normalized)
        is_allegro_mini_pocztex=is_allegro_mini_przesylka(g.get("delivery"))
        if is_allegro_mini_pocztex:
            # This service is distinct from ordinary Pocztex and has strict
            # maximum parcel dimensions and mass supplied by the user.
            dims_fit=True
            for it in g.get("items",[]):
                values=[it.get(k) for k in ("length","width","height")]
                if all(v is not None for v in values) and sorted(float(v) for v in values)>[2.0,23.0,32.5]:
                    dims_fit=False
            # MiniPrzesyłka: stałe wymiary usługi 32,5 x 23 x 2 cm i limit 0,5 kg.
            g["dimension"]="30x20x2"
            g["dimension_reason"]="Allegro MiniPrzesyłka: 30x20x2 cm / maks. 0,5 kg"
            g["parcel_dims"]=(30,20,2); g["estimated_dimension"]=True
            g["weight"] = round(total, 3)
            if total > 0.5 or not dims_fit:
                g["review_level"]="critical"
                g["review_reason"]="MiniPrzesyłka przekracza limit 32,5x23x2 cm lub 0,5 kg — sprawdź usługę i paczkę."
        elif (
            total <= 0.1
            and len(g.get("items", [])) == 1
            and physical_unit_count(g["items"][0].get("name", ""), g["items"][0].get("qty", 1)) == 1
            and any(token in (g.get("delivery") or "").lower() for token in ("inpost", "orlen", "dpd", "one allegro", "dhl"))
        ):
            # One small physical item weighing up to 100 g uses the smallest size.
            g["dimension"] = "A" if inpost else "30x20x5"
            g["dimension_reason"] = "pojedynczy mały produkt do 100 g = gabaryt A"
            g["estimated_dimension"] = True
        elif len(g.get("items", [])) == 1 and package_multiplier_from_name(g["items"][0].get("name", "")) >= 12:
            # Large multipacks of 12+ physical units require the largest parcel.
            # InPost uses size C; other supported carriers use 30x30x30 cm.
            pack_count = package_multiplier_from_name(g["items"][0].get("name", ""))
            g["dimension"] = "C" if inpost else "30x30x30"
            g["dimension_reason"] = f"zestaw {pack_count} sztuk: gabaryt C / 30x30x30 cm"
            g["estimated_dimension"] = True
        elif len(g.get("items",[]))==1 and physical_unit_count(g["items"][0].get("name",""),g["items"][0].get("qty",1))==1 and re.search(r"(?<![0-9])500\s*ml\b",str(g["items"][0].get("name","" )).lower()) and any(token in str(g["items"][0].get("name","" )).lower() for token in ("cx","boll")):
            g["dimension"]="A" if inpost else "30x20x5"; g["dimension_reason"]="pojedynczy produkt CX/Boll 500 ml = mały gabaryt A"; g["estimated_dimension"]=True
        elif len(g.get("items",[]))==1 and "silikon" in str(g["items"][0].get("name","" )).lower() and re.search(r"(?<![0-9])210\s*g\b",str(g["items"][0].get("name","" )).lower()):
            count=physical_unit_count(g["items"][0].get("name",""),g["items"][0].get("qty",1))
            cls="A" if count<=2 else "B"; g["dimension"]=cls if inpost else ("30x20x5" if cls=="A" else "30x20x15"); g["dimension_reason"]=f"silikon 210 g: {count} szt. = gabaryt {cls}"; g["estimated_dimension"]=True
        elif single_1l_oil:
            if inpost:
                g["dimension"] = "A"
                g["dimension_reason"] = "pojedynczy olej 1L jako jedyny produkt = InPost A"
            else:
                g["dimension"] = "30x20x5"
                g["dimension_reason"] = "pojedynczy olej 1L jako jedyny produkt = 30x20x5 cm"
            g["estimated_dimension"] = True
        elif separate_20l:
            g["dimension"] = "C"
            g["dimension_reason"] = "20 L: każdy pojemnik to osobna przesyłka/list"
            g["estimated_dimension"] = True
        elif inpost and len(g.get("items", []))==2 and all(("olej" in str(it.get("name","")).lower()) for it in g.get("items",[])) and sorted(round(float(volume_from_name(it.get("name", "")) or 0)*float(it.get("qty",1) or 1),2) for it in g.get("items",[])) in ([1.0,4.0],[1.0,5.0]):
            g["dimension"]="B"; g["dimension_reason"]="InPost: połączenie olejów 4L+1L lub 5L+1L = gabaryt B"; g["estimated_dimension"]=True
        elif mixed_order_requires_c(g.get("items", []), liquid_4_5l, carton_count):
            # Conservative warehouse packing: mixed orders containing a 4-5 L
            # canister plus any other product, or an XBrake x12 multipack plus
            # a grease carton, are deliberately upsized to C. This is a whole-
            # order rule and applies to every carrier.
            g["dimension"] = "C" if inpost else "30x30x30"
            g["dimension_reason"] = "zamówienie mieszane z dużym płynem lub dużym zestawem + inne produkty = bezpieczny zapas gabarytu C"
            g["estimated_dimension"] = True
        elif liquid_4_5l >= 5:
            # 5+ canisters means multiple parcels (max four / 20 kg each).
            # Use C consistently for every carrier; create no extra shipment.
            g["dimension"] = "C" if inpost else "30x30x30"
            g["dimension_reason"] = f"płyny 4–5 L: {liquid_4_5l} kanistrów, podział na {liquid_parcels} paczki; gabaryt C"
            g["estimated_dimension"] = True
        elif is_small_glue_order(g.get("items", [])):
            g["dimension"] = "A" if inpost else "30x20x5"
            g["dimension_reason"] = "małe kleje/kleje epoksydowe: 1–5 sztuk = gabaryt A / 30x20x5 cm"
            g["estimated_dimension"] = True
        elif len(g.get("items", [])) == 1 and physical_unit_count(g["items"][0].get("name", ""), g["items"][0].get("qty", 1)) == 1 and is_small_accessory_name(g["items"][0].get("name", "")) and total <= 0.5:
            g["dimension"] = "A" if inpost else "30x20x5"
            g["dimension_reason"] = "pojedynczy drobny produkt/akcesorium = gabaryt A / 30x20x5 cm"
            g["estimated_dimension"] = True
        elif is_allegro_mini_kurier24(g.get("delivery")):
            # Allegro miniKurier24 in the current Apilo form uses radio choices
            # A/B/C (not the old 30x10x5 custom-dimensions widget).
            # Use the same whole-order sizing policy as standard InPost.
            names = [str(it.get("name", "")) for it in g.get("items", [])]
            physical_count = sum(physical_unit_count(it.get("name", ""), it.get("qty", 1)) for it in g.get("items", []))
            has_large_item = False
            towel_count = 0
            for it in g.get("items", []):
                title = str(it.get("name", "")).lower().replace(",", ".")
                normalized = unicodedata.normalize("NFKD", title)
                normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
                count = physical_unit_count(title, it.get("qty", 1))
                if "recznik" in normalized:
                    towel_count += count
                if (re.search(r"(?<![0-9])(?:1\s*l|1000\s*ml|[1-9][0-9]*\s*l)\b", title)
                    or re.search(r"(?<![0-9])(?:300|500|600)\s*ml\b", title)
                    or any(token in title for token in ("cx xbrake", "xbrake"))
                    or package_multiplier_from_name(title) > 1):
                    has_large_item = True
            if total >= 8.0:
                g["dimension"] = "C"
                g["dimension_reason"] = "miniKurier24: waga co najmniej 8 kg = gabaryt C"
            elif has_large_item or physical_count > 1 or towel_count > 1:
                g["dimension"] = "B"
                g["dimension_reason"] = "miniKurier24: większy produkt lub kilka produktów = gabaryt B"
            else:
                g["dimension"] = "A"
                g["dimension_reason"] = "miniKurier24: pojedynczy drobny produkt = gabaryt A"
            g["estimated_dimension"] = True
        elif carton_count:
            # Black Arrow Diesel Skydd 1L carton x12 is specifically InPost C,
            # even when there is only one carton. Other carton rules stay unchanged.
            skydd_carton = any(
                "black arrow" in str(it.get("name", "")).lower()
                and "diesel" in str(it.get("name", "")).lower()
                and "skydd" in str(it.get("name", "")).lower()
                and diesel_skydd_carton_total_weight(it.get("name", ""), it.get("qty", 1)) is not None
                for it in g.get("items", [])
            )
            if "inpost" in (g.get("delivery") or "").lower():
                g["dimension"] = "C" if skydd_carton else ("B" if carton_count == 1 else "C")
                g["dimension_reason"] = ("Black Arrow Diesel Skydd karton x12 = InPost C" if skydd_carton else f"kartony zbiorcze: {carton_count}; 1 karton = B, więcej = C")
            else:
                g["dimension"] = "30x20x15" if carton_count == 1 else "30x30x30"
                g["dimension_reason"] = f"kartony zbiorcze: {carton_count}; 1 karton = 30x20x15 (B), więcej = 30x30x30 (C)"
            g["estimated_dimension"] = True
        elif grease_cartridge_count(g.get("items", [])) > 0 and len(g.get("items", [])) == 1:
            # Generic rule for 400 g grease cartridges across brands.
            # Carton quantities are handled above; 1 cartridge = A, 2-11 = B.
            grease_count = grease_cartridge_count(g.get("items", []))
            if "inpost" in (g.get("delivery") or "").lower():
                g["dimension"] = "A" if grease_count == 1 else ("B" if grease_count <= 12 else "C")
                g["dimension_reason"] = f"smar 400 g w kartuszach: {grease_count} szt. = gabaryt {g['dimension']}"
            else:
                g["dimension"] = "30x20x5" if grease_count == 1 else ("30x20x15" if grease_count <= 12 else "30x30x30")
                g["dimension_reason"] = f"smar 400 g w kartuszach: {grease_count} szt. = {g['dimension']}"
            g["estimated_dimension"] = True
        elif "inpost" in (g.get("delivery") or "").lower():
            # Evaluate the whole order, not a single line. Explicit large products
            # and mixed orders require B; one small item/towel may use A.
            names = [str(it.get("name", "")) for it in g.get("items", [])]
            physical_count = sum(physical_unit_count(it.get("name", ""), it.get("qty", 1)) for it in g.get("items", []))
            has_large_item = False
            has_tiny_or_towel = False
            towel_count = 0
            for it in g.get("items", []):
                title = str(it.get("name", "")).lower().replace(",", ".")
                multiplier = physical_unit_count(title, it.get("qty", 1))
                normalized_title = unicodedata.normalize("NFKD", title)
                normalized_title = "".join(ch for ch in normalized_title if not unicodedata.combining(ch))
                if "recznik" in normalized_title:
                    towel_count += multiplier
                if is_tiny_scent_name(title) or is_small_accessory_name(title):
                    has_tiny_or_towel = True
                # 300/500/600 ml CX products and liquids >=1L are at least B.
                if re.search(r"(?<![0-9])(?:1\s*l|1000\s*ml|[1-9][0-9]*\s*l)\b", title) or \
                   re.search(r"(?<![0-9])(?:300|500|600)\s*ml\b", title) or \
                   any(token in title for token in ("cx xbrake", "xbrake")):
                    has_large_item = True
                if package_multiplier_from_name(title) > 1:
                    has_large_item = True
            if total >= 8.0:
                g["dimension"] = "C"
                g["dimension_reason"] = "InPost: łączna waga co najmniej 8 kg = gabaryt C"
            elif has_large_item or physical_count > 1 or towel_count > 1:
                g["dimension"] = "B"
                g["dimension_reason"] = "InPost: większy produkt, zestaw lub kilka produktów = gabaryt B"
            elif total <= 0.5:
                g["dimension"] = "A"
                g["dimension_reason"] = "InPost: pojedynczy drobny produkt = gabaryt A"
            else:
                g["dimension"] = "B"
                g["dimension_reason"] = "InPost: produkt wymaga gabarytu B"
            g["estimated_dimension"] = True
        else:
            # Non-InPost: one small item uses A (30x20x5).
            # Larger orders retain the existing larger parcel presets.
            if is_small_glue_order(g.get("items", [])):
                g["dimension"] = "30x20x5"
                g["dimension_reason"] = "małe kleje/kleje epoksydowe: 1–5 sztuk = 30x20x5 cm"
            elif len(g.get("items", [])) == 1 and physical_unit_count(g["items"][0].get("name", ""), g["items"][0].get("qty", 1)) == 1 and is_small_accessory_name(g["items"][0].get("name", "")) and total <= 0.5:
                g["dimension"] = "30x20x5"
                g["dimension_reason"] = "pojedynczy drobny produkt/akcesorium = gabaryt A (30x20x5)"
            else:
                g["dimension"] = "30x30x30" if total >= 8.0 else "30x20x15"
                g["dimension_reason"] = (
                    "większa paczka: waga/pojemność co najmniej 8 kg/l = gabaryt C (30x30x30)"
                    if total >= 8.0 else
                    "standardowy rozmiar B (30x20x15)"
                )
            g["estimated_dimension"] = True

        # A saved single-product packing profile is carrier-independent by
        # default; carrier-specific overrides take precedence when present.
        if not is_allegro_mini_pocztex and len(g.get("items",[]))==1 and physical_unit_count(g["items"][0].get("name",""),g["items"][0].get("qty",1))==1:
            it=g["items"][0]; pkey=str(it.get("key") or it.get("sku") or it.get("ean") or it.get("name") or "")
            rule=get_product_packaging_rule(pkey)
            if rule:
                carrier=(g.get("delivery") or "").lower()
                carrier_key=next((k for k in ("inpost","orlen","dpd","dhl","pocztex") if k in carrier),None)
                override=rule.get(carrier_key) if carrier_key else None
                mapped=override or carrier_dimension_from_class(rule.get("package_class"),carrier)
                if mapped:
                    g["dimension"]=mapped; g["dimension_reason"]="zapamiętany profil pakowania produktu"; g["estimated_dimension"]=False
        if any(it.get("knowledge_pending") for it in g.get("items",[])):
            # New/unknown products still receive a usable proposed parcel size.
            # B is the universal fallback requested by the operator. Keep it
            # visibly red until the user accepts or corrects the proposal.
            if not g.get("dimension") or g.get("dimension") in ("DO USTALENIA", ""):
                if inpost:
                    g["dimension"] = "B"
                else:
                    g["dimension"] = "30x20x15"
                g["estimated_dimension"] = True
            g["dimension_reason"] = "Domyślny gabaryt B — nowy produkt wymaga sprawdzenia."
            g["review_level"] = "critical"
            g["review_reason"] = g.get("review_reason") or "Nowy produkt bez zatwierdzonej reguły pakowania — sprawdź wagę i gabaryt."

        # Global whole-order priority: from 8 kg (inclusive), choose the largest
        # parcel class C, even if an earlier product-specific/automatic rule
        # suggested A or B. Keep the existing calculated shipment weight and
        # carrier limits unchanged. MiniPrzesyłka Pocztex is excluded because
        # its service dimensions are fixed and it must instead be flagged.
        if total >= 8.0 and not is_allegro_mini_pocztex:
            delivery_compact_for_size = normalized_delivery_compact(g.get("delivery"))
            uses_abc_classes = (
                inpost
                or is_allegro_mini_kurier24(g.get("delivery"))
                or "paczkomat" in delivery_compact_for_size
            )
            g["dimension"] = "C" if uses_abc_classes else "30x30x30"
            g["dimension_reason"] = "priorytet wagi: łączna waga zamówienia >= 8 kg = gabaryt C"
            g["estimated_dimension"] = True

        # Confirmed service limits: MiniPrzesyłka Pocztex 0.5 kg,
        # Kurier Pocztex 20 kg, all other courier services 10 kg.
        delivery_norm = unicodedata.normalize("NFKD", (g.get("delivery") or "").lower().replace("ł", "l"))
        delivery_norm = "".join(ch for ch in delivery_norm if not unicodedata.combining(ch))
        if is_allegro_mini_pocztex:
            carrier_limit = 0.5
            carrier_limit_name = "Mini Przesyłka Pocztex"
        elif "pocztex" in delivery_norm and "kurier" in delivery_norm:
            carrier_limit = 20.0
            carrier_limit_name = "Kurier Pocztex"
        else:
            carrier_limit = 10.0
            carrier_limit_name = "pozostali przewoźnicy"
        g["carrier_weight_limit"] = carrier_limit
        if float(g.get("weight") or 0) > carrier_limit:
            g["review_level"] = "critical"
            g["review_reason"] = (
                f"Waga {float(g.get('weight') or 0):.3f} kg przekracza limit "
                f"{carrier_limit:.1f} kg dla usługi {carrier_limit_name}. "
                "Sprawdź podział na paczki przed nadaniem."
            )

    def on_tree_click(self,event):
        region=self.tree.identify("region",event.x,event.y)
        col=self.tree.identify_column(event.x)
        iid=self.tree.identify_row(event.y)
        if region in ("tree", "cell") and col=="#0" and iid and iid in self.orders:
            if iid in self.checked_orders:
                self.checked_orders.remove(iid)
            else:
                self.checked_orders.add(iid)
            self.select_all_var.set(bool(self.orders) and len(self.checked_orders)==len(self.orders))
            self.refresh()
            return "break"

    def carrier_matches(self, delivery, selected=None):
        selected = self.selected_carriers
        if "Wszystkie" in selected:
            return True
        if not selected:
            return False
        d = (delivery or "").lower()
        checks = {
            "InPost": "inpost" in d,
            "Orlen": "orlen" in d,
            "DPD": "dpd" in d,
            "DHL": "dhl" in d,
            "One Allegro": "one" in d or "allegro one" in d,
            "Pocztex": "pocztex" in d,
        }
        return any(checks.get(name, False) for name in selected)

    def on_carrier_filter(self, changed):
        # "Wszystkie" is an exclusive mode. Individual carriers are multi-select.
        if changed == "Wszystkie":
            if self.carrier_vars["Wszystkie"].get():
                self.selected_carriers = {"Wszystkie"}
            else:
                self.selected_carriers = set()
        else:
            # Selecting or deselecting any individual carrier exits "Wszystkie".
            self.selected_carriers.discard("Wszystkie")
            if self.carrier_vars[changed].get():
                self.selected_carriers.add(changed)
            else:
                self.selected_carriers.discard(changed)

        # Synchronize EVERY checkbox from the authoritative selection set.
        # This prevents stale checked states when switching back to "Wszystkie".
        for name, var in self.carrier_vars.items():
            var.set(name in self.selected_carriers)

        self.refresh()
        if "Wszystkie" in self.selected_carriers:
            label="Wszystkie"
        elif self.selected_carriers:
            label=", ".join(x for x in ("InPost","Orlen","DPD","DHL","One Allegro","Pocztex") if x in self.selected_carriers)
        else:
            label="brak przewoźników"
        self.status.set(f"Filtr: {label} • wyświetlono {len(self.visible_order_ids())} z {len(self.orders)} zamówień.")

    def visible_order_ids(self):
        term = str(getattr(self, "order_search_var", tk.StringVar()).get() or "").strip().casefold()
        return [
            oid for oid, order in self.orders.items()
            if self.carrier_matches(order.get("delivery", ""))
            and (not term or term in str(oid).casefold())
        ]

    # Legacy single-choice combobox handler removed. The carrier controls above
    # use on_carrier_filter(changed) and must remain the sole handler for them.

    def on_orders_tab_changed(self, event=None):
        """Keep the shared left-rail checkbox synchronized with the active list."""
        if self._completed_tab_is_active():
            visible = set(self.completed_tree.get_children(""))
            checked = bool(visible) and visible.issubset(self.checked_completed_records)
        else:
            visible = set(self.visible_order_ids())
            checked = bool(visible) and visible.issubset(self.checked_orders)
        self.select_all_var.set(checked)

    def _completed_tab_is_active(self):
        """Return True when the completed-orders archive is the active tab."""
        try:
            return self.tabs.index(self.tabs.select()) == 1
        except Exception:
            return False

    def toggle_all(self):
        """The left-rail select-all control follows the currently active tab."""
        if self._completed_tab_is_active():
            visible = set(self.completed_tree.get_children(""))
            if self.select_all_var.get():
                self.checked_completed_records.update(
                    rid for rid in visible if rid in self.completed_orders
                )
            else:
                self.checked_completed_records.difference_update(visible)
            self.refresh()
            count = len(visible & self.checked_completed_records)
            self.status.set(
                f"Zaznaczono {count} z {len(visible)} widocznych wykonanych zamówień."
            )
            return

        visible=set(self.visible_order_ids())
        if self.select_all_var.get():
            self.checked_orders.update(visible)
        else:
            self.checked_orders.difference_update(visible)
        self.refresh()

    def delete_checked(self):
        """Delete selections from the active tab, not always from the active list."""
        if self._completed_tab_is_active():
            return self.delete_checked_completed()
        targets=[oid for oid in self.checked_orders if oid in self.orders]
        if not targets:
            messagebox.showinfo("Brak zaznaczeń","Zaznacz checkboxem zamówienia, które chcesz usunąć.")
            return
        answer=messagebox.askyesno("Potwierdź usuwanie",f"Czy na pewno usunąć {len(targets)} zaznaczonych zamówień z bieżącej listy?\n\nBaza produktów i zapamiętane reguły uczenia nie zostaną usunięte.")
        if not answer:return
        for oid in targets:
            order=self.orders.get(oid)
            if order is not None:
                record_id=processing_record_id(oid,order_signature(order))
                c=db(); c.execute("DELETE FROM order_processing WHERE record_id=? AND state='error'",(record_id,)); c.commit(); c.close()
            self.orders.pop(oid,None)
            self.order_fill_status.pop(oid,None)
            self.order_errors.pop(oid,None)
        self.checked_orders.clear()
        self.select_all_var.set(False)
        self.refresh()
        self.status.set(f"Usunięto {len(targets)} zamówień z bieżącej listy.")

    @staticmethod
    def _wrap_table_text(value, max_chars):
        """Wrap long cell contents into visible lines without horizontal scrolling."""
        value = str(value or "")
        wrapped = []
        for raw_line in value.splitlines() or [""]:
            wrapped.extend(textwrap.wrap(raw_line, width=max(8, int(max_chars)),
                                         break_long_words=True, break_on_hyphens=True) or [""])
        return "\n".join(wrapped)

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        self.completed_tree.delete(*self.completed_tree.get_children())
        self.checked_orders.intersection_update(self.orders.keys())
        visible_ids=self.visible_order_ids()
        if not self._completed_tab_is_active():
            self.select_all_var.set(
                bool(visible_ids)
                and all(oid in self.checked_orders for oid in visible_ids)
            )
        # Card-style rows use a single wide text cell. Wrap content to the
        # available width and grow row height so every product and detail stays visible.
        card_width = max(520, self.tree.winfo_width() - 230)
        product_chars = max(42, int(card_width / 8.0))
        status_chars = 20
        max_lines = 1
        for oid in visible_ids:
            order = self.orders[oid]
            product_line_count = sum(
                max(1, len(self._wrap_table_text(
                    f'{item["name"]} × {item["qty"]:g}', product_chars).splitlines()))
                for item in order.get("items", [])
            )
            max_lines = max(max_lines, 3 + product_line_count)
        for entry in self.completed_orders.values():
            archived_items = entry.get("order", {}).get("items", [])
            product_line_count = sum(
                max(1, len(self._wrap_table_text(
                    f'{item.get("name", "")} × {float(item.get("qty", 0) or 0):g}',
                    product_chars).splitlines()))
                for item in archived_items
            )
            max_lines = max(max_lines, 3 + product_line_count)
        card_row_height = max(94, min(320, 17 * max_lines + 26))
        self.tree_style.configure("Orders.Treeview", rowheight=card_row_height, font=("Aptos", 11))
        self.tree_style.configure("Completed.Treeview", rowheight=card_row_height, font=("Aptos", 11))
        for oid in visible_ids:
            order = self.orders[oid]
            product_text = "\n".join(
                self._wrap_table_text(f'{item["name"]} × {item["qty"]:g}', product_chars)
                for item in order.get("items", [])
            )
            max_lines = max(max_lines, len(product_text.splitlines()),
                            len(self._wrap_table_text(
                                "BŁĄD WPISYWANIA — PONÓW" if self.order_fill_status.get(oid)=="error"
                                else ("SPRAWDŹ KONIECZNIE" if order.get("review_level")=="critical" or order.get("estimated_weight")
                                      else ("DO SPRAWDZENIA" if order.get("estimated_dimension") and not order.get("learned")
                                            else ("GOTOWE • Z BAZY" if order.get("learned") else "GOTOWE"))),
                                status_chars).splitlines()))
        for entry in self.completed_orders.values():
            archived_items = entry.get("order", {}).get("items", [])
            archived_lines = sum(
                max(1, len(self._wrap_table_text(
                    f'{item.get("name", "")} × {float(item.get("qty", 0) or 0):g}',
                    product_chars).splitlines()))
                for item in archived_items
            )
            archived_status = ("SPRAWDŹ KONIECZNIE" if entry.get("state") == "success_review_critical"
                               else ("DO SPRAWDZENIA" if entry.get("state") == "success_review" else "GOTOWE"))
            max_lines = max(max_lines, archived_lines,
                            len(self._wrap_table_text(archived_status, status_chars).splitlines()))
        # Treeview uses one shared row height for every record. Keep it compact
        # so one unusually long order cannot create huge empty blocks everywhere.
        # The card content is rendered on separate lines; longer orders remain
        # editable through the existing double-click editor.
        # Extra breathing room between order title, product list and shipment
        # details; the two blank text lines are intentional visual separators.
        products_row_height = 158
        self.tree_style.configure("Orders.Treeview", rowheight=products_row_height, font=("Aptos", 11))
        self.tree_style.configure("Completed.Treeview", rowheight=products_row_height, font=("Aptos", 11))
        for oid in visible_ids:
            g=self.orders[oid]
            if self.order_fill_status.get(oid)=="error":
                status="BŁĄD WPISYWANIA — PONÓW"
            elif g.get("review_level") == "critical" or g.get("estimated_weight"):
                status="SPRAWDŹ KONIECZNIE"
            elif g.get("estimated_dimension") and not g.get("learned"):
                status="DO SPRAWDZENIA"
            elif g.get("learned"):
                status="GOTOWE • Z BAZY"
            else:
                status="GOTOWE"
            checkbox_image = self._order_checkbox_image(oid in self.checked_orders)
            fill_state=self.order_fill_status.get(oid)
            row_tags=("fill_error",) if (fill_state=="error" or g.get("review_level")=="critical" or not g.get("weight") or not g.get("dimension")) else (("review_required",) if g.get("estimated_dimension") and not g.get("learned") else (("checked_order",) if oid in self.checked_orders else ()))
            product_lines = [self._wrap_table_text(f'• {item["name"]} × {item["qty"]:g}', product_chars)
                             for item in g.get("items", [])]
            products_text = "\n".join(product_lines) if product_lines else "—"
            real_weight = float(g.get("weight", 0) or 0)
            display_limit = carrier_weight_limit(g.get("delivery", ""))
            shipment_weight = min(real_weight, display_limit)
            weight_label = f"{shipment_weight:.3f} kg"
            if real_weight > display_limit:
                weight_label += f" (obliczona: {real_weight:.3f} kg; limit: {display_limit:.1f} kg)"
            card_text = (
                f"ZAMÓWIENIE  {oid}\n\n"
                f"{products_text}\n\n"
                f"PRZEWOŹNIK: {g.get('delivery', '—')}     •     WAGA: {weight_label}     •     GABARYT: {g['dimension']}"
            )
            self.tree.insert("", "end", iid=oid, tags=row_tags,
                image=checkbox_image, values=(card_text, status))
        completed_term = str(getattr(self, "completed_search_var", tk.StringVar()).get() or "").strip().casefold()
        for record_id, entry in self.completed_orders.items():
            oid=entry["id"]
            completed_order = entry.get("order", {})
            if not self.carrier_matches(completed_order.get("delivery", "")):
                continue
            if completed_term and completed_term not in str(oid).casefold():
                continue
            g=entry["order"]
            product_lines = [f'{item.get("name", "")} × {float(item.get("qty", 0) or 0):g}'
                             for item in g.get("items", [])]
            products_text = "\n".join(
                self._wrap_table_text(f'• {line}', product_chars) for line in product_lines
            ) if product_lines else "—"
            critical = g.get("review_level") == "critical" or entry.get("state") == "success_review_critical"
            review = entry.get("state") == "success_review" or bool(g.get("review_required"))
            tag = "fill_error" if critical else ("completed_review" if review else "fill_success")
            label = "SPRAWDŹ KONIECZNIE" if critical else ("DO SPRAWDZENIA" if review else "GOTOWE")
            real_weight = float(g.get("weight", 0) or 0)
            display_limit = carrier_weight_limit(g.get("delivery", ""))
            shipment_weight = min(real_weight, display_limit)
            weight_label = f"{shipment_weight:.3f} kg"
            if real_weight > display_limit:
                weight_label += f" (obliczona: {real_weight:.3f} kg; limit: {display_limit:.1f} kg)"
            card_text = (
                f"ZAMÓWIENIE  {oid}\n\n{products_text}\n\n"
                f"PRZEWOŹNIK: {g.get('delivery', '—')}   •   WAGA: {weight_label}   •   GABARYT: {g.get('dimension', '')}"
            )
            checkbox_image = self._order_checkbox_image(record_id in self.checked_completed_records)
            self.completed_tree.insert("", "end", iid=record_id,
                tags=(tag,), image=checkbox_image, values=(card_text, label))
        visible_completed_ids = set(self.completed_tree.get_children())
        all_completed_visible_checked = bool(visible_completed_ids) and visible_completed_ids.issubset(self.checked_completed_records)
        if self._completed_tab_is_active():
            self.select_all_var.set(all_completed_visible_checked)
        if hasattr(self, "completed_select_all_button"):
            self.completed_select_all_button.configure(
                text="☑  Odznacz wszystkie" if all_completed_visible_checked else "☑  Zaznacz wszystkie"
            )

    def selected_completed_record_id(self):
        selected = self.completed_tree.selection()
        return selected[0] if selected else None

    def edit_completed_selected(self):
        record_id = self.selected_completed_record_id()
        if not record_id or record_id not in self.completed_orders:
            messagebox.showinfo("Wybierz zamówienie", "Zaznacz zamówienie w zakładce Wykonane / uzupełnione.")
            return
        entry = self.completed_orders[record_id]
        oid = entry["id"]
        g = entry["order"]
        self._editing_completed_record = record_id
        self._editing_completed_entry = entry
        self._editing_completed_order = g
        self._open_order_editor(oid, g, completed_record_id=record_id)

    def selected_id(self):
        sel=self.tree.selection()
        if not sel:
            return None
        iid=sel[0]
        if iid in self.orders:
            return iid
        parent=self.tree.parent(iid)
        return parent if parent in self.orders else None

    def edit_selected(self):
        """Open editor for an active order."""
        oid = self.selected_id()
        if not oid:
            messagebox.showinfo("Wybierz zamówienie", "Zaznacz zamówienie w tabeli.")
            return
        self._open_order_editor(oid, self.orders[oid], completed_record_id=None)

    def _open_order_editor(self, oid, g, completed_record_id=None):
        """Modern manual order editor shared by active and completed orders."""
        win = ctk.CTkToplevel(self.root)
        win.title("PackPilot – Ręczna edycja zamówienia")
        # Stały, większy rozmiar okna edycji — gabaryty A/B/C mają
        # wystarczająco dużo miejsca i nie zwężają całego formularza.
        dialog_w, dialog_h = 920, 660
        win.geometry(f"{dialog_w}x{dialog_h}")
        win.minsize(860, 620)
        win.configure(fg_color="#11131A")
        win.transient(self.root)

        # Wyśrodkuj okno względem głównego okna PackPilot, a nie całego ekranu.
        self.root.update_idletasks()
        win.update_idletasks()
        parent_x = self.root.winfo_rootx()
        parent_y = self.root.winfo_rooty()
        parent_w = self.root.winfo_width()
        parent_h = self.root.winfo_height()
        pos_x = parent_x + max(0, (parent_w - dialog_w) // 2)
        pos_y = parent_y + max(0, (parent_h - dialog_h) // 2)
        screen_w = win.winfo_screenwidth()
        screen_h = win.winfo_screenheight()
        pos_x = min(max(0, pos_x), max(0, screen_w - dialog_w))
        pos_y = min(max(0, pos_y), max(0, screen_h - dialog_h))
        win.geometry(f"{dialog_w}x{dialog_h}+{pos_x}+{pos_y}")
        win.grab_set()
        win.lift()
        win.focus_force()

        C = {
            "bg": "#11131A", "panel": "#1B1E27", "panel2": "#222631",
            "panel3": "#292E3A", "border": "#343B4B", "text": "#F4F5FA",
            "muted": "#AEB6C7", "purple": "#7657F6", "purple_hover": "#8B74FF",
            "green": "#16A765", "green_hover": "#138B56", "yellow": "#E7B85C",
            "red": "#D94B63"
        }
        font_family = "Aptos"
        root = ctk.CTkFrame(win, fg_color=C["bg"], corner_radius=0)
        root.pack(fill="both", expand=True, padx=18, pady=16)

        header = ctk.CTkFrame(root, fg_color="transparent")
        header.pack(fill="x", pady=(0, 14))
        ctk.CTkLabel(header, text="✎  Ręczna edycja zamówienia",
                     text_color=C["text"], font=ctk.CTkFont(family=font_family, size=24, weight="bold")).pack(anchor="w")
        ctk.CTkLabel(header, text="Popraw wagę i gabaryt przesyłki. Zmiany zostaną zapisane dla wybranego zamówienia.",
                     text_color=C["muted"], font=ctk.CTkFont(family=font_family, size=12),
                     wraplength=740, justify="left").pack(anchor="w", pady=(4, 0))

        order_card = ctk.CTkFrame(root, fg_color=C["panel2"], corner_radius=14,
                                  border_width=1, border_color=C["border"])
        order_card.pack(fill="x", pady=(0, 12))
        ctk.CTkLabel(order_card, text="▣  NUMER ZAMÓWIENIA", text_color=C["muted"],
                     font=ctk.CTkFont(family=font_family, size=10, weight="bold")).pack(anchor="w", padx=18, pady=(12, 0))
        ctk.CTkLabel(order_card, text=oid, text_color=C["text"],
                     font=ctk.CTkFont(family=font_family, size=22, weight="bold")).pack(anchor="w", padx=18, pady=(2, 13))

        controls = ctk.CTkFrame(root, fg_color="transparent")
        controls.pack(fill="x", pady=(0, 12))
        controls.grid_columnconfigure((0, 1), weight=1, uniform="edit")

        weight_card = ctk.CTkFrame(controls, fg_color=C["panel"], corner_radius=15,
                                   border_width=1, border_color=C["border"])
        weight_card.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        ctk.CTkLabel(weight_card, text="⚖  Łączna waga przesyłki (kg)", text_color=C["text"],
                     font=ctk.CTkFont(family=font_family, size=13, weight="bold")).pack(anchor="w", padx=16, pady=(15, 2))
        ctk.CTkLabel(weight_card, text="Możesz poprawić ręcznie", text_color=C["muted"],
                     font=ctk.CTkFont(family=font_family, size=10)).pack(anchor="w", padx=16)
        original_weight = round(float(g.get("weight") or 0), 3)
        original_dimension = str(g.get("dimension") or "")
        wvar = tk.StringVar(value=f'{g["weight"]:.3f}')
        weight_entry = ctk.CTkEntry(weight_card, textvariable=wvar, height=46, corner_radius=10,
                                    fg_color=C["panel2"], border_color=C["border"], text_color=C["text"],
                                    font=ctk.CTkFont(family=font_family, size=18, weight="bold"))
        weight_entry.pack(fill="x", padx=16, pady=(10, 16))

        dimension_card = ctk.CTkFrame(controls, fg_color=C["panel"], corner_radius=15,
                                      border_width=1, border_color=C["border"])
        dimension_card.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        ctk.CTkLabel(dimension_card, text="▣  Gabaryt / wymiary", text_color=C["text"],
                     font=ctk.CTkFont(family=font_family, size=13, weight="bold")).pack(anchor="w", padx=16, pady=(15, 12))
        dvar = tk.StringVar(value=g["dimension"])
        is_inpost = "inpost" in g["delivery"].lower()
        is_mini = "minikurier" in g["delivery"].lower().replace(" ", "")
        opts = (["A", "B", "C", "30x10x5"] if is_mini else ["A", "B", "C"]) if is_inpost else ["30x20x5", "30x20x15", "30x30x30", "Własne"]
        if is_inpost:
            size_row = ctk.CTkFrame(dimension_card, fg_color="transparent")
            size_row.pack(fill="x", padx=12, pady=(0, 15))
            for option in opts:
                ctk.CTkButton(size_row, text=option, height=43, corner_radius=10,
                              fg_color=C["purple"] if dvar.get() == option else C["panel3"],
                              hover_color=C["purple_hover"], text_color="#FFFFFF",
                              font=ctk.CTkFont(family=font_family, size=14, weight="bold"),
                              command=lambda value=option: (dvar.set(value), refresh_size_buttons())).pack(side="left", expand=True, fill="x", padx=4)
            size_buttons = size_row.winfo_children()
            def refresh_size_buttons():
                for button, option in zip(size_buttons, opts):
                    button.configure(fg_color=C["purple"] if dvar.get() == option else C["panel3"])
        else:
            ctk.CTkOptionMenu(dimension_card, variable=dvar, values=opts, height=43,
                              fg_color=C["panel3"], button_color=C["purple"],
                              button_hover_color=C["purple_hover"], text_color=C["text"],
                              font=ctk.CTkFont(family=font_family, size=13)).pack(fill="x", padx=16, pady=(0, 15))

        dims = g.get("parcel_dims")
        dims_text = ("Szacowane wymiary paczki: " + " × ".join(f"{x:.1f}" for x in dims) + " cm") if dims else "Brak wymiarów produktów — uzupełnij je w edycji pozycji."
        info_card = ctk.CTkFrame(root, fg_color=C["panel"], corner_radius=13,
                                 border_width=1, border_color=C["border"])
        info_card.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(info_card, text="▣  INFORMACJE O PACZCE", text_color=C["muted"],
                     font=ctk.CTkFont(family=font_family, size=10, weight="bold")).pack(anchor="w", padx=15, pady=(11, 3))
        ctk.CTkLabel(info_card, text=dims_text, text_color=C["text"],
                     font=ctk.CTkFont(family=font_family, size=12), wraplength=730,
                     justify="left").pack(anchor="w", padx=15, pady=(0, 10))

        note = g.get("dimension_reason") or "Automatyczny dobór na podstawie wymiarów zapisanych produktów."
        note_card = ctk.CTkFrame(root, fg_color=C["panel2"], corner_radius=13,
                                 border_width=1, border_color=C["border"])
        note_card.pack(fill="x", pady=(0, 12))
        ctk.CTkLabel(note_card, text="ⓘ  PODPOWIEDŹ PACKPILOT", text_color=C["purple_hover"],
                     font=ctk.CTkFont(family=font_family, size=10, weight="bold")).pack(anchor="w", padx=15, pady=(10, 2))
        ctk.CTkLabel(note_card, text=note, text_color=C["muted"],
                     font=ctk.CTkFont(family=font_family, size=11), wraplength=730,
                     justify="left").pack(anchor="w", padx=15, pady=(0, 10))

        def save():
            # Keep the callback responsive and surface database errors instead of
            # leaving the user with a button that appears to do nothing.
            try:
                raw_weight = wvar.get().strip().replace(" ", "").replace(",", ".")
                val = float(raw_weight)
                if not (val > 0):
                    raise ValueError("Waga musi być większa od zera.")
            except Exception:
                messagebox.showerror("Błędna waga", "Wpisz dodatnią wagę w kg.", parent=win)
                return

            chosen = dvar.get().strip() or "DO USTALENIA"
            allowed = ("A", "B", "C", "30x10x5") if is_mini else ("A", "B", "C")
            if is_inpost and chosen not in allowed:
                messagebox.showerror("Nieprawidłowy gabaryt", "Dla InPost można wybrać wyłącznie A, B lub C.", parent=win)
                return

            save_button.configure(state="disabled", text="Zapisywanie…")
            win.update_idletasks()
            try:
                g["weight"] = val
                g["dimension"] = chosen
                g["manual_weight"] = True
                g["learned"] = True
                g["estimated_dimension"] = False
                g["estimated_weight"] = False
                g["unknown"] = False
                g["review_required"] = False
                g["review_level"] = "normal"
                g["review_reason"] = ""
                weight_changed = abs(float(g.get("weight") or 0) - original_weight) > 0.0005
                dimension_changed = str(g.get("dimension") or "") != original_dimension
                # Only an actual operator edit becomes learned knowledge.
                # Saving an unchanged automatic suggestion must never turn it
                # into a permanent manual rule.
                if dimension_changed:
                    remember_decision(g, oid)
                if weight_changed or dimension_changed:
                    save_manual_order_rule(g, save_weight=weight_changed, save_dimension=dimension_changed)
                if completed_record_id:
                    entry = self.completed_orders[completed_record_id]
                    entry["order"] = g
                    entry["state"] = "success"
                    entry["message"] = "Waga i gabaryt ręcznie zweryfikowane i zapamiętane w Bazie wiedzy."
                    c = db()
                    c.execute("UPDATE order_processing SET state='success', message=?, snapshot_json=?, updated_at=CURRENT_TIMESTAMP WHERE record_id=?",
                              (entry["message"], json.dumps(g, ensure_ascii=False), completed_record_id))
                    c.commit(); c.close()
                self.refresh()
            except Exception as exc:
                save_button.configure(state="normal", text="✓  Zapisz zmiany")
                messagebox.showerror(
                    "Nie udało się zapisać zmian",
                    "PackPilot nie zapisał zmian w bazie danych. Zamówienie pozostaje otwarte.\n\n"
                    f"Szczegóły: {exc}", parent=win)
                return

            win.grab_release()
            win.destroy()
            self.root.after(150, lambda: messagebox.showinfo(
                "Zapisano zmiany",
                f"Zamówienie {oid} zostało zaktualizowane.\n\n"
                "Waga i gabaryt zostały zapisane, a tabela zamówień odświeżona.",
                parent=self.root))

        footer = ctk.CTkFrame(root, fg_color="transparent")
        footer.pack(fill="x", side="bottom", pady=(4, 0))
        save_button = ctk.CTkButton(footer, text="✓  Zapisz zmiany", command=save, height=46, width=190,
                      corner_radius=11, fg_color=C["purple"], hover_color=C["purple_hover"],
                      font=ctk.CTkFont(family=font_family, size=13, weight="bold"))
        save_button.pack(side="right", padx=(8, 0))
        ctk.CTkButton(footer, text="Anuluj", command=win.destroy, height=46, width=110,
                      corner_radius=11, fg_color=C["panel3"], hover_color=C["border"],
                      text_color=C["text"], font=ctk.CTkFont(family=font_family, size=12)).pack(side="right")

    def show_items(self):
        oid=self.selected_id()
        if not oid: messagebox.showinfo("Wybierz zamówienie","Zaznacz zamówienie."); return
        g=self.orders[oid]
        win=tk.Toplevel(self.root); win.title("Produkty w zamówieniu "+oid); win.geometry("900x430")
        cols=("name","sku","qty","unit","length","width","height","line","source")
        tree=ttk.Treeview(win,columns=cols,show="headings",height=11)
        for c,l,w in [("name","Produkt",260),("sku","SKU",120),("qty","Ilość",55),("unit","Waga kg",75),("length","Dł. cm",65),("width","Szer. cm",65),("height","Wys. cm",65),("line","Waga pozycji",90),("source","Źródło",120)]:
            tree.heading(c,text=l); tree.column(c,width=w)
        tree.pack(fill="both",expand=True,padx=10,pady=10)
        for i,it in enumerate(g["items"]):
            tree.insert("","end",iid=str(i),values=(it["name"],it["sku"],it["qty"],"" if it["unit"] is None else it["unit"],it.get("length") or "",it.get("width") or "",it.get("height") or "","" if it["unit"] is None else round(it["unit"]*it["qty"],3),it["source"]))
        def edit_item():
            sel=tree.selection()
            if not sel:return
            it=g["items"][int(sel[0])]
            dlg=tk.Toplevel(win); dlg.title("Popraw produkt"); dlg.geometry("420x230")
            ttk.Label(dlg,text=it["name"],wraplength=380).pack(padx=12,pady=12)
            q=tk.StringVar(value=str(it["qty"])); u=tk.StringVar(value="" if it["unit"] is None else str(it["unit"]))
            lv=tk.StringVar(value="" if it.get("length") is None else str(it["length"]))
            wv=tk.StringVar(value="" if it.get("width") is None else str(it["width"]))
            hv=tk.StringVar(value="" if it.get("height") is None else str(it["height"]))
            for label,var in [("Ilość:",q),("Waga jednej sztuki (kg):",u),("Długość (cm):",lv),("Szerokość (cm):",wv),("Wysokość (cm):",hv)]:
                ttk.Label(dlg,text=label).pack(); ttk.Entry(dlg,textvariable=var).pack()
            def save_item():
                try:
                    qty=float(q.get().replace(",", ".")); unit=float(u.get().replace(",", "."))
                    length=float(lv.get().replace(",", ".")); width=float(wv.get().replace(",", ".")); height=float(hv.get().replace(",", "."))
                    if min(qty,unit,length,width,height)<=0: raise ValueError()
                except: messagebox.showerror("Błędne dane","Podaj dodatnie wartości ilości, wagi i trzech wymiarów."); return
                it["qty"]=qty; it["unit"]=unit; it["length"]=length; it["width"]=width; it["height"]=height; it["source"]="ręcznie poprawiono wagę i wymiary"
                c=db()
                existing=c.execute("SELECT rowid FROM products WHERE product_key=? LIMIT 1",(it["key"],)).fetchone()
                if not existing and it.get("ean"):
                    existing=c.execute("SELECT rowid FROM products WHERE ean=? AND ean<>'' LIMIT 1",(it["ean"],)).fetchone()
                if not existing and it.get("name"):
                    existing=c.execute("SELECT rowid FROM products WHERE lower(trim(name))=lower(trim(?)) LIMIT 1",(it["name"],)).fetchone()
                if existing:
                    c.execute("""UPDATE products SET sku=COALESCE(NULLIF(TRIM(?),''),sku),
                        ean=COALESCE(NULLIF(? ,''),ean),name=?,unit_weight=?,length_cm=?,width_cm=?,height_cm=?,
                        weight_manual=1,dimensions_manual=1,updated_at=CURRENT_TIMESTAMP WHERE rowid=?""",
                        (it["sku"],it["ean"],it["name"],unit,length,width,height,existing[0]))
                else:
                    c.execute("INSERT INTO products(product_key,sku,ean,name,unit_weight,length_cm,width_cm,height_cm,weight_manual,dimensions_manual) VALUES(?,NULLIF(TRIM(?),''),?,?,?,?,?,?,1,1)",
                        (it["key"],it["sku"],it["ean"],it["name"],unit,length,width,height))
                c.commit(); c.close()
                self.recalc(g); dlg.destroy(); win.destroy(); self.refresh(); self.show_items()
            ttk.Button(dlg,text="Zapisz wagę i wymiary produktu",command=save_item).pack(pady=12)
        ttk.Button(win,text="Edytuj zaznaczoną pozycję",command=edit_item).pack(pady=(0,12))

    def prepare_existing_chrome(self):
        """Restart Chrome with CDP using a copy of the user's existing profile."""
        if sys.platform not in ("win32", "darwin", "linux"):
            messagebox.showerror("Chrome", "Ta platforma nie jest obsługiwana.")
            return False

        answer = messagebox.askyesno(
            "Przygotować Chrome?",
            "Aby PackPilot mógł uzupełniać wagę i gabaryt, Chrome musi zostać uruchomiony "
            "z lokalnym portem sterowania. Program skopiuje profil Chrome do folderu "
            "ApiloAutomat (oryginalny profil pozostanie nietknięty), a następnie uruchomi "
            "Chrome z kopią profilu. Zalogowanie do Apilo może zostać zachowane.\n\n"
            "Zapisz wcześniej pracę w otwartych kartach. Czy kontynuować?"
        )
        if not answer:
            return False

        source = chrome_profile_paths()
        target = APP_DIR / "ChromeProfilSterowany"
        chrome = next((x for x in chrome_executable_candidates() if x.exists()), None)
        if not chrome or not source.exists():
            messagebox.showerror(
                "Nie znaleziono Chrome",
                "Nie udało się znaleźć Google Chrome lub jego profilu użytkownika. "
                "Zainstaluj Chrome i uruchom go przynajmniej raz."
            )
            return False

        try:
            self.status.set("Zamykanie Chrome i przygotowanie kopii profilu...")
            self.root.update_idletasks()
            if sys.platform == "darwin":
                subprocess.run(
                    ["osascript", "-e", 'tell application "Google Chrome" to quit'],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15
                )
            elif os.name == "nt":
                subprocess.run(
                    ["taskkill", "/IM", "chrome.exe", "/F"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                )
            else:
                subprocess.run(
                    ["pkill", "-x", "chrome"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                )
            time.sleep(2)

            if not target.exists():
                self.status.set("Kopiowanie profilu Chrome — może potrwać kilka minut...")
                self.root.update_idletasks()
                ignore = shutil.ignore_patterns(
                    "Cache", "Code Cache", "GPUCache", "ShaderCache",
                    "GrShaderCache", "Crashpad", "BrowserMetrics",
                    "SingletonLock", "SingletonCookie", "SingletonSocket",
                    "*.tmp", "*.log"
                )
                shutil.copytree(source, target, ignore=ignore)

            subprocess.Popen([
                str(chrome), "--remote-debugging-port=9222",
                f"--user-data-dir={target}", "--profile-directory=Default",
                "--no-first-run", "--new-window",
                "https://marex.apilo.com/warehouse/shipment"
            ])
            self.status.set("Uruchomiono Chrome z kopią profilu. Otwórz Apilo i kliknij „Generuj”.")
            messagebox.showinfo(
                "Chrome uruchomiony",
                "Chrome został uruchomiony z kopią dotychczasowego profilu.\n"
                "Sprawdź, czy Apilo jest zalogowane. Jeśli poprosi o logowanie, zaloguj się "
                "w tym oknie. Następnie kliknij „Generuj”.\n\n"
                "PackPilot nie tworzy etykiet ani nie nadaje przesyłek."
            )
            return True
        except Exception as e:
            messagebox.showerror("Nie udało się przygotować Chrome", str(e))
            return False

    def show_generation_progress(self, count):
        """Show progress inside the main PackPilot window, never as a floating dialog."""
        self.progress_started_at=time.time()
        self.progress_count=int(count)
        self.progress_message.set(f"Trwa uzupełnianie danych w Apilo — przygotowano {count} zamówień…")
        self.progress_time.set("Czas: 00:00")
        self.progress_panel.pack(fill="x",pady=(0,10),before=self.table_panel)
        self.progress_bar.start(12)
        self.update_generation_progress()

    def update_generation_progress(self):
        if self.progress_started_at is None:
            return
        elapsed=max(0,int(time.time()-self.progress_started_at))
        mins,secs=divmod(elapsed,60)
        self.progress_time.set(f"Czas: {mins:02d}:{secs:02d}")
        self.progress_after_id=self.root.after(500,self.update_generation_progress)

    def finish_generation_progress(self, message):
        if self.progress_started_at is None:
            return
        if self.progress_after_id:
            try: self.root.after_cancel(self.progress_after_id)
            except Exception: pass
            self.progress_after_id=None
        self.progress_bar.stop()
        self.progress_message.set(message)
        self.progress_time.set("Zakończono")
        self.root.after(2500,self.close_generation_progress)

    def close_generation_progress(self):
        if self.progress_after_id:
            try: self.root.after_cancel(self.progress_after_id)
            except Exception: pass
            self.progress_after_id=None
        self.progress_started_at=None
        try:
            self.progress_bar.stop()
            self.progress_panel.pack_forget()
        except Exception:
            pass

    def fill_apilo(self):
        if not self.orders:
            messagebox.showinfo("Brak zamówień", "Najpierw wczytaj plik z zamówieniami.")
            return
        if not self.bridge_server:
            messagebox.showerror("Brak połączenia", "Nie działa lokalny most do rozszerzenia Chrome. Zamknij inne kopie programu i uruchom ponownie.")
            return
        payload = []
        for oid in self.visible_order_ids():
            order = self.orders[oid]
            # Uncertain estimates are still sent to Apilo with both fields filled.
            # Only structurally empty/invalid values are blocked; they are repaired
            # with the universal B fallback before this point.
            if not order.get("weight") or order.get("weight") <= 0 or not order.get("dimension"):
                order["weight"] = 0.1
                order["estimated_weight"] = True
                order["review_level"] = "critical"
                order["review_reason"] = "Brak wiarygodnej wagi — wpisano 0,1 kg jako wartość zastępczą."
            if order.get("dimension") in ("DO USTALENIA", ""):
                order["dimension"] = "B" if "inpost" in str(order.get("delivery", "")).lower() else "30x20x15"
                order["estimated_dimension"] = True
                order["review_level"] = "critical"
                order["review_reason"] = "Brak rozpoznanego gabarytu — wpisano domyślny B."
            carrier_name = str(order.get("delivery", "") or "")
            payload_weight = float(order["weight"])
            # Final limits at the Apilo fill stage must match the calculation stage:
            # Mini Przesyłka Pocztex 0.5 kg, Kurier Pocztex 20 kg,
            # all other courier services (including One Allegro Kurier) 10 kg.
            delivery_norm = unicodedata.normalize("NFKD", carrier_name.lower().replace("ł", "l"))
            delivery_norm = "".join(ch for ch in delivery_norm if not unicodedata.combining(ch))
            if is_allegro_mini_przesylka(carrier_name):
                payload_limit = 0.5
            elif "pocztex" in delivery_norm and "kurier" in delivery_norm:
                payload_limit = 20.0
            else:
                payload_limit = 10.0
            payload_weight = min(payload_weight, payload_limit)
            if is_allegro_mini_przesylka(carrier_name):
                order["dimension"] = "30x20x2"
            payload.append({
                "id": oid,
                "weight": round(payload_weight, 3),
                "dimension": order.get("dimension", "B"),
                "carrier": carrier_name
            })
            self.inflight_signatures[oid]=order_signature(order)
        if not payload:
            messagebox.showwarning("Brak danych", "Nie ma zamówień z wyliczoną wagą do uzupełnienia.")
            return
        # Clear stale commands and queue exactly one fill request.
        while True:
            try: BRIDGE_QUEUE.get_nowait()
            except queue.Empty: break
        self.show_generation_progress(len(payload))
        BRIDGE_QUEUE.put({"action":"fill_orders","orders":payload})
        self.status.set("PackPilot rozpoczął uzupełnianie danych w Apilo.")
        frame_note = "Nie otrzymano jeszcze sygnału z rozszerzenia Chrome."
        if self.last_frame_status:
            st = self.last_frame_status.get("status", {})
            frame_note = (
                "Ostatni sygnał rozszerzenia: formularz " +
                ("WYKRYTY" if st.get("hasForm") else "NIEWYKRYTY") +
                ", liczba pól wagi: " + str(st.get("fieldCount", 0)) +
                ", ramka: " + ("główna" if st.get("isTop") else "podrzędna") + "."
            )
        # No blocking popup: progress and browser guidance stay in the status bar.
        self.status.set("Wysłano dane do Apilo. " + frame_note + " Program nie nadaje przesyłek ani nie tworzy etykiet.")

    def show_frame_status(self, payload):
        status = payload.get("status", {})
        if status.get("bridgeOffline"):
            self.status.set("Rozszerzenie działa, ale nie może połączyć się z lokalnym programem.")
        elif status.get("pollError"):
            self.status.set("Błąd komunikacji rozszerzenia: " + str(status.get("pollError"))[:120])
        elif status.get("hasForm"):
            self.status.set("Chrome widzi formularz Apilo: wykryto " + str(status.get("fieldCount", 0)) + " pól wagi. Można użyć „Generuj”.")
        else:
            self.status.set("Rozszerzenie zgłasza ramkę Chrome, ale nie widzi pól formularza. Otwórz „Wyślij przesyłki”.")

    def bridge_result(self, result):
        filled = result.get("filled", 0)
        missing = result.get("missing", [])
        failed = result.get("failed", [])
        completed = set(str(x) for x in result.get("completed", []))
        failed_ids = set(str(x) for x in result.get("failed_ids", []))
        missing_ids = set(str(x) for x in result.get("missing_ids", []))
        for item in list(failed):
            match=re.match(r"^([^: (]+)", str(item))
            if match: failed_ids.add(match.group(1))
        for item in list(missing):
            match=re.match(r"^([^: (]+)", str(item))
            if match: missing_ids.add(match.group(1))
        # Orders absent from the currently open Apilo tab are not errors:
        # leave them on the main list, without red status or archival.
        # Only genuine write/verification failures are marked red.
        # A mixed/ambiguous result must never archive an order as successful.
        completed.difference_update(failed_ids)
        moved=0
        for oid in completed:
            if oid not in self.orders: continue
            order=self.orders[oid]
            review_required = bool(order.get("estimated_dimension") and not order.get("learned"))
            critical_review = order.get("review_level") == "critical" or bool(order.get("estimated_weight"))
            order["review_required"] = review_required or critical_review
            if critical_review:
                detail="Waga i gabaryt wpisane do Apilo jako propozycja zastępcza; wymagają pilnego sprawdzenia."
                processing_state="success_review_critical"
            elif review_required:
                detail="Dane uzupełnione w Apilo; gabaryt jest szacunkiem i wymaga sprawdzenia."
                processing_state="success_review"
            else:
                detail="Dane przesyłki wpisane i zweryfikowane w formularzu Apilo."
                processing_state="success"
            record_id=save_order_processing(oid,order,processing_state,detail)
            self.completed_orders[record_id]={"id":oid,"order":order,"message":detail,"state":processing_state,"updated_at":time.strftime("%Y-%m-%d %H:%M:%S")}
            self.orders.pop(oid,None)
            self.order_fill_status.pop(oid,None)
            self.order_errors.pop(oid,None)
            self.inflight_signatures.pop(oid,None)
            self.checked_orders.discard(oid)
            moved+=1
        for oid in missing_ids:
            self.inflight_signatures.pop(oid, None)
        for oid in failed_ids:
            if oid not in self.orders: continue
            order=self.orders[oid]
            reason=next((str(x) for x in list(failed)+list(missing) if str(x).startswith(oid)), "Nie udało się potwierdzić poprawnego uzupełnienia.")
            save_order_processing(oid,order,"error",reason)
            self.order_fill_status[oid]="error"
            self.order_errors[oid]=reason
            self.inflight_signatures.pop(oid,None)
        self.refresh()
        if failed or missing:
            self.finish_generation_progress(f"Zakończono: {moved} wykonanych, {len(failed)} błędów")
        else:
            self.finish_generation_progress(f"Gotowe! Uzupełniono {moved} zamówień")
        msg = f"Poprawnie uzupełniono: {moved}. Błędy: {len(failed)}. Pominięto (nie ma na aktualnej liście Apilo): {len(missing)}."
        self.status.set(msg)
        details=[]
        if missing: details.append("Pominięto zamówienia nieobecne na aktualnej liście Apilo: "+", ".join(missing[:15]))
        if failed: details.append("Problemy: "+"; ".join(failed[:15]))
        # Results are reflected directly in the order list and the status bar.
        # Successfully written orders are moved to "Wykonane" without a modal.
        if failed or missing:
            self.status.set(msg + " Szczegóły błędów są widoczne w statusie zamówień.")
        else:
            self.status.set(msg + " Zamówienia przeniesiono do zakładki Wykonane.")

    def find_apilo(self):
        """Find the Apilo tab through Chrome DevTools on macOS/Linux, or windows on Windows."""
        if sys.platform in ("darwin", "linux"):
            try:
                with urllib.request.urlopen("http://127.0.0.1:9222/json", timeout=2) as response:
                    tabs = json.loads(response.read().decode("utf-8"))
                matches = [
                    tab for tab in tabs
                    if tab.get("type") == "page"
                    and "apilo" in (tab.get("url", "") + " " + tab.get("title", "")).lower()
                ]
                if matches:
                    self.chrome_match = matches[0]
                    self.status.set("Znaleziono kartę Apilo w Chrome: " + self.chrome_match.get("title", "Apilo"))
                    messagebox.showinfo("Znaleziono Apilo", "Znaleziono kartę Apilo w Chrome. Możesz ją aktywować.")
                else:
                    self.chrome_match = None
                    messagebox.showwarning(
                        "Nie znaleziono karty Apilo",
                        "Chrome działa z portem sterowania, ale nie znaleziono karty Apilo. "
                        "Otwórz Apilo w przygotowanym oknie Chrome i spróbuj ponownie."
                    )
            except Exception:
                self.chrome_match = None
                messagebox.showwarning(
                    "Chrome nie jest przygotowany",
                    "Nie można połączyć się z Chrome przez port 9222. "
                    "Najpierw wybierz przygotowanie Chrome w PackPilot."
                )
            return

        try:
            import pygetwindow as gw
            wins = gw.getAllWindows()
            chrome = [w for w in wins if w.title and "chrome" in w.title.lower()]
            matches = [w for w in chrome if "apilo" in w.title.lower()]
            if matches:
                self.chrome_match = matches[0]
                self.status.set("Znaleziono okno Apilo w Chrome: " + self.chrome_match.title)
                messagebox.showinfo("Znaleziono Apilo", "Znaleziono okno Chrome z Apilo. Możesz kliknąć „Aktywuj znalezione okno”.")
            elif chrome:
                titles = "\n".join(w.title for w in chrome[:8])
                self.chrome_match = None
                messagebox.showwarning("Nie znaleziono karty Apilo", "Znaleziono Chrome, ale tytuł żadnego okna nie zawiera 'Apilo'. Otwórz Apilo w Chrome i spróbuj ponownie.\n\nOkna Chrome:\n" + titles)
            else:
                messagebox.showwarning("Brak Chrome", "Nie znaleziono otwartego okna Google Chrome.")
        except Exception as e:
            messagebox.showerror("Błąd wykrywania", str(e))

    def focus_apilo(self):
        if not self.chrome_match:
            messagebox.showinfo("Najpierw wyszukaj", "Najpierw kliknij „Szukaj okna Apilo w Chrome”.")
            return
        try:
            if sys.platform == "darwin":
                target_url = self.chrome_match.get("url", "")
                # Activate Chrome and select the already-open Apilo tab by URL.
                script = 'tell application "Google Chrome" to activate'
                subprocess.run(["osascript", "-e", script], check=False,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if target_url:
                    safe_url = target_url.replace("\\\\", "\\\\\\\\").replace('"', '\\\\"')
                    script = (
                        'tell application "Google Chrome" to repeat with w in windows\n'
                        'repeat with t in tabs of w\n'
                        f'if URL of t is "{safe_url}" then set active tab index of w to (index of t)\n'
                        'end repeat\nend repeat'
                    )
                    subprocess.run(["osascript", "-e", script], check=False,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.status.set("Aktywowano kartę Apilo w Chrome.")
            elif sys.platform == "linux":
                subprocess.run(["wmctrl", "-a", "Google Chrome"], check=False)
                self.status.set("Przełączono na Google Chrome.")
            else:
                self.chrome_match.restore()
                self.chrome_match.activate()
                self.status.set("Aktywowano okno: " + self.chrome_match.title)
        except Exception as e:
            messagebox.showerror("Nie udało się aktywować okna", str(e))

    def export(self):
        if not self.orders: messagebox.showinfo("Brak danych","Najpierw wczytaj zamówienia."); return
        p=filedialog.asksaveasfilename(defaultextension=".csv",initialfile="apilo_wagi_gabaryty.csv",filetypes=[("CSV","*.csv")])
        if not p:return
        with open(p,"w",newline="",encoding="utf-8-sig") as f:
            w=csv.writer(f,delimiter=";")
            w.writerow(["Nr zamówienia","Dostawa","Łączna waga kg","Gabaryt","Status uczenia"])
            for oid,g in self.orders.items():
                w.writerow([oid,g["delivery"],str(round(g["weight"],3)).replace(".",","),g["dimension"],"Z HISTORII" if g.get("learned") else ("BRAK WAGI" if g["unknown"] else "DO WERYFIKACJI")])
        messagebox.showinfo("Eksport","Zapisano podsumowanie.")

if __name__=="__main__":
    root=tb.Window(themename="darkly"); App(root); root.mainloop()
