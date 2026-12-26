import sqlite3, json, uuid, os

DB_PATH = "twiggy.db"
DATA_DIR = "data"

def get_db():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,
        email TEXT UNIQUE,
        password TEXT,
        token TEXT UNIQUE,
        address TEXT DEFAULT 'City Center',
        city TEXT DEFAULT 'Bengaluru',
        diet TEXT DEFAULT 'nonveg',
        allergens TEXT DEFAULT '[]',
        budget INTEGER DEFAULT 500
    );

    CREATE TABLE IF NOT EXISTS restaurants (
        id TEXT PRIMARY KEY,
        name TEXT,
        city TEXT,
        cuisine TEXT,
        description TEXT,
        lat REAL,
        lng REAL,
        rating REAL,
        open_hours TEXT,
        is_open INTEGER,
        price_band INTEGER
    );

    CREATE TABLE IF NOT EXISTS dishes (
        id TEXT PRIMARY KEY,
        restaurant_id TEXT,
        name TEXT,
        veg_type TEXT,           -- veg | egg | nonveg
        jain_friendly INTEGER,   -- 0 | 1
        spice_level INTEGER,     -- 0 to 5
        allergens TEXT,          -- JSON list
        price INTEGER,
        prep_minutes INTEGER,
        rating REAL
    );

    CREATE TABLE IF NOT EXISTS cart_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT,
        restaurant_id TEXT,
        dish_id TEXT,
        quantity INTEGER,
        UNIQUE(user_id, dish_id)
    );

    CREATE TABLE IF NOT EXISTS confirmations (
        confirmation_id TEXT PRIMARY KEY,
        user_id TEXT,
        total_amount INTEGER,
        expires_at REAL,
        used INTEGER DEFAULT 0
    );

    CREATE TABLE IF NOT EXISTS orders (
        id TEXT PRIMARY KEY,
        user_id TEXT,
        restaurant_id TEXT,
        items_json TEXT,
        total_amount INTEGER,
        status TEXT,
        created_at REAL
    );
    """)
    conn.commit()
    seed_from_json(conn)
    conn.close()

def seed_from_json(conn):
    if conn.execute("SELECT COUNT(*) FROM restaurants").fetchone()[0] > 0:
        return

    with open(os.path.join(DATA_DIR, "restaurants.json"), "r", encoding="utf-8") as f:
        restaurants = json.load(f)
    with open(os.path.join(DATA_DIR, "dishes.json"), "r", encoding="utf-8") as f:
        dishes = json.load(f)

    conn.executemany(
        """INSERT INTO restaurants
           (id, name, city, cuisine, description, lat, lng, rating, open_hours, is_open, price_band)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        [
            (r["id"], r["name"], r["city"], r["cuisine"], r["description"],
             r["lat"], r["lng"], r["rating"], r["open_hours"], int(r["is_open"]), r["price_band"])
            for r in restaurants
        ]
    )

    conn.executemany(
        """INSERT INTO dishes
           (id, restaurant_id, name, veg_type, jain_friendly, spice_level, allergens, price, prep_minutes, rating)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        [
            (d["id"], d["restaurant_id"], d["name"], d["veg_type"], int(d["jain_friendly"]),
             d["spice_level"], json.dumps(d["allergens"]), d["price"], d["prep_minutes"], d["rating"])
            for d in dishes
        ]
    )
    conn.commit()
    print(f"Seeded {len(restaurants)} restaurants and {len(dishes)} dishes.")

def create_user_with_token(diet="nonveg", allergens=None, city="Bengaluru", budget=500, email=None, password="pass"):
    conn = get_db()
    uid = str(uuid.uuid4())
    token = f"twg_{uuid.uuid4().hex}"
    email = email or f"eval_{uid[:8]}@twiggy.ai"
    conn.execute(
        "INSERT INTO users (id, email, password, token, city, diet, allergens, budget) VALUES (?,?,?,?,?,?,?,?)",
        (uid, email, password, token, city, diet, json.dumps(allergens or []), budget)
    )
    conn.commit()
    conn.close()
    return {"user_id": uid, "token": token}

def get_user_by_token(token: str):
    conn = get_db()
    row = conn.execute("SELECT * FROM users WHERE token = ?", (token,)).fetchone()
    conn.close()
    return dict(row) if row else None