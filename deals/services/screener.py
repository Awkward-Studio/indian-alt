import json
import logging
import re
import requests
import unicodedata
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from bs4 import BeautifulSoup
from django.db import transaction
from django.utils import timezone

from ai_orchestrator.services.embedding_processor import EmbeddingService
from ai_orchestrator.services.llm_providers import AnthropicProviderService
from deals.models import (
    Deal,
    VentureIntelligenceCompanyProfile,
    VentureIntelligenceCompanyRelation,
    VentureIntelligenceFinancialStatement,
    VentureIntelligenceRelationType,
    VentureIntelligenceStatementType,
)
from deals.services.venture_intelligence import normalize_cin

logger = logging.getLogger(__name__)


def _extract_json_object(text: str) -> dict[str, Any]:
    cleaned = (text or "").strip()
    if not cleaned:
        return {}
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if not match:
            return {}
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            return {}


def _clean_text(value: Any, *, max_length: int = 500) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:max_length]


def _normalize_exchange(value: Any) -> str:
    text = _clean_text(value, max_length=40).upper()
    if text in {"NATIONAL STOCK EXCHANGE", "NSE INDIA"}:
        return "NSE"
    if text in {"BOMBAY STOCK EXCHANGE"}:
        return "BSE"
    return text


def _first_present(row: dict[str, Any], keys: list[str]) -> Any:
    for key in keys:
        value = row.get(key)
        if value not in (None, ""):
            return value
    return None


def _number_from_value(value: Any) -> float | None:
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value)
    negative = "(" in text and ")" in text
    cleaned = re.sub(r"[^0-9.\-]", "", text.replace(",", ""))
    if cleaned in {"", "-", ".", "-."}:
        return None
    try:
        parsed = float(cleaned)
        return -parsed if negative and parsed > 0 else parsed
    except ValueError:
        return None


def _format_fy_for_comps(date=None) -> str:
    current = date or timezone.localdate()
    if 4 <= current.month <= 9:
        fy_year = current.year
    elif current.month >= 10:
        fy_year = current.year + 1
    else:
        fy_year = current.year
    return f"FY{str(fy_year)[-2:]}"


def _fy_from_period(period: Any) -> str:
    text = _clean_text(period, max_length=40)
    match = re.search(r"\b(?:Mar|March)\s+(\d{4})\b", text, re.IGNORECASE)
    if match:
        return f"FY{match.group(1)[-2:]}"
    return text or "N/A"


def _metric_key(value: Any) -> str:
    text = _clean_text(value, max_length=120).lower()
    text = text.replace("+", "")
    text = text.replace("%", " percent")
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    aliases = {
        "sales": "sales",
        "revenue": "sales",
        "operating_revenue": "sales",
        "expenses": "expenses",
        "operating_profit": "operating_profit",
        "opm_percent": "opm_percent",
        "other_income": "other_income",
        "interest": "interest",
        "depreciation": "depreciation",
        "profit_before_tax": "profit_before_tax",
        "tax_percent": "tax_percent",
        "net_profit": "net_profit",
        "eps_in_rs": "eps",
        "dividend_payout_percent": "dividend_payout_percent",
        "equity_capital": "equity_capital",
        "reserves": "reserves",
        "borrowings": "borrowings",
        "other_liabilities": "other_liabilities",
        "total_liabilities": "total_liabilities",
        "fixed_assets": "fixed_assets",
        "cwip": "cwip",
        "investments": "investments",
        "other_assets": "other_assets",
        "total_assets": "total_assets",
        "cash_from_operating_activity": "cash_from_operations",
        "cash_from_investing_activity": "cash_from_investing",
        "cash_from_financing_activity": "cash_from_financing",
        "net_cash_flow": "net_cash_flow",
        "free_cash_flow": "free_cash_flow",
        "cfo_ebitda": "cfo_op",
        "cfo_op": "cfo_op",
        "debtor_days": "debtor_days",
        "inventory_days": "inventory_days",
        "days_payable": "days_payable",
        "cash_conversion_cycle": "cash_conversion_cycle",
        "working_capital_days": "working_capital_days",
        "roce_percent": "roce_percent",
    }
    return aliases.get(text, text)


def _extract_company_name(soup: BeautifulSoup, fallback: str = "") -> str:
    heading = soup.select_one("h1")
    if heading:
        text = _clean_text(heading.get_text(" ", strip=True), max_length=200)
        if text:
            return text
    title = soup.select_one("title")
    if title:
        text = _clean_text(title.get_text(" ", strip=True), max_length=200)
        text = re.sub(r"\s*-\s*Screener.*$", "", text, flags=re.IGNORECASE).strip()
        if text:
            return text
    return fallback


def _extract_ticker_from_url(url: str) -> str:
    match = re.search(r"/company/([^/]+)/?", url or "", re.IGNORECASE)
    if not match:
        return ""
    symbol = match.group(1).upper()
    return "" if symbol in {"", "COMPARE"} else symbol


def _company_match_key(value: Any) -> str:
    text = unicodedata.normalize("NFKD", _clean_text(value, max_length=200).lower())
    text = "".join(character for character in text if not unicodedata.combining(character))
    text = text.replace("&", " and ")
    text = re.sub(
        r"\b(ltd|limited|india|pvt|private|plc|inc|corp|corporation|co|company)\b",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


_SCREENER_SEARCH_ALIASES = {
    # Screener indexes this consumer-facing listed company by its legal name.
    "dmart": ("Avenue Supermarts",),
    "d mart": ("Avenue Supermarts",),
    "tcs": ("Tata Consultancy Services",),
    "hcltech": ("HCL Technologies",),
    "spencers": ("Spencers Retail",),
    "style baazar": ("Baazar Style Retail",),
    "nykaa": ("FSN E-Commerce Ventures",),
}


def _select_current_peer(peers: list[dict[str, Any]], *, company_name: str, ticker: str = "") -> dict[str, Any]:
    if not peers:
        return {}

    ticker_key = _clean_text(ticker, max_length=40).upper()
    if ticker_key:
        ticker_pattern = re.compile(rf"/company/{re.escape(ticker_key)}(?:/|$)", re.IGNORECASE)
        for peer in peers:
            if ticker_pattern.search(str(peer.get("url") or "")):
                return peer

    company_key = _company_match_key(company_name)
    if not company_key:
        return {}

    for peer in peers:
        if _company_match_key(peer.get("company")) == company_key:
            return peer

    return {}


def _parse_peers_table_html(html: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html or "", "lxml")
    table = soup.select_one("table")
    if not table:
        return []
    trs = table.select("tr")
    if len(trs) < 2:
        return []
    # Modern tables put a linked company first, with optional sector KPIs
    # spanning multiple columns. Historical tables have a serial number first.
    keys = {
        "cmp": "cmp_rs", "p_e": "p_e", "mar_cap": "mar_cap_rs_cr",
        "div_yld": "dividend_yield_percent", "np_qtr": "net_profit_quarter",
        "qtr_profit_var": "quarterly_profit_growth_percent",
        "sales_qtr": "sales_quarter", "qtr_sales_var": "quarterly_sales_growth_percent",
        "roce": "roce_percent",
    }
    headers = []
    peers = []
    seen = set()
    for tr in trs:
        cells = tr.find_all(["th", "td"], recursive=False)
        if tr.find("th") and not tr.find("td"):
            headers = []
            for cell in cells:
                label = cell.select_one(".has-tooltip > span > span, .underline-link") or cell
                key = _metric_key(label.get_text(" ", strip=True))
                headers.append(keys.get(key, key))
            continue
        name_index = 1 if headers and headers[0] in {"s_no", "sr_no"} else 0
        if len(cells) <= name_index:
            continue
        link = cells[name_index].select_one('a[href^="/company/"], a[href^="https://www.screener.in/company/"]')
        if not link:
            continue
        url = _normalize_screener_url(requests.compat.urljoin("https://www.screener.in", link["href"]))
        ticker = _extract_ticker_from_url(url)
        name = _clean_text(link.get_text(" ", strip=True), max_length=200)
        if not ticker or ticker in seen or name.casefold() in {"source", "median", "average"} or not any(c.isalpha() for c in name):
            continue
        seen.add(ticker)
        row = {"source": "Screener peers", "company": name, "url": url, "ticker": ticker}
        index = 0
        for cell in cells:
            span = str(cell.get("colspan", "1"))
            width = int(span) if span.isdigit() else 1
            if width == 1 and index < len(headers) and headers[index] in keys.values():
                row[headers[index]] = _number_from_value(cell.get_text(" ", strip=True))
            index += width
        peers.append(row)
    return peers


def _parse_screener_section_table(soup: BeautifulSoup, section_id: str) -> list[dict[str, Any]]:
    section = soup.select_one(f"section#{section_id}")
    if not section:
        return []
    table = section.select_one("table")
    if not table:
        return []
    rows = []
    for tooltip in table.select(".tooltip"):
        tooltip.decompose()
    for tr in table.select("tr"):
        cells = [_clean_text(cell.get_text(" ", strip=True), max_length=120) for cell in tr.select("th, td")]
        if any(cells):
            rows.append(cells)
    if len(rows) < 2:
        return []
    headers = rows[0][1:]
    period_rows = {
        index: {"period": header, "fy": _fy_from_period(header), "source": "Screener"}
        for index, header in enumerate(headers, 1) if header
    }
    for row in rows[1:]:
        if len(row) < 2:
            continue
        key = _metric_key(row[0])
        if not key:
            continue
        for index, values in period_rows.items():
            if index < len(row):
                values[key] = _number_from_value(row[index])
    return list(period_rows.values())


def _parse_screener_peers(soup: BeautifulSoup) -> list[dict[str, Any]]:
    section = soup.select_one("section#peers")
    if not section:
        return []
    table = section.select_one("table")
    if not table:
        return []
    return _parse_peers_table_html(str(table))


def _period_sort_year(row: dict[str, Any]) -> int | None:
    text = _clean_text(row.get("fy") or row.get("period"), max_length=40)
    fy_match = re.search(r"\bFY(\d{2}|\d{4})\b", text, re.IGNORECASE)
    if fy_match:
        year = int(fy_match.group(1))
        return 2000 + year if year < 100 else year
    year_match = re.search(r"\b(20\d{2}|19\d{2})\b", text)
    if year_match:
        return int(year_match.group(1))
    return None


def _latest_period_row(rows: list[dict[str, Any]]) -> dict[str, Any]:
    dated = [row for row in rows if isinstance(row, dict) and row.get("period")]
    if not dated:
        return rows[-1] if rows else {}
    return max(dated, key=lambda row: (_period_sort_year(row) or -1, dated.index(row)))


def _latest_snapshot_year(snapshot: dict[str, Any]) -> int:
    years = [
        _period_sort_year(row)
        for row in snapshot.get("profit_loss") or []
        if isinstance(row, dict)
    ]
    return max([year for year in years if year is not None], default=0)


def _normalize_trading_comps(payload: dict[str, Any], *, company_name: str) -> dict[str, Any]:
    raw = payload.get("trading_comps") if isinstance(payload.get("trading_comps"), dict) else {}
    market_cap = _first_present(raw, ["equity_value", "market_cap"])
    if market_cap is None:
        market_cap = payload.get("market_cap")
    net_debt = _first_present(raw, ["net_debt"])
    ev = _first_present(raw, ["ev", "enterprise_value", "ev_rs_cr"])
    if ev is None:
        ev = payload.get("enterprise_value")
    sales = _first_present(raw, ["sales", "revenue", "operating_revenue"])
    ebitda = _first_present(raw, ["ebitda", "operating_profit"])
    ev_num = _number_from_value(ev)
    market_cap_num = _number_from_value(market_cap)
    net_debt_num = _number_from_value(net_debt)
    sales_num = _number_from_value(sales)
    ebitda_num = _number_from_value(ebitda)
    ev_sales = _number_from_value(_first_present(raw, ["ev_sales", "ev_to_sales", "revenue_multiple"]))
    ev_ebitda = _number_from_value(_first_present(raw, ["ev_ebitda", "ev_to_ebitda", "ebitda_multiple"]))
    latest_pl = _latest_period_row(payload.get("profit_loss") or [])
    if sales is None:
        sales = _first_present(latest_pl, ["sales", "revenue"])
        sales_num = _number_from_value(sales)
    if ebitda is None:
        ebitda = _first_present(latest_pl, ["operating_profit", "ebitda"])
        ebitda_num = _number_from_value(ebitda)
    if ev_num is None and market_cap_num is not None and net_debt_num is not None:
        ev_num = market_cap_num + net_debt_num
    if ev_sales is None and ev_num is not None and sales_num:
        ev_sales = ev_num / sales_num
    if ev_ebitda is None and ev_num is not None and ebitda_num:
        ev_ebitda = ev_num / ebitda_num
    fy = raw.get("fy") or latest_pl.get("fy")
    return {
        "date": raw.get("date"),
        "company": raw.get("company") or company_name,
        "investor": raw.get("investor"),
        "fy": fy,
        "gross_margin": _number_from_value(raw.get("gross_margin")),
        "ebitda_margin": _number_from_value(raw.get("ebitda_margin")),
        "net_debt": net_debt_num,
        "equity_value": market_cap_num,
        "ev": ev_num,
        "sales": sales_num,
        "ev_sales": ev_sales,
        "ebitda": ebitda_num,
        "ev_ebitda": ev_ebitda,
        "source": raw.get("source") or "Screener",
        "raw": raw,
    }


def _apply_trading_comps_to_financial_row(row: dict[str, Any], trading_comps: dict[str, Any]) -> dict[str, Any]:
    data = {**row, "source": row.get("source") or "Screener"}
    if not trading_comps:
        return data

    ev = _number_from_value(trading_comps.get("ev"))
    equity_value = _number_from_value(trading_comps.get("equity_value"))
    sales = _number_from_value(_first_present(row, ["sales", "revenue"]))
    ebitda = _number_from_value(_first_present(row, ["operating_profit", "ebitda"]))

    data.update({
        "date": trading_comps.get("date"),
        "company": trading_comps.get("company"),
        "investor": trading_comps.get("investor"),
        "fy_comps": row.get("fy") or row.get("period"),
        "gross_margin": trading_comps.get("gross_margin"),
        "ebitda_margin": trading_comps.get("ebitda_margin"),
        "net_debt": trading_comps.get("net_debt"),
        "equity_value": equity_value,
        "ev": ev,
        "sales": sales,
        "ev_sales": ev / sales if ev is not None and sales is not None and sales > 0 else None,
        "ebitda": ebitda,
        "ev_ebitda": ev / ebitda if ev is not None and ebitda is not None and ebitda > 0 else None,
    })
    return data


def _screener_url_for(ticker: str = "", screener_url: str = "") -> str:
    if screener_url:
        return screener_url
    symbol = _clean_text(ticker, max_length=40).upper()
    if not symbol:
        return ""
    return f"https://www.screener.in/company/{symbol}/consolidated/"


def _normalize_screener_url(value: Any) -> str:
    """
    Return a canonical, fetch-safe Screener company URL.

    Competitor candidates and the search fallback both contain externally
    sourced URLs, so only the official HTTPS host and company-page paths are
    accepted before requests.get() sees them.
    """
    raw_url = _clean_text(value, max_length=500)
    if not raw_url:
        return ""
    try:
        parsed = urlsplit(raw_url)
        has_invalid_authority = bool(parsed.username or parsed.password or parsed.port)
    except ValueError:
        return ""
    if (
        parsed.scheme.lower() != "https"
        or (parsed.hostname or "").lower() not in {"screener.in", "www.screener.in"}
        or has_invalid_authority
    ):
        return ""

    path = re.sub(r"/+", "/", parsed.path or "")
    if not re.fullmatch(r"/company/[^/]+(?:/consolidated)?/?", path, flags=re.IGNORECASE):
        return ""
    canonical_path = f"{path.rstrip('/')}/"
    return urlunsplit(("https", "www.screener.in", canonical_path, "", ""))


def _parse_screener_number(value: Any) -> float | None:
    parsed = _number_from_value(value)
    return parsed


def _extract_top_ratios(html: str) -> dict[str, Any]:
    soup = BeautifulSoup(html or "", "lxml")
    ratios: dict[str, Any] = {}
    for item in soup.select("#top-ratios li"):
        name = item.select_one(".name")
        number = item.select_one(".number")
        if not name or not number:
            continue
        key = re.sub(r"\s+", " ", name.get_text(" ", strip=True)).strip().lower()
        value_text = re.sub(r"\s+", " ", number.get_text(" ", strip=True)).strip()
        ratios[key] = {
            "display": value_text,
            "number": _parse_screener_number(value_text),
        }
    return ratios


def _normalize_profit_loss_row(row: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(row)
    normalized["revenue"] = _first_present(row, ["revenue", "sales", "operating_revenue", "operating_income", "total_income"])
    normalized["ebitda"] = _first_present(row, ["ebitda", "operating_profit", "operating_profit_after_other_income"])
    normalized["pat"] = _first_present(row, ["pat", "net_profit", "profit_after_tax", "net_profit_after_tax"])
    return normalized


def _normalize_balance_sheet_row(row: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(row)
    normalized["total_assets"] = _first_present(row, ["total_assets", "assets"])
    normalized["total_liabilities"] = _first_present(row, ["total_liabilities", "liabilities"])
    normalized["net_worth"] = _first_present(row, ["net_worth", "equity", "shareholders_funds"])
    if normalized["net_worth"] is None:
        capital = _number_from_value(row.get("equity_capital"))
        reserves = _number_from_value(row.get("reserves"))
        if capital is not None and reserves is not None:
            normalized["net_worth"] = capital + reserves
    normalized["borrowings"] = _first_present(row, ["borrowings", "debt", "total_debt"])
    normalized["cash_and_equivalents"] = _first_present(row, ["cash_and_equivalents", "cash", "cash_equivalents"])
    return normalized


def _normalize_cash_flow_row(row: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(row)
    normalized["cash_from_operations"] = _first_present(row, ["cash_from_operations", "operating_cash_flow", "cfo"])
    normalized["cash_from_investing"] = _first_present(row, ["cash_from_investing", "investing_cash_flow", "cfi"])
    normalized["cash_from_financing"] = _first_present(row, ["cash_from_financing", "financing_cash_flow", "cff"])
    normalized["net_cash_flow"] = _first_present(row, ["net_cash_flow", "net_change_in_cash"])
    return normalized


def _exchange_ids(soup: BeautifulSoup) -> dict[str, str]:
    ids = {}
    for link in soup.select("a[href]"):
        text = link.get_text(" ", strip=True).upper()
        match = re.fullmatch(r"(BSE|NSE):\s*([A-Z0-9&.-]+)", text)
        if match:
            exchange, code = match.groups()
            host = urlsplit(link["href"]).hostname or ""
            if host in {"www.bseindia.com", "www.nseindia.com", "bseindia.com", "nseindia.com"}:
                ids[exchange] = code
    return ids


def _check_identity(snapshot, name, ticker):
    key = _company_match_key(name)
    accepted = {key, *map(_company_match_key, _SCREENER_SEARCH_ALIASES.get(key, ()))}
    symbol = snapshot.get("ticker", "")
    if ticker and ticker.upper() not in {symbol, *snapshot.get("exchange_ids", {}).values()}:
        raise ValueError("The selected ticker is not an exchange identifier on the Screener page.")
    if _company_match_key(snapshot.get("company_name")) not in accepted and not (symbol and name.upper() == symbol):
        raise ValueError("The requested company name does not match the Screener page.")
    return snapshot


class ScreenerCompanyService:
    """
    Fetches listed-company competitor data from Screener HTML and stores it in
    the existing company profile and relation tables.
    """

    def search_company(
        self,
        company_name: str,
        *,
        ticker: str = "",
        exchange: str = "",
        resolve_fallback: bool = False,
        raise_on_error: bool = False,
    ) -> dict[str, Any]:
        name_key = _company_match_key(company_name)
        if not name_key:
            return {}
        known_aliases = _SCREENER_SEARCH_ALIASES.get(name_key, ())
        parenthetical = re.findall(r"\(([^)]+)\)", company_name or "")
        outer_name = re.sub(r"\s*\([^)]*\)\s*", " ", company_name or "").strip()
        first_meaningful_token = next(
            (
                token for token in re.findall(r"[A-Za-z0-9]+", outer_name)
                if len(token) >= 4 and token.casefold() not in {"india", "limited", "private"}
            ),
            "",
        )
        queries = list(dict.fromkeys(
            value.strip()
            for value in [
                company_name,
                ticker,
                *known_aliases,
                *parenthetical,
                outer_name,
                first_meaningful_token,
            ]
            if value and value.strip()
        ))[:4]

        results = []
        successful_requests = 0
        last_error: Exception | None = None
        for query in queries:
            try:
                response = requests.get(
                    "https://www.screener.in/api/company/search/",
                    params={"q": query},
                    headers={
                        "User-Agent": (
                            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                            "AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/120.0.0.0 Safari/537.36"
                        )
                    },
                    timeout=12,
                )
                response.raise_for_status()
                query_results = response.json()
            except Exception as exc:
                last_error = exc
                logger.warning("Direct Screener company search failed for %s: %s", query, exc)
                continue
            successful_requests += 1
            if isinstance(query_results, list) and query_results:
                results.extend(query_results)
                if any(isinstance(hit, dict) and _company_match_key(hit.get("name")) in
                       {name_key, *map(_company_match_key, known_aliases)} for hit in query_results):
                    break
        if not successful_requests and last_error is not None and raise_on_error:
            raise last_error
        if not results and not resolve_fallback:
            return {}

        matches = []
        name_tokens = {
            token for token in name_key.split()
            if len(token) > 1 and token not in {"and", "the"}
        }
        for result in results:
            if not isinstance(result, dict):
                continue
            result_key = _company_match_key(result.get("name"))
            if not result_key:
                continue
            alias_keys = {_company_match_key(value) for value in known_aliases}
            result_ticker = _extract_ticker_from_url(str(result.get("url") or ""))
            if ticker and result_ticker != ticker.upper() and not ticker.isdigit():
                continue
            exact = result_key == name_key or result_key in alias_keys or name_key == result_ticker.casefold()
            result_tokens = {
                token for token in result_key.split()
                if len(token) > 1 and token not in {"and", "the"}
            }
            if exact and "(merged)" not in str(result.get("name")).casefold():
                matches.append((exact, len(name_tokens & result_tokens), result))
        if len({item[2].get("url") for item in matches}) > 1:
            return {}
        if not matches:
            if not resolve_fallback:
                return {}
            try:
                resolved = self.resolve_screener_url(
                    company_name,
                    ticker=ticker,
                    exchange=exchange,
                )
            except Exception:
                if raise_on_error:
                    raise
                return {}
            screener_url = _normalize_screener_url(resolved.get("screener_url"))
            if not screener_url:
                return {}
            return {
                "company_name": _clean_text(resolved.get("company_name") or company_name, max_length=200),
                "ticker": _clean_text(resolved.get("ticker") or _extract_ticker_from_url(screener_url), max_length=40).upper(),
                "exchange": _normalize_exchange(resolved.get("exchange") or exchange),
                "screener_url": screener_url,
                "warehouse_id": "",
                "resolution_source": "grounded_url_resolver",
            }

        result = max(matches, key=lambda item: (item[0], item[1]))[2]
        screener_url = _normalize_screener_url(
            f"https://www.screener.in{result.get('url') or ''}"
        )
        if not screener_url:
            return {}
        return {
            "company_name": _clean_text(result.get("name"), max_length=200),
            "ticker": _extract_ticker_from_url(screener_url),
            "screener_url": screener_url,
            "warehouse_id": str(result.get("id") or ""),
        }

    def fetch_public_company_snapshot(
        self,
        company_name: str,
        *,
        ticker: str = "",
        exchange: str = "",
        screener_url: str = "",
    ) -> dict[str, Any]:
        supplied_url = _normalize_screener_url(screener_url)
        attempted_urls = set()
        if screener_url and not supplied_url:
            logger.warning("Ignoring invalid Screener URL supplied for %s", company_name)

        # A grounded URL is the cheapest and most precise path. A ticker-derived
        # URL remains deterministic and requires no SearXNG request.
        if supplied_url:
            url_symbol = _extract_ticker_from_url(supplied_url)
            if ticker and not ticker.isdigit() and url_symbol != _clean_text(ticker, max_length=40).upper():
                raise ValueError("The Screener link and selected ticker refer to different companies.")
            attempted_urls.add(supplied_url)
            direct = self.fetch_screener_direct_snapshot(
                ticker=ticker,
                screener_url=supplied_url,
            )
            if direct.get("is_listed"):
                return _check_identity(direct, company_name, ticker)

        if ticker:
            symbol = _clean_text(ticker, max_length=40).upper()
            attempted_urls.update({
                f"https://www.screener.in/company/{symbol}/consolidated/",
                f"https://www.screener.in/company/{symbol}/",
            })
            direct = self.fetch_screener_direct_snapshot(ticker=ticker)
            if direct.get("is_listed"):
                return _check_identity(direct, company_name, ticker)

        if not ticker and not supplied_url:
            match = self.search_company(company_name)
            matched_symbol = match.get("ticker")
            allowed_names = {_company_match_key(company_name)}
            allowed_names.update(_company_match_key(alias) for alias in
                                 _SCREENER_SEARCH_ALIASES.get(_company_match_key(company_name), ()))
            if matched_symbol and _company_match_key(match.get("company_name")) in allowed_names:
                direct = self.fetch_screener_direct_snapshot(ticker=matched_symbol)
                if direct.get("is_listed") and _company_match_key(direct.get("company_name")) in allowed_names:
                    return _check_identity(direct, company_name, ticker)

        # Search is intentionally last: use it only when neither deterministic
        # direct-fetch route produced a parseable listed-company snapshot.
        resolved = self.resolve_screener_url(company_name, ticker=ticker, exchange=exchange)
        resolved_url = _normalize_screener_url(resolved.get("screener_url"))
        resolved_ticker = _clean_text(resolved.get("ticker"), max_length=40).upper()
        original_ticker = _clean_text(ticker, max_length=40).upper()
        retry_url = resolved_url if resolved_url not in attempted_urls else ""
        has_new_ticker = bool(resolved_ticker and resolved_ticker != original_ticker)
        should_retry_direct = bool(retry_url or has_new_ticker)
        direct = (
            self.fetch_screener_direct_snapshot(
                ticker=resolved_ticker or original_ticker,
                screener_url=retry_url,
            )
            if should_retry_direct
            else {}
        )
        if direct.get("is_listed"):
            if not ticker and not supplied_url and _company_match_key(direct.get("company_name")) not in allowed_names:
                raise ValueError("The returned Screener company name differs from the requested company. Select its ticker.")
            for key in ("ticker", "exchange", "industry", "sector", "website"):
                if not direct.get(key) and resolved.get(key):
                    direct[key] = resolved.get(key)
            return _check_identity(direct, company_name, ticker)

        return {
            "is_listed": False,
            "company_name": company_name,
            "ticker": ticker,
            "exchange": exchange,
            "summary": "No parseable Screener page was found.",
            "sources": [],
            "resolver_raw_response": resolved.get("raw_response"),
        }

    def resolve_screener_url(self, company_name: str, *, ticker: str = "", exchange: str = "") -> dict[str, Any]:
        from django.core.cache import cache

        name_key = _company_match_key(company_name)
        ticker_key = _clean_text(ticker, max_length=40).upper()
        cache_key = f"screener:resolved:{name_key}:{ticker_key}"
        try:
            cached = cache.get(cache_key)
            if isinstance(cached, dict):
                return cached
        except Exception:
            pass

        from ai_orchestrator.services.search_provider import SearXNGProviderService

        # Fast direct web search: targeted site query bypasses heavy query planning and secondary LLM calls.
        search_service = SearXNGProviderService()
        direct_queries = [
            f'"{company_name}" site:screener.in/company/',
        ]
        if ticker:
            direct_queries.append(f"{company_name} {ticker} site:screener.in/company/")
        else:
            direct_queries.append(f"{company_name} site:screener.in/company/")

        for direct_query in list(dict.fromkeys(direct_queries)):
            try:
                raw_hits = search_service._search_results(direct_query, num_results=3)
            except Exception as exc:
                logger.warning("SearXNG direct lookup failed for %s: %s", direct_query, exc)
                raw_hits = []

            for hit in raw_hits:
                hit_url = _normalize_screener_url(hit.get("url"))
                hit_ticker = _extract_ticker_from_url(hit_url)
                if hit_url and hit_ticker and (not ticker_key or hit_ticker == ticker_key):
                    payload = {
                        "is_listed": True,
                        "company_name": company_name,
                        "ticker": hit_ticker,
                        "exchange": exchange or "NSE",
                        "screener_url": hit_url,
                        "resolution_source": "targeted_web_search",
                        "raw_response": hit.get("title") or "",
                    }
                    try:
                        cache.set(cache_key, payload, timeout=86400 * 7)
                    except Exception:
                        pass
                    return payload

        from ai_orchestrator.services.pipeline_registry import PipelineRegistryService
        _, prompt, _ = PipelineRegistryService.render_prompt_stage(
            "company_enrichment",
            "screener_resolve",
            company_name=company_name,
            ticker=ticker or "N/A",
            exchange=exchange or "N/A",
        )
        system_prompt, _, system_stage = PipelineRegistryService.render_prompt_stage(
            "company_enrichment", "screener_system"
        )
        if not system_prompt:
            system_prompt = system_stage.prompt_revision.user_template

        search_query = f"{company_name} {ticker} screener.in profile".strip()
        search_hits = search_service._search_results(search_query, num_results=3)
        search_context = search_service.format_context(search_hits)

        augmented_prompt = f"Using ONLY the following web search context:\n{search_context}\n\n{prompt}"

        from ai_orchestrator.services.llm_providers import VLLMProviderService
        service = VLLMProviderService()
        available_models = service.get_available_models()
        model_name = available_models[0] if available_models else "local-model"

        result = service.execute_standard(
            {
                "model": model_name,
                "system": system_prompt,
                "prompt": augmented_prompt,
                "options": {
                    "temperature": 0.0,
                },
            },
            timeout=600,
        )
        payload = _extract_json_object(result.get("response") or "")
        payload["raw_response"] = result.get("response") or ""
        if payload.get("screener_url") or payload.get("ticker"):
            try:
                cache.set(cache_key, payload, timeout=86400 * 7)
            except Exception:
                pass
        return payload

    def fetch_screener_direct_snapshot(self, *, ticker: str = "", screener_url: str = "") -> dict[str, Any]:
        trusted_url = _normalize_screener_url(screener_url) if screener_url else ""
        if screener_url and not trusted_url:
            logger.warning("Ignoring invalid direct Screener URL")
            return {}
        url = _screener_url_for(ticker=ticker, screener_url=trusted_url)
        if not url:
            return {}
        candidate_urls = [url]
        symbol = _clean_text(ticker, max_length=40).upper()
        if symbol and not screener_url and url.rstrip("/").endswith("/consolidated"):
            candidate_urls.append(f"https://www.screener.in/company/{symbol}/")

        snapshots = []
        for candidate_url in candidate_urls:
            try:
                response = requests.get(
                    candidate_url,
                    headers={
                        "User-Agent": (
                            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                            "AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/120.0.0.0 Safari/537.36"
                        )
                    },
                    timeout=20,
                )
                response.raise_for_status()
            except Exception as exc:
                logger.warning("Direct Screener fetch failed for %s: %s", candidate_url, exc)
                continue
            final_url = _normalize_screener_url(response.url)
            soup = BeautifulSoup(response.text or "", "lxml")
            requested = _extract_ticker_from_url(candidate_url)
            returned = _extract_ticker_from_url(final_url)
            ids = _exchange_ids(soup)
            if not final_url or (requested != returned and not (
                requested == ids.get("BSE") and returned == ids.get("NSE")
            )):
                logger.warning("Screener returned a different company page for %s", candidate_url)
                continue
            snapshots.append(self.parse_screener_html(
                response.text,
                url=response.url,
                fallback_ticker=ticker,
            ))

        if not snapshots:
            return {}
        return max(snapshots, key=lambda item: (_latest_snapshot_year(item), len(item.get("profit_loss") or [])))

    def parse_screener_html(
        self,
        html: str,
        *,
        url: str,
        fallback_ticker: str = "",
        endpoint_peers: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        soup = BeautifulSoup(html or "", "lxml")
        ratios = _extract_top_ratios(html)
        peers = endpoint_peers or _parse_screener_peers(soup)
        company_name = _extract_company_name(soup, fallback_ticker)
        ticker_value = _clean_text(_extract_ticker_from_url(url) or fallback_ticker, max_length=40).upper()
        exchange_ids = _exchange_ids(soup)
        sector = soup.select_one('#peers a[title="Broad Industry"]')
        industry = soup.select_one('#peers a[title="Industry"]')
        statement = soup.select_one("#profit-loss")
        heading = statement.get_text(" ", strip=True)[:120].lower() if statement else ""
        consolidated = url.rstrip("/").endswith("/consolidated")
        if "standalone figures" in heading or "consolidated figures" in heading:
            consolidated = "consolidated figures" in heading
        current_peer = _select_current_peer(peers, company_name=company_name, ticker=ticker_value)
        market_cap = (ratios.get("market cap") or {}).get("number")
        if market_cap is None:
            market_cap = current_peer.get("mar_cap_rs_cr")
        current_price = (ratios.get("current price") or {}).get("number")
        if current_price is None:
            current_price = current_peer.get("cmp_rs")
        stock_pe = (ratios.get("stock p/e") or {}).get("number")
        if stock_pe is None:
            stock_pe = current_peer.get("p_e")
        book_value = (ratios.get("book value") or {}).get("number")
        roe = (ratios.get("roe") or {}).get("number")
        roce = (ratios.get("roce") or {}).get("number")
        if roce is None:
            roce = current_peer.get("roce_percent")
        peers = [
            peer for peer in peers
            if peer != current_peer and _extract_ticker_from_url(peer.get("url")) not in exchange_ids.values()
        ]
        profit_loss = _parse_screener_section_table(soup, "profit-loss")
        balance_sheet = _parse_screener_section_table(soup, "balance-sheet")
        cash_flow = _parse_screener_section_table(soup, "cash-flow")
        quarterly = _parse_screener_section_table(soup, "quarters")
        ratios_table = _parse_screener_section_table(soup, "ratios")
        latest_pl = _latest_period_row(profit_loss)
        market_cap_num = _number_from_value(market_cap)
        sales_num = _number_from_value(latest_pl.get("sales"))
        ebitda_num = _number_from_value(latest_pl.get("operating_profit"))
        trading_comps = {
            "date": None,
            "company": company_name,
            "investor": None,
            "fy": latest_pl.get("fy"),
            "equity_value": market_cap_num,
            "ev": None,
            "sales": sales_num,
            "ev_sales": None,
            "ebitda": ebitda_num,
            "ev_ebitda": None,
            "source": "Screener direct",
        }
        return {
            "is_listed": bool(market_cap or profit_loss) and "(merged)" not in company_name.casefold(),
            "company_name": company_name,
            "registered_name": company_name,
            "statement_basis": "Consolidated" if consolidated else "Standalone",
            "ticker": ticker_value,
            "exchange": next((k for k, v in exchange_ids.items() if v == ticker_value), ""),
            "exchange_ids": exchange_ids,
            "sector": sector.get_text(strip=True) if sector else "",
            "industry": industry.get_text(strip=True) if industry else "",
            "screener_url": url,
            "url": url,
            "market_cap": market_cap,
            "current_price": current_price,
            "stock_pe": stock_pe,
            "book_value": book_value,
            "roe": roe,
            "roce": roce,
            "trading_comps": trading_comps,
            "profit_loss": profit_loss,
            "balance_sheet": balance_sheet,
            "cash_flow": cash_flow,
            "quarterly_financials": quarterly,
            "ratios": ratios_table,
            "peers": peers,
            "summary": f"Screener public-market profile parsed directly for {company_name}." if company_name else "",
            "sources": [{"title": "Screener", "url": url}],
            "raw_top_ratios": ratios,
        }

    def normalize_snapshot(self, payload: dict[str, Any], *, fallback_name: str, fallback_ticker: str = "", fallback_exchange: str = "") -> dict[str, Any]:
        sources = payload.get("sources") if isinstance(payload.get("sources"), list) else []
        profit_loss = payload.get("profit_loss") if isinstance(payload.get("profit_loss"), list) else []
        if not profit_loss:
            profit_loss = payload.get("annual_financials") if isinstance(payload.get("annual_financials"), list) else []
        balance_sheet = payload.get("balance_sheet") if isinstance(payload.get("balance_sheet"), list) else []
        cash_flow = payload.get("cash_flow") if isinstance(payload.get("cash_flow"), list) else []
        quarterly = payload.get("quarterly_financials") if isinstance(payload.get("quarterly_financials"), list) else []
        return {
            "is_listed": bool(payload.get("is_listed", True)),
            "name": _clean_text(payload.get("company_name") or payload.get("name") or fallback_name, max_length=200),
            "registered_name": _clean_text(payload.get("registered_name") or payload.get("company_name") or fallback_name, max_length=250),
            "ticker": _clean_text(payload.get("ticker") or fallback_ticker, max_length=40).upper(),
            "exchange": _normalize_exchange(payload.get("exchange") or fallback_exchange),
            "screener_url": _clean_text(payload.get("screener_url"), max_length=500),
            "website": _clean_text(payload.get("website"), max_length=500),
            "industry": _clean_text(payload.get("industry"), max_length=200),
            "sector": _clean_text(payload.get("sector"), max_length=200),
            "market_cap": _clean_text(payload.get("market_cap"), max_length=200),
            "summary": _clean_text(payload.get("summary"), max_length=1500),
            "profit_loss": [_normalize_profit_loss_row(row) for row in profit_loss if isinstance(row, dict)],
            "balance_sheet": [_normalize_balance_sheet_row(row) for row in balance_sheet if isinstance(row, dict)],
            "cash_flow": [_normalize_cash_flow_row(row) for row in cash_flow if isinstance(row, dict)],
            "quarterly_financials": [_normalize_profit_loss_row(row) for row in quarterly if isinstance(row, dict)],
            "snapshot": {
                "current_price": payload.get("current_price"),
                "stock_pe": payload.get("stock_pe"),
                "book_value": payload.get("book_value"),
                "roe": payload.get("roe"),
                "roce": payload.get("roce"),
                "trading_comps": _normalize_trading_comps(payload, company_name=_clean_text(payload.get("company_name") or fallback_name, max_length=200)),
                "peers": payload.get("peers") if isinstance(payload.get("peers"), list) else [],
                "ratios": payload.get("ratios") if isinstance(payload.get("ratios"), list) else [],
                "top_ratios": payload.get("raw_top_ratios") if isinstance(payload.get("raw_top_ratios"), dict) else {},
                "sources": sources,
            },
            "raw": payload,
        }

    def save_public_competitor(self, deal: Deal, competitor: dict[str, Any]) -> VentureIntelligenceCompanyProfile:
        name = _clean_text(competitor.get("name") or competitor.get("company_name"), max_length=200)
        if not name:
            raise ValueError("Missing public competitor name.")

        snapshot = self.normalize_snapshot(
            self.fetch_public_company_snapshot(
                name,
                ticker=competitor.get("ticker") or "",
                exchange=competitor.get("exchange") or "",
                screener_url=competitor.get("screener_url") or "",
            ),
            fallback_name=name,
            fallback_ticker=competitor.get("ticker") or "",
            fallback_exchange=competitor.get("exchange") or "",
        )
        if not snapshot["is_listed"]:
            raise ValueError("Screener/public-market research did not confirm this is a listed company.")

        return self.persist_snapshot(deal, competitor, snapshot)

    @transaction.atomic
    def persist_snapshot(self, deal, competitor, snapshot, *, expected_profile=None):
        """Write an identity-checked snapshot without doing network I/O under lock."""
        if not snapshot["is_listed"]:
            raise ValueError("Cannot store an unconfirmed public company.")
        if _company_match_key(deal.title) == _company_match_key(snapshot["name"]):
            raise ValueError("The target company cannot be saved as its own competitor.")
        cin = normalize_cin(competitor.get("cin"))
        lookup = {}
        if expected_profile is not None:
            locked = VentureIntelligenceCompanyProfile.objects.select_for_update().get(pk=expected_profile.pk)
            if locked.updated_at != expected_profile.updated_at or locked.data_source != "screener":
                raise ValueError("Profile changed during refresh.")
            _check_identity(snapshot["raw"], locked.name, locked.ticker or "")
            lookup["id"] = locked.pk
        elif cin:
            lookup["cin"] = cin
        elif snapshot["ticker"]:
            existing = VentureIntelligenceCompanyProfile.objects.filter(
                ticker__iexact=snapshot["ticker"],
                exchange__iexact=snapshot["exchange"] or "",
            ).first()
            if existing:
                lookup["id"] = existing.id
        if not lookup:
            existing = VentureIntelligenceCompanyProfile.objects.filter(name__iexact=snapshot["name"]).first()
            if existing:
                lookup["id"] = existing.id
        if lookup:
            existing = VentureIntelligenceCompanyProfile.objects.select_for_update().filter(**lookup).first()
            if existing and existing.ticker and existing.ticker.upper() not in {
                snapshot["ticker"], *snapshot["raw"].get("exchange_ids", {}).values()
            }:
                raise ValueError("Profile already belongs to a different ticker.")
            if existing and _company_match_key(existing.name) != _company_match_key(snapshot["name"]):
                _check_identity(snapshot["raw"], existing.name, existing.ticker or "")
        defaults = {
            "name": snapshot["name"],
            "registered_name": snapshot["registered_name"],
            **{field: snapshot[field] for field in ("website", "industry", "sector") if snapshot[field]},
            "listing_status": "Listed",
            "data_source": "screener",
            "company_type": "listed_public",
            "exchange": snapshot["exchange"] or None,
            "ticker": snapshot["ticker"] or None,
            "screener_url": snapshot["screener_url"] or None,
            "market_cap": snapshot["market_cap"] or None,
            "public_market_snapshot": snapshot["snapshot"],
            "business_description": snapshot["summary"] or None,
            "raw_profile_json": snapshot["raw"],
        }
        if lookup:
            profile, _created = VentureIntelligenceCompanyProfile.objects.update_or_create(
                **lookup,
                defaults=defaults,
            )
        else:
            profile = VentureIntelligenceCompanyProfile.objects.create(
                cin=cin or None,
                **defaults,
            )

        # Replace only rows previously owned by Screener. Another provider or
        # a reviewed internal snapshot can occupy the same period and basis.
        statements = VentureIntelligenceFinancialStatement.objects.filter(company_profile=profile)
        trading_comps = (snapshot.get("snapshot") or {}).get("trading_comps") or {}
        basis = snapshot["raw"].get("statement_basis") or (
            "Consolidated" if snapshot["screener_url"].rstrip("/").endswith("/consolidated") else "Standalone"
        )
        for statement_type, rows in (
            (VentureIntelligenceStatementType.PROFIT_LOSS, snapshot["profit_loss"]),
            (VentureIntelligenceStatementType.BALANCE_SHEET, snapshot["balance_sheet"]),
            (VentureIntelligenceStatementType.CASH_FLOW, snapshot["cash_flow"]),
            (VentureIntelligenceStatementType.SCREENER_QUARTERLY, snapshot["quarterly_financials"]),
        ):
            for row in rows:
                data = {**row, "source": row.get("source") or "Screener"}
                if statement_type == VentureIntelligenceStatementType.PROFIT_LOSS:
                    data = _apply_trading_comps_to_financial_row(row, trading_comps)
                fy = str(row.get("fy") or row.get("year") or row.get("quarter") or "N/A")[:20]
                period_rows = statements.filter(statement_type=statement_type, fy=fy)
                current = period_rows.filter(fin_type=basis).first()
                if current and current.data_source != "screener":
                    continue
                # Preserve periods that have rolled off the source tables.
                period_rows.filter(data_source="screener").exclude(fin_type=basis).delete()
                period_rows.update_or_create(
                    fin_type=basis,
                    defaults={"company_profile": profile, "statement_type": statement_type,
                              "fy": fy, "data": data, "data_source": "screener"},
                )

        VentureIntelligenceCompanyRelation.objects.get_or_create(
            deal=deal,
            company_profile=profile,
            defaults={
                "relation_type": VentureIntelligenceRelationType.COMPETITOR,
                "notes": competitor.get("notes") or "",
            },
        )
        return profile

    def index_profile_for_rag(self, profile: VentureIntelligenceCompanyProfile, *, deal: Deal | None = None) -> str:
        lines = [
            f"# Public Company Dossier: {profile.name}",
            f"- **Data Source**: Screener/public-market web research",
        ]
        if profile.ticker or profile.exchange:
            lines.append(f"- **Ticker / Exchange**: {profile.ticker or 'N/A'} / {profile.exchange or 'N/A'}")
        if profile.screener_url:
            lines.append(f"- **Screener URL**: {profile.screener_url}")
        if profile.market_cap:
            lines.append(f"- **Market Cap**: {profile.market_cap}")
        if profile.industry or profile.sector:
            lines.append(f"- **Industry/Sector**: {profile.industry or 'N/A'} / {profile.sector or 'N/A'}")
        if profile.business_description:
            lines.append(f"\n## Summary\n{profile.business_description}")
        snapshot = profile.public_market_snapshot or {}
        if snapshot:
            lines.append("\n## Public Market Snapshot")
            for key, value in snapshot.items():
                if key == "sources" or value in (None, "", []):
                    continue
                lines.append(f"- **{key.replace('_', ' ').title()}**: {value}")
            trading_comps = snapshot.get("trading_comps") if isinstance(snapshot, dict) else {}
            if isinstance(trading_comps, dict) and trading_comps:
                lines.append("\n## Trading Comps Row")
                for key in ("date", "company", "investor", "fy", "ev", "sales", "ev_sales", "ebitda", "ev_ebitda"):
                    value = trading_comps.get(key)
                    if value not in (None, "", []):
                        lines.append(f"- **{key.replace('_', ' ').title()}**: {value}")
        financials = profile.financial_statements.filter(
            statement_type__in=[
                VentureIntelligenceStatementType.PROFIT_LOSS,
                VentureIntelligenceStatementType.BALANCE_SHEET,
                VentureIntelligenceStatementType.CASH_FLOW,
                VentureIntelligenceStatementType.SCREENER_ANNUAL,
                VentureIntelligenceStatementType.SCREENER_QUARTERLY,
            ]
        )
        if financials.exists():
            lines.append("\n## Screener Financials")
            for fs in financials:
                lines.append(f"\n### {fs.get_statement_type_display()} ({fs.fy})")
                for key, value in fs.data.items():
                    if key in {"fy", "year", "quarter"}:
                        continue
                    lines.append(f"- **{key.replace('_', ' ').title()}**: {value}")
        sources = snapshot.get("sources") if isinstance(snapshot, dict) else []
        if isinstance(sources, list) and sources:
            lines.append("\n## Sources")
            for source in sources[:6]:
                if isinstance(source, dict):
                    lines.append(f"- {source.get('title') or 'Source'}: {source.get('url') or 'N/A'}")

        dossier = "\n".join(lines)
        EmbeddingService().chunk_and_embed(
            text=dossier,
            deal=deal,
            source_type='extracted_source',
            source_id=f"screener_{profile.id}",
            metadata={
                "company_name": profile.name,
                "ticker": profile.ticker,
                "exchange": profile.exchange,
                "data_source": "screener",
            },
            replace_existing=True,
        )
        return dossier
