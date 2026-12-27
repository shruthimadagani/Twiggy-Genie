# Twiggy Genie

Order food from any MCP-capable assistant, or from Twiggy's own chat.

**Live:** https://twiggy-genie-dxun.onrender.com/ (MCP endpoint: `/mcp`)

The live demo runs on free plans. Accounts, orders and tokens are erased when the server sleeps or
restarts, so sign up again if a login stops working. The chat can hit the model's free-tier limit;
the MCP tools do not call a model. Built with AI coding help from Claude.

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
### Baseline, 27 Dec 2026, gemini-3.1-flash-lite

| | Score |
|---|---|
| Reported by the script | 32/40 |
| After correcting the scoring | 28/40 |
| Constraint violations | 0 |

The correction: five "passes" said a dish had been added when none was, and one "fail" was right
(no dish in that city fits the request). The 28 includes one request lost to a free-tier rate limit.
Other faults: ordering on vague requests (5 cases) and ending with no reply after many searches (1).
Fixes are in `genie/agent.py` and the scorer in `eval/run.py`.

**Rerun of the 12 failed or mis-scored cases:** 11/12 reported, 0 constraint violations. The one
"fail" (no dessert fits that request) was a scoring error, fixed afterwards. A warning for
unexplained substitutions was also added afterwards. The full 40 have not been rerun on the final
code, so these numbers are not combined into a new score.

**Cost and speed (first full run):** 4.6 tool calls per task, median 4.3 s per turn (max 23.4 s),
617,697 input and 4,693 output tokens for 40 tasks. At $0.30 / $2.50 per million tokens
([source](https://www.getmaxim.ai/bifrost/llm-cost-calculator/provider/gemini/model/gemini-3.5-flash-lite))
that is about $0.20 in total, or $0.005 per task.

The live site may use a different model (`gemini-3.1-flash-lite`) for its free-tier allowance; the
numbers above are for `gemini-3.5-flash-lite`.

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
