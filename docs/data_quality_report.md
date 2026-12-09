# Data Quality Report

- As-of date: `2026-11-20`
- Workbook: `Marico_Synthetic_Data.xlsx` (SHA-256 `438b412ab83f5e49...`)
- Policy: this audit **reports** problems; it never fixes or drops data.

## How to read this report

Every check audits the **source data**, not the pipeline. Ingestion health is shown by the loader summary (and its exit code), not here.

| Level | Meaning |
|---|---|
| ERROR | Source data breaks a rule the loader/DB depends on (pipeline would fail or be unsafe). |
| WARNING | **Known source-data finding**, reported and left unchanged. Ingestion still succeeds. |
| INFO | Context only. |

**Pipeline-blocking errors: 0.** Source-data warnings: 3 (README count mismatches, truncated scenario text, last-order vs stock). These are real issues in the supplied workbook and are intentionally visible, not suppressed.

## Summary

Checks run: **27** | passed: **22** | errors: **0** | warnings: **3** | info: **2**

| Sheet | Rows |
|---|---|
| README | 10 |
| Retailer_Master | 100 |
| Product_Master | 20 |
| Purchase_History | 1000 |
| Distributor_Inventory | 200 |
| Retailer_Preferences | 100 |
| Call_Scenarios | 19 |

## Results

| ID | Check | Result | Count |
|---|---|---|---|
| DQ01 | Sheet and column structure | PASS | 0 |
| DQ02 | Missing / blank values | PASS | 0 |
| DQ03 | Duplicate primary keys | PASS | 0 |
| DQ04a | Duplicate distributor-SKU inventory combinations | PASS | 0 |
| DQ04b | Duplicate retailer-SKU purchase-history combinations | PASS | 0 |
| DQ05a | Orphan retailer references | PASS | 0 |
| DQ05b | Orphan SKU references | PASS | 0 |
| DQ05c | Distributor_ID value consistency (no distributor master exists) | PASS | 0 |
| DQ05d | Retailers without a preferences row | PASS | 0 |
| DQ06a | Invalid dates | PASS | 0 |
| DQ06b | Dates after AS_OF_DATE | PASS | 0 |
| DQ06c | Days_Since_Last_Order inconsistent with Order_Date | PASS | 0 |
| DQ07a | Non-numeric values in numeric columns | PASS | 0 |
| DQ07b | Negative quantities / prices / values | PASS | 0 |
| DQ07c | Fractional values in integer columns | PASS | 0 |
| DQ07d | Zero prices or billing price above MRP | PASS | 0 |
| DQ08a | Invalid Do_Not_Call_Flag values | PASS | 0 |
| DQ08b | Do-Not-Call retailers (informational) | INFO | 3 |
| DQ09a | Unknown stock status labels | PASS | 0 |
| DQ09b | Stock status contradicts quantity | PASS | 0 |
| DQ09c | Available vs Low-stock thresholds overlap | PASS | 0 |
| DQ10 | Actual row counts vs README claims | WARNING | 2 |
| DQ11 | Possibly truncated scenario text | WARNING | 2 |
| DQ12a | Purchased SKU has no inventory row at the retailer's distributor | PASS | 0 |
| DQ12b | Last order quantity exceeds current available stock | WARNING | 174 |
| DQ12c | Previously purchased SKU currently out of stock | INFO | 80 |
| DQ13 | Preferred_Language differs between Retailer_Master and Retailer_Preferences | PASS | 0 |

## Details

### DQ08b - Do-Not-Call retailers (informational) (INFO, info)

Retailers the agent must NEVER call. Listed so downstream logic can be verified.

Count: **3**

```json
{
  "with_purchase_history": 3
}
```

Examples (up to 10):
```json
[
  "R001",
  "R025",
  "R082"
]
```

### DQ10 - Actual row counts vs README claims (FAIL, warning)

README 'Records' text: "100 retailers; 20 SKUs; 1,000 purchase-history rows; 100 distributor-SKU inventory rows; 100 preference rows; 20 test scenarios.". Actual call scenarios: 19. Use ACTUAL counts, not the README text.

Count: **2**

```json
{
  "all_counts": [
    {
      "sheet": "Retailer_Master",
      "readme_claims": 100,
      "actual_rows": 100
    },
    {
      "sheet": "Product_Master",
      "readme_claims": 20,
      "actual_rows": 20
    },
    {
      "sheet": "Purchase_History",
      "readme_claims": 1000,
      "actual_rows": 1000
    },
    {
      "sheet": "Distributor_Inventory",
      "readme_claims": 100,
      "actual_rows": 200
    },
    {
      "sheet": "Retailer_Preferences",
      "readme_claims": 100,
      "actual_rows": 100
    },
    {
      "sheet": "Call_Scenarios",
      "readme_claims": 20,
      "actual_rows": 19
    }
  ],
  "actual_call_scenarios": 19
}
```

Examples (up to 10):
```json
[
  {
    "sheet": "Distributor_Inventory",
    "readme_claims": 100,
    "actual_rows": 200
  },
  {
    "sheet": "Call_Scenarios",
    "readme_claims": 20,
    "actual_rows": 19
  }
]
```

### DQ11 - Possibly truncated scenario text (FAIL, warning)

Expected behaviour / pass criteria ending in ';' ',' ':' look cut off. Do not guess the missing rule; confirm with the challenge owner.

Count: **2**

Examples (up to 10):
```json
[
  {
    "Scenario_ID": "CS08",
    "column": "Expected_Agent_Behaviour",
    "value": "Do not invent or promise a discount;"
  },
  {
    "Scenario_ID": "CS18",
    "column": "Expected_Agent_Behaviour",
    "value": "Ask for repetition/confirmation;"
  }
]
```

### DQ12b - Last order quantity exceeds current available stock (FAIL, warning)

Repeating the last order would breach 'never exceed available stock'. Recommendations must be capped by stock.

Count: **174**

```json
{
  "purchase_rows": 1000,
  "share_pct": 17.4
}
```

Examples (up to 10):
```json
[
  {
    "Transaction_ID": "T00028",
    "Retailer_ID": "R003",
    "Distributor_ID": "D001",
    "SKU_ID": "P009",
    "Last_Order_Quantity_Units": 15,
    "Available_Stock_Units": 13,
    "Stock_Status": "Low stock"
  },
  {
    "Transaction_ID": "T00040",
    "Retailer_ID": "R004",
    "Distributor_ID": "D001",
    "SKU_ID": "P008",
    "Last_Order_Quantity_Units": 12,
    "Available_Stock_Units": 6,
    "Stock_Status": "Low stock"
  },
  {
    "Transaction_ID": "T00044",
    "Retailer_ID": "R005",
    "Distributor_ID": "D001",
    "SKU_ID": "P006",
    "Last_Order_Quantity_Units": 19,
    "Available_Stock_Units": 13,
    "Stock_Status": "Low stock"
  },
  {
    "Transaction_ID": "T00052",
    "Retailer_ID": "R006",
    "Distributor_ID": "D001",
    "SKU_ID": "P012",
    "Last_Order_Quantity_Units": 2,
    "Available_Stock_Units": 0,
    "Stock_Status": "Out of stock"
  },
  {
    "Transaction_ID": "T00074",
    "Retailer_ID": "R008",
    "Distributor_ID": "D001",
    "SKU_ID": "P008",
    "Last_Order_Quantity_Units": 8,
    "Available_Stock_Units": 6,
    "Stock_Status": "Low stock"
  },
  {
    "Transaction_ID": "T00080",
    "Retailer_ID": "R008",
    "Distributor_ID": "D001",
    "SKU_ID": "P012",
    "Last_Order_Quantity_Units": 7,
    "Available_Stock_Units": 0,
    "Stock_Status": "Out of stock"
  },
  {
    "Transaction_ID": "T00083",
    "Retailer_ID": "R009",
    "Distributor_ID": "D001",
    "SKU_ID": "P007",
    "Last_Order_Quantity_Units": 8,
    "Available_Stock_Units": 7,
    "Stock_Status": "Low stock"
  },
  {
    "Transaction_ID": "T00094",
    "Retailer_ID": "R010",
    "Distributor_ID": "D001",
    "SKU_ID": "P008",
    "Last_Order_Quantity_Units": 10,
    "Available_Stock_Units": 6,
    "Stock_Status": "Low stock"
  },
  {
    "Transaction_ID": "T00103",
    "Retailer_ID": "R011",
    "Distributor_ID": "D002",
    "SKU_ID": "P017",
    "Last_Order_Quantity_Units": 9,
    "Available_Stock_Units": 0,
    "Stock_Status": "Out of stock"
  },
  {
    "Transaction_ID": "T00105",
    "Retailer_ID": "R011",
    "Distributor_ID": "D002",
    "SKU_ID": "P002",
    "Last_Order_Quantity_Units": 29,
    "Available_Stock_Units": 10,
    "Stock_Status": "Low stock"
  }
]
```

### DQ12c - Previously purchased SKU currently out of stock (INFO, info)

Retailer-SKU pairs with history whose distributor shows zero/Out-of-stock stock.

Count: **80**

```json
{
  "purchase_rows": 1000
}
```

Examples (up to 10):
```json
[
  {
    "Transaction_ID": "T00052",
    "Retailer_ID": "R006",
    "Distributor_ID": "D001",
    "SKU_ID": "P012",
    "Last_Order_Quantity_Units": 2,
    "Available_Stock_Units": 0,
    "Stock_Status": "Out of stock"
  },
  {
    "Transaction_ID": "T00080",
    "Retailer_ID": "R008",
    "Distributor_ID": "D001",
    "SKU_ID": "P012",
    "Last_Order_Quantity_Units": 7,
    "Available_Stock_Units": 0,
    "Stock_Status": "Out of stock"
  },
  {
    "Transaction_ID": "T00103",
    "Retailer_ID": "R011",
    "Distributor_ID": "D002",
    "SKU_ID": "P017",
    "Last_Order_Quantity_Units": 9,
    "Available_Stock_Units": 0,
    "Stock_Status": "Out of stock"
  },
  {
    "Transaction_ID": "T00110",
    "Retailer_ID": "R011",
    "Distributor_ID": "D002",
    "SKU_ID": "P009",
    "Last_Order_Quantity_Units": 11,
    "Available_Stock_Units": 0,
    "Stock_Status": "Out of stock"
  },
  {
    "Transaction_ID": "T00113",
    "Retailer_ID": "R012",
    "Distributor_ID": "D002",
    "SKU_ID": "P019",
    "Last_Order_Quantity_Units": 5,
    "Available_Stock_Units": 0,
    "Stock_Status": "Out of stock"
  },
  {
    "Transaction_ID": "T00121",
    "Retailer_ID": "R013",
    "Distributor_ID": "D002",
    "SKU_ID": "P009",
    "Last_Order_Quantity_Units": 5,
    "Available_Stock_Units": 0,
    "Stock_Status": "Out of stock"
  },
  {
    "Transaction_ID": "T00123",
    "Retailer_ID": "R013",
    "Distributor_ID": "D002",
    "SKU_ID": "P005",
    "Last_Order_Quantity_Units": 13,
    "Available_Stock_Units": 0,
    "Stock_Status": "Out of stock"
  },
  {
    "Transaction_ID": "T00124",
    "Retailer_ID": "R013",
    "Distributor_ID": "D002",
    "SKU_ID": "P017",
    "Last_Order_Quantity_Units": 11,
    "Available_Stock_Units": 0,
    "Stock_Status": "Out of stock"
  },
  {
    "Transaction_ID": "T00131",
    "Retailer_ID": "R014",
    "Distributor_ID": "D002",
    "SKU_ID": "P009",
    "Last_Order_Quantity_Units": 21,
    "Available_Stock_Units": 0,
    "Stock_Status": "Out of stock"
  },
  {
    "Transaction_ID": "T00141",
    "Retailer_ID": "R015",
    "Distributor_ID": "D002",
    "SKU_ID": "P009",
    "Last_Order_Quantity_Units": 5,
    "Available_Stock_Units": 0,
    "Stock_Status": "Out of stock"
  }
]
```

