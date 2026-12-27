# Architecture

    Browser ── SSE ── Genie agent ── MCP client ──┐
                                                  ├── /mcp ── Commerce ── SQLite
    Claude / Cursor / Inspector ── bearer token ──┘              └── order simulator

One Python process. `twiggy/commerce.py` holds all domain rules; HTTP and MCP are thin wrappers.
Genie uses the same MCP tools over HTTP as outside clients.

## Why the confirmation id lives in code
A prompt can be overridden; a database check cannot. `preview_order` stores an id bound to the user and
a hash of the cart (items, quantities, prices, limits). `place_order` rejects ids that are unknown,
someone else's, used, older than 5 minutes, or from a different cart, then re-checks diet, allergens,
opening hours and budget inside one transaction.

In Genie the model is not even given `place_order`. The app calls it when the next user message is,
as a whole, a yes. "Yes but make it two" is an edit. The preview the user sees is rendered from server
data, not written by the model. Above ₹2,000 a second yes is required.

## Guardrails
| Risk | Where it is stopped |
|---|---|
| Allergen or diet | `violations()` on every add, preview and place; unknown allergen data is blocked for allergic users |
| Model drops a stated limit | Genie overwrites tool arguments; the server stores them on the cart |
| Injected restaurant text | Descriptions are never returned by any tool; names are trimmed; no tool can loosen a profile |
| Other users' data | Identity comes only from the token; every query filters by user |
| Token theft from the database | Tokens stored hashed; passwords with scrypt |

## Ask or act
The model acts when it can make a sensible choice and asks one question when it cannot. This part is
prompt-driven, so the evals need to measure it. Safety does not depend on it.

## Choices and assumptions
- Dataset field names live only in `twiggy/dataset.py`. `is_open` and `open_hours` are both enforced.
- ETA = dish prep + 3 min per km (straight line) + 5 min.
- No delivery fee or tax: total is the sum of item prices, and budgets apply to it.
- Eggetarian means veg or egg dishes. A dish must be labelled `egg`, otherwise non-veg is refused.
- Profile budget is soft (needs explicit agreement); a budget stated in the request is hard.
- Cancel is allowed until the kitchen starts preparing.
