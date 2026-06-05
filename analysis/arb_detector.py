from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
import logging
import re as _re

from ..fetchers.weather import TemperatureForecast, WeatherStation, WeatherFetcher
from ..fetchers.polymarket import WeatherMarket, Outcome, PolymarketClient

log = logging.getLogger(__name__)


@dataclass
class Opportunity:
    market: WeatherMarket
    outcome_name: str
    model_probability: float
    market_price: float
    expected_value: float
    position_size_usdc: float
    forecast: TemperatureForecast
    confidence: str

    @property
    def edge_pct(self) -> float:
        if self.market_price <= 0:
            return 0.0
        return (self.expected_value / self.market_price) * 100


@dataclass
class ScanResult:
    opportunities: List[Opportunity] = field(default_factory=list)
    weather_markets: List[WeatherMarket] = field(default_factory=list)
    total_scanned: int = 0
    total_weather_markets: int = 0
    duration_seconds: float = 0.0


class ArbitrageDetector:
    def __init__(
        self,
        weather_fetcher: WeatherFetcher,
        polymarket_client: PolymarketClient,
        min_expected_value: float = 0.05,
        max_position_size: float = 20.0,
        max_concurrent: int = 5,
        bankroll_usdc: float = 500.0,
    ):
        self.weather_fetcher = weather_fetcher
        self.polymarket = polymarket_client
        self.min_ev = min_expected_value
        self.max_position_size = max_position_size
        self.max_concurrent = max_concurrent
        self.bankroll_usdc = bankroll_usdc
        self.active_opportunities: List[Opportunity] = []

    def scan(self) -> ScanResult:
        import time
        start = time.time()

        result = ScanResult()
        all_markets = self.polymarket.list_markets(limit=200)
        result.total_scanned = len(all_markets)

        weather_markets = self.polymarket.discover_weather_markets(limit=200)
        result.weather_markets = weather_markets
        result.total_weather_markets = len(weather_markets)

        if not weather_markets:
            log.info("No weather markets found on Polymarket")
            result.duration_seconds = time.time() - start
            return result

        for market in weather_markets:
            station = self._match_station(market.question)
            if not station:
                log.debug("No station match for: %s", market.question)
                continue

            forecasts = self.weather_fetcher.fetch_forecast(station)
            if not forecasts:
                log.warning("No forecast data for station %s", station.name)
                continue

            target_hour = self._parse_target_hour(market.question, forecasts)
            if target_hour is None:
                log.debug("Could not determine target hour for: %s", market.question)
                continue

            matching_forecast = self._find_matching_forecast(
                forecasts, target_hour, market.question
            )
            if not matching_forecast:
                continue

            opportunities = self._evaluate_market(market, matching_forecast)
            result.opportunities.extend(opportunities)

            log.info(
                "Market '%s': %d opportunity(s) found",
                market.question[:60],
                len(opportunities),
            )

        self.active_opportunities = result.opportunities
        result.duration_seconds = time.time() - start
        return result

    def _match_station(self, question: str) -> Optional[WeatherStation]:
        from ..fetchers.weather import parse_market_question_for_station
        return parse_market_question_for_station(question)

    def _parse_target_hour(
        self, question: str, forecasts: List[TemperatureForecast]
    ) -> Optional[int]:
        hour_match = _re.search(r"at\s+(\d{1,2})(?::00)?\s*(?:am|pm)?", question.lower())
        if hour_match:
            return int(hour_match.group(1))

        date_match = _re.search(r"(\d{4}-\d{2}-\d{2})", question)
        if date_match:
            target_date = date_match.group(1)
            for f in forecasts:
                if f.target_date == target_date:
                    return f.forecast_hour

        if forecasts:
            return forecasts[0].forecast_hour
        return None

    def _find_matching_forecast(
        self,
        forecasts: List[TemperatureForecast],
        target_hour: int,
        question: str,
    ) -> Optional[TemperatureForecast]:
        date_match = _re.search(r"(\d{4}-\d{2}-\d{2})", question)
        target_date = date_match.group(1) if date_match else None

        candidates = [
            f
            for f in forecasts
            if f.forecast_hour == target_hour
            and (not target_date or f.target_date == target_date)
        ]

        return candidates[0] if candidates else None

    def _evaluate_market(
        self,
        market: WeatherMarket,
        forecast: TemperatureForecast,
    ) -> List[Opportunity]:
        opportunities: List[Opportunity] = []

        bins = self.polymarket.parse_temperature_bins(market.question)
        if not bins:
            return self._evaluate_simple_market(market, forecast)

        if len(bins) != len(market.outcomes):
            log.debug(
                "Bin count (%d) != outcome count (%d) for market %s",
                len(bins),
                len(market.outcomes),
                market.market_id,
            )
            return self._evaluate_simple_market(market, forecast)

        for outcome, (bin_low, bin_high) in zip(market.outcomes, bins):
            model_prob = self.weather_fetcher.probability_of_bin(
                forecast, bin_low, bin_high
            )
            market_price = outcome.price

            if market_price <= 0 or market_price >= 1:
                continue

            # EV = model_prob * выигрыш - (1-model_prob) * проигрыш на 1 USDC
            # выигрыш = 1 - market_price (чистая прибыль), проигрыш = market_price
            ev = (
                model_prob * (1.0 - market_price)
                - (1.0 - model_prob) * market_price
            )

            if ev > self.min_ev:
                price = market_price
                p = model_prob
                b_odds = (1.0 - price) / max(price, 0.01)
                kelly = (p * (b_odds + 1.0) - 1.0) / max(b_odds, 0.01)
                kelly_frac = min(max(kelly, 0.0), 0.25)
                position = max(self.bankroll_usdc * kelly_frac, 5.0)
                position = min(position, self.max_position_size)
                confidence = "high" if ev > 0.15 else "medium"

                opportunities.append(
                    Opportunity(
                        market=market,
                        outcome_name=outcome.name,
                        model_probability=model_prob,
                        market_price=market_price,
                        expected_value=round(ev, 4),
                        position_size_usdc=round(position, 2),
                        forecast=forecast,
                        confidence=confidence,
                    )
                )

        return opportunities

    def _evaluate_simple_market(
        self,
        market: WeatherMarket,
        forecast: TemperatureForecast,
    ) -> List[Opportunity]:
        opportunities = []
        base_prob = 0.5

        for outcome in market.outcomes:
            name = outcome.name.lower()
            market_price = outcome.price

            if "above" in name or "high" in name:
                model_prob = 1.0 - base_prob
            elif "below" in name or "low" in name:
                model_prob = base_prob
            else:
                model_prob = base_prob

            if market_price <= 0 or market_price >= 1:
                continue

            ev = (
                model_prob * (1.0 - market_price)
                - (1.0 - model_prob) * market_price
            )

            if ev > self.min_ev:
                price = market_price
                p = model_prob
                b_odds = (1.0 - price) / max(price, 0.01)
                kelly = (p * (b_odds + 1.0) - 1.0) / max(b_odds, 0.01)
                kelly_frac = min(max(kelly, 0.0), 0.25)
                position = max(self.bankroll_usdc * kelly_frac, 5.0)
                position = min(position, self.max_position_size)

                opportunities.append(
                    Opportunity(
                        market=market,
                        outcome_name=outcome.name,
                        model_probability=model_prob,
                        market_price=market_price,
                        expected_value=round(ev, 4),
                        position_size_usdc=round(position, 2),
                        forecast=forecast,
                        confidence="low",
                    )
                )

        return opportunities
