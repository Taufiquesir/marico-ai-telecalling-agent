# Business Impact Assessment

All numbers in this document are **illustrative assumptions for a pilot to test**, not results. The prototype has not been run with real retailers, so no impact has been measured.

## How each metric is expected to move, and why

| Metric | Mechanism in this solution | How to measure in a pilot |
|---|---|---|
| Retailer engagement | Calls are timed to the retailer's preferred window, start in the retailer's language, and mention what they actually buy. Callbacks the retailer asks for are scheduled first. | Answer rate, call completion rate, share of calls that reach an offer |
| Calling productivity | The planner ranks retailers by due replenishment, order value, low-stock risk and cross-sell fit, skips DNC and recently called retailers, and one agent line handles many calls. Human reps handle only escalations. | Calls per rep-day vs calls handled by the agent; share of calls needing a human |
| Order conversion | The agent opens with the likely reorder (due SKUs, suggested quantity from history) instead of an open question, and checks stock so it never promises what cannot be shipped. | Orders per answered call, compared with a control group of retailers called by reps |
| Average order value | One validated cross-sell per call, in-stock only, based on purchase history; the suggested quantity is capped by history and stock. | Order value and lines per order, with and without the cross-sell |
| Assortment penetration | Cross-sell targets SKUs the retailer is not yet buying but that the flag and history support. | Number of distinct SKUs per retailer over 3 months |
| Cost per order | A call costs speech, model and telephony charges rather than a rep's time. Unmet demand is logged, which also helps supply planning. | (Total platform cost + escalation handling cost) / orders captured |

## A simple model to size the benefit (fill in your own numbers)

- Orders gained per day = answered calls x (agent conversion rate - current conversion rate).
- Incremental value per day = orders gained x average order value + extra lines per order x average line value.
- Cost per order = (telephony + STT + TTS + model cost per call x calls + escalation staff cost) / orders.
- Break-even: the agent is worth running when cost per order is below the current rep cost per order, or when it reaches retailers the reps cannot call at all.

## What the data says (from the synthetic workbook only)
The workbook contains typical order values, purchase frequencies, stock status and cross-sell flags per retailer. The prototype uses them for ranking and recommendations. The workbook is synthetic, so it cannot support any claim about real uplift.

## Pilot design to prove the impact
1. Pick one region and a few distributors; split retailers into agent-called and rep-called groups of similar size and value.
2. Run for 4 to 6 weeks. Track the table above weekly, plus complaint rate and escalation reasons.
3. Review a sample of calls in each language with native speakers.
4. Decide on scale-up only if conversion, AOV and cost per order beat the rep group and complaint rates do not rise.
