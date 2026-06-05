from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple, Any
from datetime import datetime, timezone
import json
import logging
import re
import requests

log = logging.getLogger(__name__)


@dataclass
class Outcome:
    name: str
    price: float
    outcome_id: str = ""


@dataclass
class WeatherMarket:
    market_id: str
    question: str
    outcomes: List[Outcome]
    end_date: Optional[str] = None
    volume_usdc: float = 0.0
    condition_id: str = ""
    token_id: str = ""


@dataclass
class OrderBookLevel:
    price: float
    size: float


class PolymarketClient:
    WEATHER_KEYWORDS = [
        "temperature",
        "temp",
        "°c",
        "°f",
        "degrees",
        "weather",
        "high",
        "low",
        "celsius",
        "fahrenheit",
    ]

    def __init__(
        self,
        clob_url: str = "https://clob.polymarket.com",
        api_key: str = "",
        api_secret: str = "",
        passphrase: str = "",
    ):
        self.clob_url = clob_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": "polymarket-weather-bot/0.1",
                "Accept": "application/json",
            }
        )
        if api_key and api_secret and passphrase:
            self._authenticate(api_key, api_secret, passphrase)

    def _authenticate(self, api_key: str, api_secret: str, passphrase: str):
        timestamp = str(int(datetime.now(timezone.utc).timestamp() * 1000))
        msg = f"{timestamp}GET/markets"
        import hmac
        import hashlib
        signature = hmac.new(
            api_secret.encode(),
            msg.encode(),
            hashlib.sha256,
        ).hexdigest()
        self.session.headers.update({
            "POLY_API_KEY": api_key,
            "POLY_SIGNATURE": signature,
            "POLY_TIMESTAMP": timestamp,
            "POLY_PASSPHRASE": passphrase,
        })

    def list_markets(self, limit: int = 100, offset: int = 0) -> List[Dict[str, Any]]:
        try:
            resp = self.session.get(
                f"{self.clob_url}/markets",
                params={"limit": limit, "offset": offset},
                timeout=15,
            )
            resp.raise_for_status()
            data = resp.json()
            return data.get("data", [])
        except requests.RequestException as e:
            log.error("Failed to list markets: %s", e)
            return []
        except (ValueError, KeyError, TypeError) as e:
            log.error("Unexpected markets response format: %s", e)
            return []

    def discover_weather_markets(
        self, limit: int = 200
    ) -> List[WeatherMarket]:
        raw_markets = self.list_markets(limit=limit)
        weather_markets: List[WeatherMarket] = []

        for raw in raw_markets:
            question = raw.get("question", "")
            if not self._is_weather_related(question):
                continue

            tokens = raw.get("tokens", [])
            outcomes = []
            if isinstance(tokens, list) and tokens:
                for t in tokens:
                    price = float(t.get("price", 0))
                    outcomes.append(
                        Outcome(
                            name=t.get("outcome", ""),
                            price=price,
                            outcome_id=t.get("token_id", ""),
                        )
                    )
            else:
                continue

            end_date = raw.get("end_date_iso", "")
            market_id = raw.get("condition_id", raw.get("fpmm", ""))
            volume = float(raw.get("rewards", {}).get("volume", 0) or 0)

            market = WeatherMarket(
                market_id=market_id,
                question=question,
                outcomes=outcomes,
                end_date=end_date,
                volume_usdc=volume,
                condition_id=raw.get("condition_id", ""),
                token_id=tokens[0].get("token_id", "") if tokens else "",
            )
            weather_markets.append(market)

        return weather_markets

    def _is_weather_related(self, question: str) -> bool:
        q = question.lower()
        score = sum(1 for kw in self.WEATHER_KEYWORDS if kw in q)
        return score >= 2

    def get_order_book(
        self, market_id: str, side: str = "SELL"
    ) -> Optional[Tuple[List[OrderBookLevel], List[OrderBookLevel]]]:
        try:
            resp = self.session.get(
                f"{self.clob_url}/book",
                params={"market": market_id},
                timeout=10,
            )
            resp.raise_for_status()
            data = resp.json()
        except requests.RequestException as e:
            log.error("Failed to fetch order book for %s: %s", market_id, e)
            return None
        except ValueError:
            log.error("Invalid JSON in order book for %s", market_id)
            return None

        bids = [OrderBookLevel(level["price"], level["size"]) for level in data.get("bids", [])]
        asks = [OrderBookLevel(level["price"], level["size"]) for level in data.get("asks", [])]
        return bids, asks

    def get_mid_price(self, market_id: str) -> Optional[float]:
        book = self.get_order_book(market_id)
        if not book:
            return None
        bids, asks = book
        if not bids or not asks:
            return None
        return (bids[0].price + asks[0].price) / 2.0

    def get_outcome_prices(self, market_id: str) -> Optional[Dict[str, float]]:
        bids, asks = self.get_order_book(market_id) or ({}, {})
        if not (bids and asks):
            return None

        mid = (bids[0].price + asks[0].price) / 2.0
        return {"yes": mid, "no": round(1.0 - mid, 4)}

    def parse_temperature_bins(self, question: str) -> Optional[List[Tuple[float, float]]]:
        bins = []

        celsius_pattern = re.findall(r"(\d+)\s*[–\-]\s*(\d+)\s*°c", question.lower())
        for low, high in celsius_pattern:
            bins.append((float(low), float(high)))

        fahrenheit_pattern = re.findall(r"(\d+)\s*[–\-]\s*(\d+)\s*°f", question.lower())
        for low, high in fahrenheit_pattern:
            bins.append((float(low), float(high)))

        single_c = re.findall(r"(\d+)\s*°c", question.lower())
        single_f = re.findall(r"(\d+)\s*°f", question.lower())

        if not bins and single_c:
            temps = sorted(set(float(t) for t in single_c))
            for i in range(len(temps) - 1):
                bins.append((temps[i], temps[i + 1]))
            if bins:
                bins[-1] = (bins[-1][0], bins[-1][1])
        elif not bins and single_f:
            temps = sorted(set(float(t) for t in single_f))
            for i in range(len(temps) - 1):
                bins.append((temps[i], temps[i + 1]))

        return bins if bins else None

    def parse_target_date(self, question: str) -> Optional[str]:
        date_patterns = [
            r"(\d{4}-\d{2}-\d{2})",
            r"(\w+ \d{1,2},? \d{4})",
            r"(\d{1,2} \w+ \d{4})",
        ]
        for pattern in date_patterns:
            match = re.search(pattern, question)
            if match:
                try:
                    from dateutil import parser as dateparser
                    dt = dateparser.parse(match.group(1))
                    return dt.strftime("%Y-%m-%d")
                except (ImportError, ValueError):
                    return match.group(1)
        return None
