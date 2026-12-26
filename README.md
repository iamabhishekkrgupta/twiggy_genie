# Twiggy Genie — AI Food Ordering over MCP

Submission for **India AI Open — Round 2 (AI Engineer: Build)**.

Twiggy Genie consists of three unified components:
1. **Twiggy Commerce API** — SQLite-backed catalogue seeded with 120 restaurants and 3,000 dishes across 6 Indian cities, distance-based ETA calculation, closed-restaurant enforcement, and a time-driven order lifecycle simulator.
2. **Twiggy MCP Server (`/mcp`)** — Remote Streamable HTTP MCP server with per-user Bearer token authentication exposing 8 typed tools.
3. **Genie Web App (`/`)** — Multi-turn natural-language ordering chat with visible tool-call traces and a live cart panel.

## Live Deployment
- **Web App:** `https://YOUR_RENDER_URL`
- **MCP Endpoint (Streamable HTTP):** `https://YOUR_RENDER_URL/mcp`

## Getting a Test Bearer Token
Automated tests and MCP clients can create an isolated user with a custom dietary/allergen profile via:

```bash
curl -X POST https://YOUR_RENDER_URL/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'