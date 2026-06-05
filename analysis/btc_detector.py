from dataclasses import dataclass, field
from typing import List, Optional
import logging
import re
import time

from ..fetchers.btc_price import BTCPriceFetcher
from ..fetchers.polymarket import PolymarketClient, WeatherMarket, Outcome
from ..analysis.arb_detector import Opportunity, ScanResult

log = logging.getLogger(__name__)

BTC_KEYWORDS = [
    "bitcoin", "btc", "up/down", "up or down", "5-min", "5 min",
    "will btc", "will bitcoin",
]


class BTCMarketDetector:
    def __init__(
        self,
        polymarket_client: PolymarketClient,
        btc_price_fetcher: BTCPriceFetcher,
        min_expected_value: float = 0.03,
        max_position_size: float = 5.0,
        bankroll_usdc: float = 10.0,
    ):
        self.polymarket = polymarket_client
        self.btc_price = btc_price_fetcher
        self.min_ev = min_expected_value
        self.max_position_size = max_position_size
        self.bankroll_usdc = bankroll_usdc

    def scan(self) -> List[Opportunity]:
        all_markets = self.polymarket.list_markets(limit=200)
        btc_markets = [m for m in all_markets if self._is_btc_market(m.get("question", ""))]
        if not btc_markets:
            return []

        current_price = self.btc_price.get_current_price()
        if current_price is None:
            log.warning("BTC price unavailable, skipping BTC markets")
            return []

        opportunities = []
        for raw in btc_markets:
            opps = self._evaluate_btc_market(raw, current_price)
            opportunities.extend(opps)
        return opportunities

    def _is_btc_market(self, question: str) -> bool:
        q = question.lower()
        score = sum(1 for kw in BTC_KEYWORDS if kw in q)
        return score >= 2

    def _evaluate_btc_market(self, raw: dict, current_price: float) -> List[Opportunity]:
        opportunities = []
        question = raw.get("question", "")
        tokens = raw.get("tokens", [])
        if not tokens or len(tokens) < 2:
            return []

        outcomes = []
        for t in tokens:
            outcomes.append(Outcome(
                name=t.get("outcome", ""),
                price=float(t.get("price", 0)),
                outcome_id=t.get("token_id", ""),
            ))

        is_up_outcome = None
        for o in outcomes:
            name_lower = o.name.lower()
            if "up" in name_lower or "yes" in name_lower:
                is_up_outcome = o
            elif "down" in name_lower or "no" in name_lower:
                is_down_outcome_1 = o

        if not is_up_outcome:
            return []

        up_price = is_up_outcome.price
        if up_price <= 0.01 or up_price >= 0.99:
            return []

        naive_up_prob = 0.55 if current_price >= 0 else 0.45
        price_unchanged = 30000
        if "price_unchanged" in question.lower():
            price_unchanged = 30000
        start_price_match = re.search(r'(\d{4,6})', question)
        if start_price_match:
            try:
                start_price = float(start_price_match.group(1))
                price_change = (current_price - start_price) / start_price
                naive_up_prob = 0.5 + min(max(price_change * 5, -0.3), 0.3)
            except ValueError:
                pass

        naive_up_prob = min(max(naive_up_prob, 0.05), 0.95)

        ev = naive_up_prob * (1.0 - up_price) - (1.0 - naive_up_prob) * up_price
        if ev <= self.min_ev:
            return []

        price = up_price
        p = naive_up_prob
        b_odds = (1.0 - price) / max(price, 0.01)
        kelly = (p * (b_odds + 1.0) - 1.0) / max(b_odds, 0.01)
        kelly_frac = min(max(kelly, 0.0), 0.25)
        position = max(self.bankroll_usdc * kelly_frac, 2.0)
        position = min(position, self.max_position_size)

        market = WeatherMarket(
            market_id=raw.get("condition_id", ""),
            question=question,
            outcomes=outcomes,
            end_date=raw.get("end_date_iso", ""),
            volume_usdc=0,
            condition_id=raw.get("condition_id", ""),
            token_id=tokens[0].get("token_id", "") if tokens else "",
        )

        opportunities.append(Opportunity(
            market=market,
            outcome_name=is_up_outcome.name,
            model_probability=naive_up_prob,
            market_price=up_price,
            expected_value=round(ev, 4),
            position_size_usdc=round(position, 2),
            forecast=None,
            confidence="medium" if ev > 0.08 else "low",
        ))

        return opportunities
