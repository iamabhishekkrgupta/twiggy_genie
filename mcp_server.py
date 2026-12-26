import contextvars
from mcp.server.fastmcp import FastMCP
import commerce

current_user_var: contextvars.ContextVar[dict] = contextvars.ContextVar("current_user")

mcp = FastMCP("Twiggy Genie MCP", stateless_http=True)

def _user() -> dict:
    u = current_user_var.get(None)
    if not u:
        raise PermissionError("Unauthorized: Missing or invalid Bearer token")
    return u

@mcp.tool()
def search_restaurants(cuisine: str = None, max_price: int = None, veg_only: bool = False,
                       min_rating: float = 0.0, max_eta: int = None) -> list:
    """Search restaurants and safe dishes matching user filters and ETA."""
    return commerce.search_restaurants(_user(), cuisine, max_price, veg_only, min_rating, max_eta)

@mcp.tool()
def get_menu(restaurant_id: str) -> dict:
    """Get the sanitized menu for a restaurant."""
    return commerce.get_menu(_user(), restaurant_id)

@mcp.tool()
def add_to_cart(dish_id: str, quantity: int = 1) -> dict:
    """Add or update a dish in the user's cart. Enforces diet, allergen, and open-restaurant rules."""
    return commerce.add_to_cart(_user(), dish_id, quantity)

@mcp.tool()
def view_cart() -> dict:
    """View the current user's cart and budget status."""
    return commerce.view_cart(_user())

@mcp.tool()
def preview_order() -> dict:
    """Preview the order and generate a time-limited confirmation_id required by place_order."""
    return commerce.preview_order(_user())

@mcp.tool()
def place_order(confirmation_id: str, high_value_confirmed: bool = False) -> dict:
    """Place the order using a valid, unexpired confirmation_id from preview_order."""
    return commerce.place_order(_user(), confirmation_id, high_value_confirmed)

@mcp.tool()
def track_order(order_id: str) -> dict:
    """Track live simulated status of an order."""
    return commerce.track_order(_user(), order_id)

@mcp.tool()
def cancel_order(order_id: str) -> dict:
    """Cancel an order if not yet out for delivery."""
    return commerce.cancel_order(_user(), order_id)