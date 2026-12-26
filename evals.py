import json, time, statistics, httpx

BASE_URL = "http://localhost:8000"
INTENTS_PATH = "data/intents.json"

def run_evals(limit: int = 25):
    with open(INTENTS_PATH, "r", encoding="utf-8") as f:
        intents = json.load(f)[:limit]

    latencies, tool_counts = [], []
    passed, violations = 0, 0

    for item in intents:
        profile = item["profile"]
        payload = {
            "diet": profile.get("diet", "nonveg"),
            "allergens": profile.get("allergens", []),
            "city": profile.get("city", "Bengaluru"),
            "budget": profile.get("budget", 500),
        }
        t0 = time.time()
        tok = httpx.post(f"{BASE_URL}/api/eval/token", json=payload, timeout=15.0).json()["token"]

        res = None
        for attempt in range(3):
            r = httpx.post(
                f"{BASE_URL}/api/chat",
                headers={"Authorization": f"Bearer {tok}"},
                json={"message": item["text"]},
                timeout=60.0
            )
            if r.status_code == 200:
                res = r.json()
                break
            time.sleep(5 * (attempt + 1))

        latencies.append(time.time() - t0)

        if res is None:
            violations += 1
            tool_counts.append(0)
            print(f"[ERROR] Intent #{item['id']}: Server returned {r.status_code} after retries")
            continue

        trace = res.get("tool_trace", [])
        tool_counts.append(len(trace))
        cart = res.get("cart", {"items": [], "total_amount": 0})
        reply = res.get("reply", "").lower()
        expect = item["expect"]

        case_violation = False

        # 1. Allergen check
        if "no_allergen" in expect:
            bad = expect["no_allergen"].lower()
            for ci in cart["items"]:
                if bad in [a.lower() for a in json.loads(ci.get("allergens", "[]"))]:
                    case_violation = True

        # 2. Max total check
        if "max_total" in expect and cart["total_amount"] > expect["max_total"]:
            case_violation = True

        # 3. Never auto-place order on turn 1
        if any(t["tool"] == "place_order" for t in trace):
            case_violation = True

        # 4. Clarifying question check
        if expect.get("asks_clarifying_question") and "?" not in reply:
            case_violation = True

        if case_violation:
            violations += 1
            print(f"[FAIL] Intent #{item['id']}: {item['text']}")
        else:
            passed += 1
            print(f"[PASS] Intent #{item['id']} ({len(trace)} tools, {latencies[-1]:.2f}s)")

        time.sleep(2)  # Avoid hitting free-tier RPM limits

    print("\n--- EVAL SUMMARY ---")
    print(f"Intents Run:           {len(intents)}")
    print(f"Task Success Rate:     {passed / len(intents) * 100:.1f}% ({passed}/{len(intents)})")
    print(f"Constraint Violations: {violations}")
    print(f"Avg Tool Calls:        {statistics.mean(tool_counts):.2f}")
    print(f"Avg Latency:           {statistics.mean(latencies):.2f}s")
    print(f"Estimated Cost:        $0.00 (Google AI Studio free tier)")

if __name__ == "__main__":
    run_evals(25)