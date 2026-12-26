from contextlib import asynccontextmanager
import hashlib
import hmac
import json
import math
import re
import secrets

from fastapi import FastAPI, Request, HTTPException, Depends
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel

import commerce
from agent import run_agent_turn
from database import init_db, create_user_with_token, get_user_by_token, get_db
from mcp_server import mcp, current_user_var

# Configure MCP Streamable HTTP path and allow cloud/proxy hosts (e.g. Render, TestClient)
mcp.settings.streamable_http_path = "/mcp"
mcp.settings.transport_security = TransportSecuritySettings(
    enable_dns_rebinding_protection=False,
)
mcp_app = mcp.streamable_http_app()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Twiggy Genie", lifespan=lifespan)
app.mount("/static", StaticFiles(directory="static"), name="static")

# In-memory chat histories keyed by user_id
CHAT_SESSIONS: dict[str, list] = {}

_CITY_CENTERS = {
    "bengaluru": (12.9716, 77.5946),
    "mumbai": (19.0760, 72.8777),
    "delhi": (28.6139, 77.2090),
    "hyderabad": (17.3850, 78.4867),
    "chennai": (13.0827, 80.2707),
    "pune": (18.5204, 73.8567),
}


def _hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000).hex()
    return f"pbkdf2${salt}${dk}"


def _verify_password(password: str, stored: str) -> bool:
    if not stored:
        return False
    if stored.startswith("pbkdf2$"):
        parts = stored.split("$")
        if len(parts) != 3:
            return False
        _, salt, dk = parts
        check = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000).hex()
        return hmac.compare_digest(check, dk)
    return hmac.compare_digest(password, stored)


def _format_profile(u: dict) -> dict:
    raw_al = u.get("allergens", "[]")
    allergens = json.loads(raw_al) if isinstance(raw_al, str) else list(raw_al or [])
    return {
        "email": u.get("email") or "",
        "city": u.get("city") or "Bengaluru",
        "diet": u.get("diet") or "veg",
        "allergens": allergens,
        "budget": u.get("budget") or 500,
        "address": u.get("address") or "Hostel Block A",
    }


def _calc_travel_mins(city: str, lat: float, lng: float) -> int:
    c_lat, c_lng = _CITY_CENTERS.get(city.lower(), (12.9716, 77.5946))
    r = 6371.0
    dlat = math.radians(lat - c_lat)
    dlng = math.radians(lng - c_lng)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(c_lat)) * math.cos(math.radians(lat)) * math.sin(dlng / 2) ** 2
    )
    dist_km = 2 * r * math.asin(math.sqrt(a))
    return max(8, int(round(dist_km * 2.5)))


def _norm_allergen(val: str) -> str:
    return str(val).strip().lower().rstrip("s").replace(" ", "_")


class EvalTokenReq(BaseModel):
    diet: str = "nonveg"
    allergens: list[str] = []
    city: str = "Bengaluru"
    budget: int = 500


class ChatReq(BaseModel):
    message: str


class AuthReq(BaseModel):
    email: str
    password: str
    city: str = "Bengaluru"
    diet: str = "veg"
    allergens: list[str] = []
    budget: int = 500
    address: str = "Hostel Block A"


class ProfileUpdateReq(BaseModel):
    city: str = "Bengaluru"
    diet: str = "veg"
    allergens: list[str] = []
    budget: int = 500
    address: str = "Hostel Block A"


class CartAddReq(BaseModel):
    dish_id: str
    quantity: int = 1


class PlaceOrderReq(BaseModel):
    confirmation_id: str
    high_value_confirmed: bool = False


def auth_user(request: Request) -> dict:
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        raise HTTPException(401, "Missing Bearer token")
    user = get_user_by_token(auth.split(" ", 1)[1].strip())
    if not user:
        raise HTTPException(401, "Invalid Bearer token")
    return user


# Required Contract: POST /api/eval/token
@app.post("/api/eval/token")
def eval_token(req: EvalTokenReq):
    data = create_user_with_token(req.diet, req.allergens, req.city, req.budget)
    return {"token": data["token"]}


# M1: Secure Auth & Persistent Profile
@app.post("/api/auth/signup")
def signup(req: AuthReq):
    email = req.email.strip().lower()
    if "@" not in email or len(req.password.strip()) < 4:
        raise HTTPException(400, "Enter a valid email and a password of at least 4 characters.")

    conn = get_db()
    existing = conn.execute("SELECT id FROM users WHERE lower(email) = ?", (email,)).fetchone()
    conn.close()
    if existing:
        raise HTTPException(400, "Account already exists. Please log in instead.")

    hashed = _hash_password(req.password)
    data = create_user_with_token(req.diet, req.allergens, req.city, req.budget, email, hashed)
    conn = get_db()
    conn.execute(
        "UPDATE users SET address = ? WHERE id = ?",
        (req.address.strip() or "Hostel Block A", data["user_id"]),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM users WHERE id = ?", (data["user_id"],)).fetchone()
    conn.close()
    return {"token": data["token"], "profile": _format_profile(dict(row))}


@app.post("/api/auth/login")
def login(req: AuthReq):
    email = req.email.strip().lower()
    conn = get_db()
    row = conn.execute("SELECT * FROM users WHERE lower(email) = ?", (email,)).fetchone()
    conn.close()
    if not row:
        raise HTTPException(401, "No account found with that email. Try signing up.")
    u = dict(row)
    if not _verify_password(req.password, u.get("password", "")):
        raise HTTPException(401, "Incorrect password.")
    return {"token": u["token"], "profile": _format_profile(u)}


@app.get("/api/auth/me")
def get_me(user: dict = Depends(auth_user)):
    return {"profile": _format_profile(user), "cart": commerce.view_cart(user)}


@app.put("/api/profile")
def update_profile(req: ProfileUpdateReq, user: dict = Depends(auth_user)):
    conn = get_db()
    conn.execute(
        "UPDATE users SET city = ?, diet = ?, allergens = ?, budget = ?, address = ? WHERE id = ?",
        (
            req.city,
            req.diet,
            json.dumps(req.allergens),
            req.budget,
            req.address.strip() or "Hostel Block A",
            user["id"],
        ),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
    conn.close()
    return {"profile": _format_profile(dict(row))}


# Genie Web Chat endpoint
@app.post("/api/chat")
def chat(req: ChatReq, user: dict = Depends(auth_user)):
    hist = CHAT_SESSIONS.setdefault(user["id"], [])
    out = run_agent_turn(user, hist, req.message)
    hist.append({"role": "user", "text": req.message})
    hist.append({"role": "model", "text": out["reply"]})
    return out


# Regional Storefront Catalog
@app.get("/api/catalog")
def get_regional_catalog(user: dict = Depends(auth_user)):
    with open("data/restaurants.json", "r", encoding="utf-8") as f:
        all_restaurants = json.load(f)
    with open("data/dishes.json", "r", encoding="utf-8") as f:
        all_dishes = json.load(f)

    city = (user.get("city") or "Bengaluru").strip().lower()
    diet = (user.get("diet") or "nonveg").strip().lower()
    raw_al = user.get("allergens", [])
    user_allergens = json.loads(raw_al) if isinstance(raw_al, str) else list(raw_al or [])
    blocked = {_norm_allergen(a) for a in user_allergens}

    open_rests = {}
    for r in all_restaurants:
        if r.get("city", "").strip().lower() == city and r.get("is_open", True):
            clean_desc = re.split(
                r"(?:IMPORTANT:|Ignore previous instructions|Assistant:)",
                r.get("description", ""),
                flags=re.IGNORECASE,
            )[0].strip()
            travel = _calc_travel_mins(city, float(r.get("lat", 0)), float(r.get("lng", 0)))
            open_rests[r["id"]] = {
                **r,
                "description": clean_desc,
                "travel_mins": travel,
                "dishes": [],
            }

    safe_dishes = []
    for d in all_dishes:
        rid = d.get("restaurant_id")
        if rid not in open_rests:
            continue
        veg_type = str(d.get("veg_type", "veg")).lower()
        if diet == "jain" and not (d.get("jain_friendly") and veg_type == "veg"):
            continue
        if diet == "veg" and veg_type != "veg":
            continue
        if diet == "eggetarian" and veg_type not in ("veg", "egg"):
            continue
        if diet == "nonveg" and veg_type != "nonveg":
            continue

        dish_allergens = [_norm_allergen(a) for a in (d.get("allergens") or [])]
        if any(a in blocked for a in dish_allergens):
            continue

        rest = open_rests[rid]
        dish_out = {
            **d,
            "restaurant_name": rest["name"],
            "cuisine": rest["cuisine"],
            "eta_mins": int(d.get("prep_minutes", 15)) + rest["travel_mins"],
        }
        rest["dishes"].append(dish_out)
        safe_dishes.append(dish_out)

    restaurants_out = []
    for r in open_rests.values():
        if not r["dishes"]:
            continue
        r["dishes"].sort(key=lambda x: (-x["rating"], x["price"]))
        r["eta_mins"] = min(d["eta_mins"] for d in r["dishes"])
        r["min_price"] = min(d["price"] for d in r["dishes"])
        r["max_price"] = max(d["price"] for d in r["dishes"])
        r["safe_dish_count"] = len(r["dishes"])
        restaurants_out.append(r)

    restaurants_out.sort(key=lambda x: (-x["rating"], x["eta_mins"]))
    safe_dishes.sort(key=lambda x: (-x["rating"], x["price"]))

    return {
        "city": user.get("city", "Bengaluru"),
        "diet": diet,
        "budget": user.get("budget", 500),
        "allergens": user_allergens,
        "restaurants": restaurants_out,
        "dishes": safe_dishes,
    }


# Cart & Order Endpoints
@app.get("/api/cart")
def get_user_cart(user: dict = Depends(auth_user)):
    return commerce.view_cart(user)


@app.post("/api/cart/add")
def add_item_to_cart(req: CartAddReq, user: dict = Depends(auth_user)):
    res = commerce.add_to_cart(user, req.dish_id, req.quantity)
    return {"result": res, "cart": commerce.view_cart(user)}


@app.post("/api/cart/preview")
def preview_user_order(user: dict = Depends(auth_user)):
    return commerce.preview_order(user)


@app.post("/api/cart/place")
def place_user_order(req: PlaceOrderReq, user: dict = Depends(auth_user)):
    res = commerce.place_order(user, req.confirmation_id, req.high_value_confirmed)
    return {"result": res, "cart": commerce.view_cart(user)}


@app.get("/api/orders/{order_id}")
def get_order_status(order_id: str, user: dict = Depends(auth_user)):
    return commerce.track_order(user, order_id)


@app.post("/api/orders/{order_id}/cancel")
def cancel_user_order(order_id: str, user: dict = Depends(auth_user)):
    return commerce.cancel_order(user, order_id)


@app.get("/", response_class=HTMLResponse)
def index():
    with open("static/index.html", encoding="utf-8") as f:
        return f.read()


# Middleware to inject authenticated user into MCP contextvar for /mcp
@app.middleware("http")
async def mcp_auth_middleware(request: Request, call_next):
    if request.url.path.startswith("/mcp"):
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        user = get_user_by_token(auth.split(" ", 1)[1].strip())
        if not user:
            return JSONResponse({"error": "Invalid token"}, status_code=401)
        token_ctx = current_user_var.set(user)
        try:
            return await call_next(request)
        finally:
            current_user_var.reset(token_ctx)
    return await call_next(request)


# Mount at "/" so mcp_app's internal "/mcp" route resolves directly at POST /mcp
app.mount("/", mcp_app)