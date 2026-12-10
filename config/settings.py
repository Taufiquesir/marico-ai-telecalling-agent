"""Central configuration for the Marico AI Telecalling project.

Every path, constant and workbook-schema definition lives here so that no other
module hard-codes configuration. Values may be overridden with environment
variables (or a local ``.env`` file, which is git-ignored).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

# --- Business "today" -------------------------------------------------------
# The synthetic data is a snapshot as of this date; never use the wall clock.
AS_OF_DATE: date = date(2026, 11, 20)
DATE_FORMAT: str = "%Y-%m-%d"  # strict ISO format used in the workbook and DB

# --- Paths / database -------------------------------------------------------
DATA_RAW_DIR: Path = PROJECT_ROOT / "data" / "raw"
DATA_PROCESSED_DIR: Path = PROJECT_ROOT / "data" / "processed"
DOCS_DIR: Path = PROJECT_ROOT / "docs"
NOT_FOR_SUBMISSION_DIR: Path = PROJECT_ROOT / "not_for_submission"  # personal prep material; excluded from the submission

WORKBOOK_PATH: Path = Path(
    os.getenv("MARICO_WORKBOOK_PATH", DATA_RAW_DIR / "Marico_Synthetic_Data.xlsx")
)
DATABASE_PATH: Path = DATA_PROCESSED_DIR / "marico.db"
DATABASE_URL: str = os.getenv("MARICO_DATABASE_URL", f"sqlite:///{DATABASE_PATH}")

AUDIT_MARKDOWN_PATH: Path = DOCS_DIR / "data_quality_report.md"
AUDIT_JSON_PATH: Path = DOCS_DIR / "data_quality_report.json"
AUDIT_MAX_EXAMPLES: int = 10  # example rows kept per finding

# --- Domain constants -------------------------------------------------------
ALLOWED_DNC_FLAGS: frozenset[str] = frozenset({"Yes", "No"})
DNC_YES: str = "Yes"
ALLOWED_STOCK_STATUSES: frozenset[str] = frozenset({"Available", "Low stock", "Out of stock"})
STOCK_STATUS_OUT: str = "Out of stock"
RESERVATION_STATUSES: tuple[str, ...] = ("HELD", "CONFIRMED", "RELEASED", "EXPIRED")


@dataclass(frozen=True)
class SheetSpec:
    """Expected shape of one workbook sheet and its target table.

    ``columns`` maps column name -> kind, where kind is one of
    ``id`` / ``text`` (strings), ``int``, ``float`` or ``date``.
    """

    sheet: str
    table: str
    columns: dict[str, str]
    primary_key: tuple[str, ...] = ()


SHEET_SPECS: dict[str, SheetSpec] = {
    "Retailer_Master": SheetSpec(
        "Retailer_Master", "retailer_master",
        {"Retailer_ID": "id", "Retailer_Name": "text", "City": "text", "State": "text",
         "Preferred_Language": "text", "Outlet_Type": "text", "Retailer_Segment": "text",
         "Distributor_ID": "id", "Synthetic_Contact_ID": "text",
         "Estimated_Monthly_Sales_INR": "float"},
        ("Retailer_ID",)),
    "Product_Master": SheetSpec(
        "Product_Master", "product_master",
        {"SKU_ID": "id", "Brand": "text", "Product_Name": "text", "Pack_Size": "text",
         "Category": "text", "MRP_INR": "float", "Distributor_Billing_Price_INR": "float",
         "Selling_Unit": "text", "MOQ_Units": "int"},
        ("SKU_ID",)),
    "Purchase_History": SheetSpec(
        "Purchase_History", "purchase_history",
        {"Transaction_ID": "id", "Retailer_ID": "id", "SKU_ID": "id", "Order_Date": "date",
         "Last_Order_Quantity_Units": "int", "Previous_Order_Quantity_Units": "int",
         "Average_Monthly_Quantity_Units": "int", "Days_Since_Last_Order": "int"},
        ("Transaction_ID",)),
    "Distributor_Inventory": SheetSpec(
        "Distributor_Inventory", "distributor_inventory",
        {"Distributor_ID": "id", "SKU_ID": "id", "Available_Stock_Units": "int",
         "Stock_Status": "text", "Last_Updated": "date"},
        ("Distributor_ID", "SKU_ID")),
    "Retailer_Preferences": SheetSpec(
        "Retailer_Preferences", "retailer_preferences",
        {"Retailer_ID": "id", "Preferred_Calling_Window": "text", "Preferred_Language": "text",
         "Preferred_Brands": "text", "Purchase_Frequency_Days": "int",
         "Typical_Order_Value_INR": "float", "Cross_Sell_Opportunity": "text",
         "Do_Not_Call_Flag": "text"},
        ("Retailer_ID",)),
    "Call_Scenarios": SheetSpec(
        "Call_Scenarios", "call_scenarios",
        {"Scenario_ID": "id", "Scenario_Name": "text", "Retailer_Statement_or_Setup": "text",
         "Expected_Agent_Behaviour": "text", "Pass_Criteria": "text"},
        ("Scenario_ID",)),
}

README_SHEET: str = "README"
README_TABLE: str = "readme"
README_RECORDS_KEY: str = "Records"  # README row that states expected record counts

EXPECTED_SHEETS: tuple[str, ...] = (README_SHEET, *SHEET_SPECS)

# Parents first (insert order). Delete order is the reverse.
LOAD_ORDER: tuple[str, ...] = (
    "Retailer_Master", "Product_Master", "Purchase_History",
    "Distributor_Inventory", "Retailer_Preferences", "Call_Scenarios",
)


# --- Phase 2: conversational agent (no secrets here; the API key is read from the environment only) ---
LLM_MODEL: str = os.getenv("MARICO_LLM_MODEL", "claude-opus-5-5")  # any Claude model id; configurable
LLM_MAX_TOKENS: int = int(os.getenv("MARICO_LLM_MAX_TOKENS", "4096"))   # thinking tokens count against this
LLM_TIMEOUT_SECONDS: float = float(os.getenv("MARICO_LLM_TIMEOUT_SECONDS", "30"))
LLM_MAX_RETRIES: int = int(os.getenv("MARICO_LLM_MAX_RETRIES", "2"))    # SDK-level; model calls have no side effects
LLM_EFFORT: str | None = os.getenv("MARICO_LLM_EFFORT") or None         # low|medium|high|xhigh|max; None = model default
LLM_API_KEY_ENV_VAR: str = "ANTHROPIC_API_KEY"                           # name only, never the value
AGENT_MAX_TOOL_ITERATIONS: int = 8          # model<->tool round trips per retailer message
AGENT_MAX_MESSAGE_CHARS: int = 600          # longer retailer messages are truncated
AGENT_CALLBACK_MAX_DAYS: int = 30           # callbacks further out than this are rejected
AGENT_QUANTITY_LOOKBACK_MESSAGES: int = 6   # quantity_text must be quoted from the last N retailer messages
AGENT_IDENTITY_MAX_ATTEMPTS: int = 3        # failed name checks allowed; then offer a human or a callback (never auto wrong-person)
