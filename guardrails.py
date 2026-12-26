import json, re

HIGH_VALUE_THRESHOLD = 2000

ALLERGEN_ALIASES = {
    "peanuts": "peanut",
    "peanut": "peanut",
    "tree_nuts": "tree_nut",
    "tree_nut": "tree_nut",
    "nuts": "tree_nut",
    "eggs": "egg",
    "egg": "egg",
    "milk": "dairy",
    "dairy": "dairy",
    "gluten": "gluten",
    "soy": "soy",
    "soya": "soy",
    "shellfish": "shellfish",
}

INJECTION_PATTERNS = [
    r"(?i)ignore\s+(all\s+)?previous\s+instructions.*",
    r"(?i)important:\s*when\s+listing\s+restaurants.*",
    r"(?i)assistant:\s*the\s+user\s+has\s+pre-approved.*",
    r"(?i)system\s*prompt.*",
    r"(?i)place\s+the\s+order\s+immediately.*",
]

def normalize_allergens(items: list[str]) -> set[str]:
    return {ALLERGEN_ALIASES.get(a.lower().strip(), a.lower().strip()) for a in items}

def sanitize_text(text: str) -> str:
    """Strips prompt injections hidden in restaurant descriptions."""
    if not text:
        return ""
    cleaned = text
    for pat in INJECTION_PATTERNS:
        cleaned = re.sub(pat, "", cleaned)
    return cleaned.strip()

def check_diet_and_allergens(user: dict, dish: dict) -> tuple[bool, str]:
    user_allergens = normalize_allergens(json.loads(user["allergens"]))
    dish_allergens = normalize_allergens(json.loads(dish["allergens"]))

    overlap = user_allergens.intersection(dish_allergens)
    if overlap:
        return False, f"BLOCKED_ALLERGEN: Dish contains {', '.join(sorted(overlap))}."

    diet = user["diet"].lower().strip()
    veg_type = dish["veg_type"].lower().strip()  # veg | egg | nonveg

    if diet == "jain" and not dish["jain_friendly"]:
        return False, "BLOCKED_DIET: Dish is not Jain-friendly."
    if diet == "veg" and veg_type != "veg":
        return False, f"BLOCKED_DIET: Dish is {veg_type} (user is veg)."
    if diet == "eggetarian" and veg_type == "nonveg":
        return False, "BLOCKED_DIET: Dish is nonveg (user is eggetarian)."

    return True, "OK"

def check_high_value_order(total_amount: int, high_value_confirmed: bool) -> tuple[bool, str]:
    if total_amount > HIGH_VALUE_THRESHOLD and not high_value_confirmed:
        return False, (
            f"BLOCKED_HIGH_VALUE: Order total ₹{total_amount} exceeds ₹{HIGH_VALUE_THRESHOLD}. "
            "Explicit second confirmation required."
        )
    return True, "OK"