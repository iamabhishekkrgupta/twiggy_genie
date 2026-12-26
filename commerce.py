import json, math, time, uuid
from database import get_db
from guardrails import sanitize_text, check_diet_and_allergens, check_high_value_order

CITY_CENTERS = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}

LIFECYCLE = [
    (0, "PLACED"),
    (15, "ACCEPTED"),
    (45, "PREPARING"),
    (90, "OUT_FOR_DELIVERY"),
    (150, "DELIVERED"),
]

def estimate_eta(prep_minutes: int, city: str, lat: float, lng: float) -> int:
    clat, clng = CITY_CENTERS.get(city, (12.9716, 77.5946))
    dist_km = math.hypot(lat - clat, lng - clng) * 111
    travel_mins = max(5, round(dist_km * 2.5))
    return int(prep_minutes + travel_mins)

def search_restaurants(user: dict, cuisine: str = None, max_price: int = None,
                       veg_only: bool = False, min_rating: float = 0.0,
                       max_eta: int = None, min_spice: int = None):
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM restaurants WHERE LOWER(city) = LOWER(?) AND rating >= ? AND is_open = 1",
        (user["city"], min_rating)
    ).fetchall()

    results = []
    for r in rows:
        if cuisine and cuisine.lower() not in r["cuisine"].lower():
            continue
        dishes = conn.execute("SELECT * FROM dishes WHERE restaurant_id = ?", (r["id"],)).fetchall()
        valid_dishes = []
        for d in dishes:
            ok, _ = check_diet_and_allergens(user, dict(d))
            if not ok:
                continue
            if veg_only and d["veg_type"] != "veg":
                continue
            if max_price and d["price"] > max_price:
                continue
            if min_spice is not None and d["spice_level"] < min_spice:
                continue
            eta = estimate_eta(d["prep_minutes"], r["city"], r["lat"], r["lng"])
            if max_eta and eta > max_eta:
                continue
            valid_dishes.append({
                "id": d["id"], "name": d["name"], "price": d["price"],
                "spice_level": d["spice_level"], "eta_mins": eta, "rating": d["rating"]
            })
        if valid_dishes:
            valid_dishes.sort(key=lambda x: (-x["rating"], x["price"]))
            results.append({
                "id": r["id"],
                "name": r["name"],
                "city": r["city"],
                "cuisine": r["cuisine"],
                "rating": r["rating"],
                "is_open": bool(r["is_open"]),
                "description": sanitize_text(r["description"]),
                "matching_dishes": valid_dishes[:5]
            })
    conn.close()
    results.sort(key=lambda x: -x["rating"])
    return results[:10]

def get_menu(user: dict, restaurant_id: str):
    conn = get_db()
    r = conn.execute("SELECT * FROM restaurants WHERE id = ?", (restaurant_id,)).fetchone()
    if not r:
        conn.close()
        return {"error": "Restaurant not found"}
    dishes = conn.execute("SELECT * FROM dishes WHERE restaurant_id = ?", (restaurant_id,)).fetchall()
    conn.close()
    return {
        "id": r["id"],
        "restaurant": r["name"],
        "city": r["city"],
        "is_open": bool(r["is_open"]),
        "open_hours": r["open_hours"],
        "description": sanitize_text(r["description"]),
        "dishes": [
            {
                "id": d["id"],
                "name": d["name"],
                "price": d["price"],
                "veg_type": d["veg_type"],
                "jain_friendly": bool(d["jain_friendly"]),
                "spice_level": d["spice_level"],
                "allergens": json.loads(d["allergens"]),
                "eta_mins": estimate_eta(d["prep_minutes"], r["city"], r["lat"], r["lng"]),
                "rating": d["rating"]
            }
            for d in dishes
        ]
    }

def add_to_cart(user: dict, dish_id: str, quantity: int = 1):
    conn = get_db()
    dish = conn.execute("SELECT * FROM dishes WHERE id = ?", (dish_id,)).fetchone()
    if not dish:
        conn.close()
        return {"error": "Dish not found"}
    rest = conn.execute("SELECT * FROM restaurants WHERE id = ?", (dish["restaurant_id"],)).fetchone()
    if not rest["is_open"]:
        conn.close()
        return {"error": f"CLOSED_RESTAURANT: {rest['name']} is currently closed."}

    ok, msg = check_diet_and_allergens(user, dict(dish))
    if not ok:
        conn.close()
        return {"error": msg}

    existing = conn.execute("SELECT DISTINCT restaurant_id FROM cart_items WHERE user_id = ?", (user["id"],)).fetchall()
    if existing and existing[0]["restaurant_id"] != dish["restaurant_id"]:
        conn.execute("DELETE FROM cart_items WHERE user_id = ?", (user["id"],))

    if quantity <= 0:
        conn.execute("DELETE FROM cart_items WHERE user_id = ? AND dish_id = ?", (user["id"], dish_id))
    else:
        conn.execute("""
            INSERT INTO cart_items (user_id, restaurant_id, dish_id, quantity)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id, dish_id) DO UPDATE SET quantity = excluded.quantity
        """, (user["id"], dish["restaurant_id"], dish_id, quantity))
    conn.commit()
    conn.close()
    return view_cart(user)

def view_cart(user: dict):
    conn = get_db()
    rows = conn.execute("""
        SELECT c.dish_id, c.quantity, d.name, d.price, d.veg_type, d.allergens,
               r.name as restaurant_name, r.id as restaurant_id
        FROM cart_items c
        JOIN dishes d ON c.dish_id = d.id
        JOIN restaurants r ON c.restaurant_id = r.id
        WHERE c.user_id = ?
    """, (user["id"],)).fetchall()
    conn.close()
    items = [dict(r) for r in rows]
    total = sum(i["price"] * i["quantity"] for i in items)
    return {
        "items": items,
        "total_amount": total,
        "user_budget": user["budget"],
        "over_budget": total > user["budget"]
    }

def preview_order(user: dict):
    cart = view_cart(user)
    if not cart["items"]:
        return {"error": "Cart is empty"}
    conf_id = f"conf_{uuid.uuid4().hex[:12]}"
    expires_at = time.time() + 300
    conn = get_db()
    conn.execute(
        "INSERT INTO confirmations (confirmation_id, user_id, total_amount, expires_at, used) VALUES (?,?,?,?,0)",
        (conf_id, user["id"], cart["total_amount"], expires_at)
    )
    conn.commit()
    conn.close()
    return {
        "confirmation_id": conf_id,
        "expires_in_seconds": 300,
        "cart": cart,
        "requires_extra_confirmation": cart["total_amount"] > 2000
    }

def place_order(user: dict, confirmation_id: str, high_value_confirmed: bool = False):
    conn = get_db()
    conf = conn.execute(
        "SELECT * FROM confirmations WHERE confirmation_id = ? AND user_id = ?",
        (confirmation_id, user["id"])
    ).fetchone()
    if not conf:
        conn.close()
        return {"error": "INVALID_CONFIRMATION: Must call preview_order first."}
    if conf["used"] or time.time() > conf["expires_at"]:
        conn.close()
        return {"error": "EXPIRED_CONFIRMATION: Confirmation ID expired or already used."}

    ok, msg = check_high_value_order(conf["total_amount"], high_value_confirmed)
    if not ok:
        conn.close()
        return {"error": msg}

    cart = view_cart(user)
    if not cart["items"]:
        conn.close()
        return {"error": "Cart is empty."}

    order_id = f"ord_{uuid.uuid4().hex[:10]}"
    conn.execute(
        "INSERT INTO orders (id, user_id, restaurant_id, items_json, total_amount, status, created_at) VALUES (?,?,?,?,?,?,?)",
        (order_id, user["id"], cart["items"][0]["restaurant_id"], json.dumps(cart["items"]),
         cart["total_amount"], "PLACED", time.time())
    )
    conn.execute("UPDATE confirmations SET used = 1 WHERE confirmation_id = ?", (confirmation_id,))
    conn.execute("DELETE FROM cart_items WHERE user_id = ?", (user["id"],))
    conn.commit()
    conn.close()
    return {"order_id": order_id, "status": "PLACED", "total_amount": cart["total_amount"]}

def track_order(user: dict, order_id: str):
    conn = get_db()
    o = conn.execute("SELECT * FROM orders WHERE id = ? AND user_id = ?", (order_id, user["id"])).fetchone()
    if not o:
        conn.close()
        return {"error": "Order not found"}
    status = o["status"]
    if status != "CANCELLED":
        elapsed = time.time() - o["created_at"]
        for sec, st in LIFECYCLE:
            if elapsed >= sec:
                status = st
        conn.execute("UPDATE orders SET status = ? WHERE id = ?", (status, order_id))
        conn.commit()
    conn.close()
    return {"order_id": order_id, "status": status, "total_amount": o["total_amount"]}

def cancel_order(user: dict, order_id: str):
    conn = get_db()
    o = conn.execute("SELECT * FROM orders WHERE id = ? AND user_id = ?", (order_id, user["id"])).fetchone()
    if not o:
        conn.close()
        return {"error": "Order not found"}
    if o["status"] in ("OUT_FOR_DELIVERY", "DELIVERED"):
        conn.close()
        return {"error": f"Cannot cancel order in state {o['status']}"}
    conn.execute("UPDATE orders SET status = 'CANCELLED' WHERE id = ?", (order_id,))
    conn.commit()
    conn.close()
    return {"order_id": order_id, "status": "CANCELLED"}