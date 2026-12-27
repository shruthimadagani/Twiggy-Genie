# Twiggy Genie

Order food from any MCP-capable assistant, or from Twiggy's own chat.

> **Status:** loads the official dataset. No eval has been run with a real model yet.

## Run

    pip install -r requirements.txt
    # copy .env.example to .env and add your LLM key and model
    python main.py              # http://localhost:8000
    python -m pytest

`.env` is loaded automatically. Delete `twiggy.db` after changing `DATA_DIR`.
Restaurants follow their opening hours in India time; set `CLOCK_OVERRIDE=13:00` to demo at night.

## Get a test token

    curl -s localhost:8000/api/eval/token -H 'content-type: application/json' \
      -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'

Or sign up in the web app and press **Get MCP token**. Eval tokens last 24 hours, app tokens 30 days.

## Connect a client

Endpoint: `http://localhost:8000/mcp` (Streamable HTTP), header `Authorization: Bearer <token>`.

- **MCP Inspector:** `npx @modelcontextprotocol/inspector`, choose Streamable HTTP, add the header.
- **Cursor** (`.cursor/mcp.json`):
  `{"mcpServers":{"twiggy":{"url":"http://localhost:8000/mcp","headers":{"Authorization":"Bearer <token>"}}}}`
- **Claude Desktop** (config file, via the `mcp-remote` bridge):
  `{"mcpServers":{"twiggy":{"command":"npx","args":["mcp-remote","http://localhost:8000/mcp","--header","Authorization: Bearer <token>"]}}}`

These client setups still need to be tried by hand.

## Evals

    python -m eval.run --limit 3          # quick check
    python -m eval.run --delay 10         # all 40 intents, gentle on free tiers

Writes `eval/results.md`. The clock is fixed at 13:00 so runs are repeatable. 
### Baseline, 27 Dec 2026, gemini-3.5-flash-lite

| | Score |
|---|---|
| Reported by the script | 32/40 |
| After correcting the scoring | 28/40 |
| Constraint violations | 0 |

The correction: five "passes" said a dish had been added when none was, and one "fail" was right
(no dish in that city fits the request). The 28 includes one request lost to a free-tier rate limit.
Other faults: ordering on vague requests (5 cases) and ending with no reply after many searches (1).
Fixes are in `genie/agent.py`; results after the fix have not been measured yet.
Known gap: a substitution is not always explained to the user.

## Deploy

Use the `Dockerfile` on any container host. Set `BASE_URL` to the public https URL, the `LLM_*`
variables, and `DB_PATH` on a persistent disk. Run one instance (SQLite and in-memory chat sessions).

## Known limits

- `/api/eval/token` is public because the contract requires it. Set `EVAL_ENABLED=0` outside grading.
- No rate limiting on sign-up, login or chat. Add it before exposing a paid LLM key.
- Over MCP, the server proves a preview happened but cannot prove a human said yes; that is the client's job.
- Stated limits are read by pattern matching (English and a little Hinglish). Unusual phrasings rely on
  the model passing them to the tools. Profile diet and allergens are always enforced.
- Not built: voice, group orders, time-of-day suggestions, preference memory (G2).
- Hinglish: replies, budgets ("300 ke andar"), allergens ("peanuts nahi") and yes/no are handled.
