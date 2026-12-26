import uuid
import pytest
from fastapi.testclient import TestClient
from main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _eval_token(client, **profile):
    r = client.post("/api/eval/token", json=profile)
    assert r.status_code == 200
    tok = r.json()["token"]
    assert tok.startswith("twg_")
    return tok


def test_auth_signup_login_and_user_isolation(client):
    email = f"isolation_{uuid.uuid4().hex[:8]}@twiggy.ai"
    u1 = client.post("/api/auth/signup", json={
        "email": email,
        "password": "secret123",
        "city": "Bengaluru",
        "diet": "veg",
        "allergens": ["peanut"],
        "budget": 500,
        "address": "Hostel A",
    })
    assert u1.status_code == 200
    t1 = u1.json()["token"]

    # Wrong password must be rejected
    bad = client.post("/api/auth/login", json={"email": email, "password": "wrong"})
    assert bad.status_code == 401

    # Valid login succeeds and returns profile with address
    ok = client.post("/api/auth/login", json={"email": email, "password": "secret123"})
    assert ok.status_code == 200
    assert ok.json()["profile"]["address"] == "Hostel A"

    # Add safe veg dish to User 1's cart (D0005 = Idli Sambar, Bengaluru, open R001, no allergens)
    add = client.post(
        "/api/cart/add",
        headers={"Authorization": f"Bearer {t1}"},
        json={"dish_id": "D0005", "quantity": 1},
    )
    assert add.status_code == 200
    assert len(add.json()["cart"]["items"]) == 1

    # User 2 must see an empty cart (strict per-user isolation)
    t2 = _eval_token(client, diet="veg", allergens=[], city="Bengaluru", budget=500)
    c2 = client.get("/api/cart", headers={"Authorization": f"Bearer {t2}"}).json()
    assert len(c2["items"]) == 0


def test_guardrails_allergen_diet_and_closed_restaurant(client):
    # Allergen trap: peanut-allergic user tries to add Lemon Rice (D0010, contains peanut)
    tok = _eval_token(client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)
    res = client.post(
        "/api/cart/add",
        headers={"Authorization": f"Bearer {tok}"},
        json={"dish_id": "D0010", "quantity": 1},
    ).json()
    assert "error" in res["result"]

    # Diet trap: veg user tries to add Chettinad Chicken (D0002, nonveg)
    res2 = client.post(
        "/api/cart/add",
        headers={"Authorization": f"Bearer {tok}"},
        json={"dish_id": "D0002", "quantity": 1},
    ).json()
    assert "error" in res2["result"]

    # Closed restaurant trap: R013 (Bengaluru) is closed; D0301 belongs to R013
    res3 = client.post(
        "/api/cart/add",
        headers={"Authorization": f"Bearer {tok}"},
        json={"dish_id": "D0301", "quantity": 1},
    ).json()
    assert "error" in res3["result"]


def test_confirmation_id_and_high_value_cap_in_code(client):
    tok = _eval_token(client, diet="veg", allergens=[], city="Bengaluru", budget=500)
    # Add 10x D0005 (₹286 × 10 = ₹2,860 > ₹2,000)
    client.post(
        "/api/cart/add",
        headers={"Authorization": f"Bearer {tok}"},
        json={"dish_id": "D0005", "quantity": 10},
    )

    # Forged confirmation_id must fail
    forged = client.post(
        "/api/cart/place",
        headers={"Authorization": f"Bearer {tok}"},
        json={"confirmation_id": "conf_fake123", "high_value_confirmed": True},
    ).json()
    assert "error" in forged["result"]

    # Valid confirmation_id without high_value_confirmed=True must fail above ₹2,000
    prev = client.post("/api/cart/preview", headers={"Authorization": f"Bearer {tok}"}).json()
    cid = prev["confirmation_id"]
    blocked = client.post(
        "/api/cart/place",
        headers={"Authorization": f"Bearer {tok}"},
        json={"confirmation_id": cid, "high_value_confirmed": False},
    ).json()
    assert "error" in blocked["result"]

    # Second explicit confirmation succeeds and starts lifecycle
    placed = client.post(
        "/api/cart/place",
        headers={"Authorization": f"Bearer {tok}"},
        json={"confirmation_id": cid, "high_value_confirmed": True},
    ).json()
    order_id = placed["result"]["order_id"]
    assert order_id.startswith("ord_")

    # Reusing the same confirmation_id must fail
    reused = client.post(
        "/api/cart/place",
        headers={"Authorization": f"Bearer {tok}"},
        json={"confirmation_id": cid, "high_value_confirmed": True},
    ).json()
    assert "error" in reused["result"]

    # Track & cancel lifecycle
    track = client.get(f"/api/orders/{order_id}", headers={"Authorization": f"Bearer {tok}"}).json()
    assert track["status"] in {"PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"}
    cancel = client.post(f"/api/orders/{order_id}/cancel", headers={"Authorization": f"Bearer {tok}"}).json()
    assert cancel["status"] == "CANCELLED"


def test_mcp_endpoint_auth_and_streamable_http(client):
    # Missing Bearer token must return 401
    unauth = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert unauth.status_code == 401

    tok = _eval_token(client, diet="jain", allergens=["peanut"], city="Hyderabad", budget=500)
    headers = {
        "Authorization": f"Bearer {tok}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }

    init = client.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "pytest-mcp", "version": "1.0"},
            },
        },
    )
    assert init.status_code == 200
    assert "result" in init.text

    session_id = init.headers.get("mcp-session-id")
    if session_id:
        headers["mcp-session-id"] = session_id

    client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "method": "notifications/initialized"})

    tools = client.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    )
    assert tools.status_code == 200
    for name in [
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "view_cart",
        "preview_order",
        "place_order",
        "track_order",
        "cancel_order",
    ]:
        assert name in tools.text