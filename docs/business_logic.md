# Business Logic - Phase 1 (implemented rules)

All logic is deterministic Python in `engine/`; no LLM is involved. The LLM (Phase 2+) may *ask* these services questions but never computes stock, prices or order values.
Rules marked **ASSUMPTION** or **PROVISIONAL** are not stated in the workbook or brief; they live in `config/business_rules.py` so they can be reviewed.

## 1. Retailer service (`engine/retailer_service.py`)
- Retailer IDs match **exactly** (`r002`, ` R002`, `R002 ` are unknown).
- Before identity verification the context holds only: ID, registered name, language, DNC status. Profile, distributor, preferences and purchase history are returned only for an **open call** of that retailer that has been verified.
- `verify_identity`: stated name is tokenised; honorifics (ji, sir...) and generic business words (traders, store...) are ignored; at least one distinctive word must remain and **every** one must match a word of the registered name (or a configured alias). Matching is script-aware: Devanagari and Latin are compared through a phonetic key (so मॉडर्न = Modern, गुप्ता = Gupta), with Unicode/punctuation normalisation and a one-edit tolerance on long Latin words (Modren, Kirna). Results are MATCH, PARTIAL (some words match) or MISMATCH; only MATCH verifies. A mismatch never means wrong person: see the identity retry rules in `docs/edge_cases.md` row 4. Unknown ID and wrong name give the same neutral message.
- Effective DNC = workbook `Do_Not_Call_Flag = 'Yes'` **or** a row in `dnc_registry`. The registry exists because a workbook re-import would overwrite an opt-out saved in the imported table.

## 2. Product search (`engine/product_service.py`)
- Free text is reduced to constraints (brand, category, name keyword, pack size, relative size) that are AND-ed.
- Exactly one survivor = `MATCH`; several = `AMBIGUOUS` with all candidates; none = `NO_MATCH`. The engine never picks among candidates.
- Pack sizes are normalised: `500ml`, `500 ml` -> 500 ml volume; `1 litre` -> 1000 ml; `1 kg` -> 1000 g. Volume and weight are separate families.
- Relative words (chhota/small, bada/big) keep the smallest/largest pack **per family** among the other matches, and set `requires_confirmation`.
- Aliases (ASSUMPTION, config): brands, `nariyal tel` -> Coconut oil, generic `tel`/`oil` -> Coconut oil or Edible oil, product keywords (gold, oats, deo...).

## 3. Quantity parser (`engine/quantity_parser.py`)
Returns `OK`, `NEEDS_CLARIFICATION` or `REJECTED`; `quantity` is set only for `OK`.

| Input | Result |
|---|---|
| `10`, `15`, `20`; `das`, `pandrah`, `bees` | 10, 15, 20 |
| `dozen` / `ek dozen` | 12 (dozen = 12, from the brief) |
| `dedh dozen` | 18 (1.5 x 12) |
| `dhai sau` | 250 (2.5 x 100) |
| `double of last time` / `same as last time` | 2x / 1x the last order quantity of that retailer+SKU (given or read from Purchase_History); no history -> clarification |
| box, peti, carton, case, dabba... (any number) | NEEDS_CLARIFICATION (no conversion data exists) |
| a few, thode, kuch, more, zyada, extra... | NEEDS_CLARIFICATION |
| 0 / zero | REJECTED |
| negative (`-5`, `minus 3`) | REJECTED |
| fractional (`2.5`) | REJECTED (all catalogue SKUs are whole units) |
| `10 litre` | OK (10 units) **only** for 1-litre-pack SKUs (README: 10 litres = 10 units); otherwise NEEDS_CLARIFICATION |
| `500 ml`, more than one number | NEEDS_CLARIFICATION (pack size vs count) |

`do` and `ek` are also ordinary Hindi words, so they count as numbers only before a unit/dozen/sau or when alone.

## 4. Inventory (`engine/inventory_service.py`)
- `available = Available_Stock_Units - SUM(active reservations)`, floored at 0, for one `(distributor_id, sku_id)`.
- Active reservation = `CONFIRMED`, or `HELD` and not expired. `RELEASED` and expired do not count.
- A retailer's stock is only ever looked up at the distributor mapped to them in Retailer_Master. There is no fallback to another distributor.
- `Stock_Status` labels are informational; **quantities decide**.
- Reservation runs inside a `BEGIN IMMEDIATE` transaction that re-reads availability under the write lock; all lines are reserved or none.

## 5. Recommendation (`engine/recommendation.py`)
1. DNC and unknown retailers: no recommendations.
2. A SKU is **due** when `Days_Since_Last_Order >= Purchase_Frequency_Days` (retailer level).
3. Due SKUs are ordered by overdue ratio `days / frequency` (largest first), ties by SKU ID.
4. Out-of-stock (net of reservations) SKUs are skipped, with reason.
5. `suggested_quantity = min( round(avg_monthly * freq_days / 30), round(1.2 * max(last, previous)), available )`. Rounding is half-up. A result of 0 means no recommendation (skipped as `COMPUTED_QUANTITY_ZERO`).
6. Cross-sell (at most **one** per call): the flag in `Cross_Sell_Opportunity` is looked up in `CROSS_SELL_RULES`. It is accepted only if the retailer has matching purchase history, and a target SKU is in stock and not already recommended. SKUs with own history are preferred. A target with no own history has `suggested_quantity = None` (the formula needs history; no quantity is invented).
7. Every item carries `reasoning` text and a `basis` dict with every number used.

## 6. Cart / order state (`engine/order_manager.py`)
- Cart is bound to the retailer's distributor at creation. DNC and unknown retailers cannot open a cart.
- Quantity must be a whole `int` > 0 (not bool, float or str) and >= the SKU's MOQ.
- `add_item` on an existing SKU **replaces** the quantity (latest quantity wins); `update_item` requires the SKU to be present.
- If the requested quantity exceeds available stock the cart is **left unchanged** (no silent clipping) and a row is written to `unmet_demand` (requested, available, shortfall).
- Every successful change bumps `cart.version`; `get_summary` records `summary_version = version` (the read-back). Confirmation requires them to be equal, so any change after the read-back resets confirmation.
- Prices come from `Distributor_Billing_Price_INR`; MRP is never read when calculating values. Money uses `Decimal`, rounded half-up to paise.

## 7. Confirmation (`engine/order_confirmation.py`)
Checks in order, all inside one write transaction:
1. cart exists; already confirmed -> `DUPLICATE_CONFIRMATION` (original order returned, nothing reserved); cancelled -> `CART_CLOSED`
2. `explicit_yes is True` (strict; `"yes"`, `1` do not count) else `CONSENT_REQUIRED`
3. cart not empty; latest version was read back; retailer not DNC
4. **stock revalidated now**; any shortfall -> `STOCK_CHANGED`, nothing reserved, shortfall logged, read-back reset
5. reserve every line, compute value, write `orders`, `order_lines`, mark cart `CONFIRMED`

Order JSON: order_id, cart_id, call_id, retailer_id, distributor_id, status, confirmation {explicit_consent, confirmed_at, utterance}, lines, total_units, order_value_inr, currency, pricing_basis, inventory_snapshot_date, flags, unmet_demand.
Flags: `UNMET_DEMAND_RECORDED`, `LOW_STOCK_LINE`, `STOCK_SNAPSHOT_OLDER_THAN_AS_OF_DATE`, `CONFIRMATION_UTTERANCE_MISSING`.

## 8. Supporting operations (`engine/operations.py`)
Each writes a structured row and returns it: `start_call`/`end_call` (controlled outcome codes), `schedule_callback` (PENDING; refused for DNC), `log_complaint` (OPEN + linked escalation by default), `escalate_to_human` (OPEN), `set_do_not_call` (registry row + cancels pending callbacks; idempotent), `log_market_insight` (never creates an order).

## 9. Call planner (`engine/call_planner.py`)
Implements the Implementation Plan (page 8) exactly:

`Priority = 0.40 * Due + 0.25 * Value + 0.20 * StockRisk + 0.15 * CrossSell`

There is **no callback term** in the score; retailer-requested callbacks are scheduled first, outside it. Weights, the 0.8 factor and all thresholds are in `config/business_rules.py`; the planner refuses to run if the weights stop summing to 1.

| Dimension | Definition (all in [0, 1]) | Missing input |
|---|---|---|
| Due | share of the retailer's SKUs with `Days_Since_Last_Order >= 0.8 * Purchase_Frequency_Days` (boundary inclusive; threshold computed exactly, e.g. 0.8 x 25 = 20) | `None` if frequency is missing/zero or no SKU has a days value; SKUs with unknown days are left out of the share |
| Value | **min-max normalisation** of `Typical_Order_Value_INR` over **all** retailers with a value: `(v - min) / (max - min)`. Population = the whole retailer base (not the current slot), so a retailer's Value never changes with the time of day | `None` if the retailer has no value, or if `max == min` (cannot normalise) |
| StockRisk | 1 if any SKU the retailer normally buys (has purchase history) has `Stock_Status = 'Low stock'` at the **mapped** distributor, else 0. "Out of stock" is not counted (the plan says low stock) | `None` if there is no history or no matching inventory row |
| CrossSell | 1 if `recommend()` returns a cross-sell for the retailer, i.e. the flag survives purchase-history and inventory validation, else 0 | `None` if the flag or purchase frequency is missing |

**Missing values:** reported as `None` in `components`, listed in `missing_inputs`, and contribute **0**. A missing input never creates score and is never replaced by a default or average.

**Reproducibility:** components and score are computed with exact `Fraction` arithmetic and rounded to 10 decimals only for output; all-ones scores exactly `1.0`, all-zeros exactly `0.0`. Ties break on retailer ID. The same data and slot give an identical plan (tested).

**Eligibility rules** (every applicable reason is reported per retailer):

| Reason code | Rule |
|---|---|
| `DO_NOT_CALL` | workbook flag or `dnc_registry`; never scored, never ranked |
| `OPEN_COMPLAINT_ESCALATION` | an OPEN escalation whose source is COMPLAINT (human-request escalations do not exclude) |
| `RECENTLY_CALLED` | a call started less than **3 x 24h** before the planning time (exactly 72h ago is eligible again); exempt if a retailer-requested callback or a no-answer retry is due |
| `CALLBACK_SCHEDULED_LATER` | retailer asked for a later time; never called early |
| `RETRY_NOT_DUE` | a no-answer retry is scheduled for later |
| `OUTSIDE_PREFERRED_WINDOW` | window start inclusive, end exclusive; a **due retailer-requested callback** overrides the window |
| `MISSING_PREFERRED_WINDOW` | no usable window: excluded rather than guessed |

**Order:** (1) retailers with a due retailer-requested callback, earliest requested time first (then ID), **regardless of score**; (2) everyone else by score descending. Placing a call marks callbacks that were already due as DONE.

**Output:** `CallPlan.assessments` has one entry for every retailer: `eligible`, `exclusion_reasons`, `components`, `contributions` (weight x component), `score`, `missing_inputs`, `tier` (CALLBACK / SCORE) and `rank`. `ranked` is the eligible subset in call order; `excluded` lists the rest with reasons. DNC retailers get reasons only (no components).

**No answer** (`record_no_answer`): the call ends as NOT_REACHED; up to **2 retries, 2 hours apart**, each of which must fall inside the preferred window (a retry outside the window is not scheduled, and nothing rolls to another day). Retries are system tasks: exempt from the cooldown, but with no callback priority. After the second retry the result is `RETRIES_EXHAUSTED` and the normal cooldown applies.

**Busy** (`record_busy`): in one transaction, schedules the retailer-requested callback, cancels any open cart of the call and ends it as CALLBACK_SCHEDULED. A callback time is required (none is invented). No order is ever pushed.

**Differences from `recommend()` worth knowing:** Due uses the plan's 0.8 factor, while replenishment recommendations use `>= 1.0 x` frequency; a retailer can therefore be "due" for calling before items become replenishment recommendations.
