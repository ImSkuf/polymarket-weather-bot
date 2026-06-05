from dataclasses import dataclass
from typing import Optional, List
import logging
import re
import requests

log = logging.getLogger(__name__)

COINGECKO_URL = "https://api.coingecko.com/api/v3/simple/price?ids=bitcoin&vs_currencies=usd"
COINGECKO_HISTORY = "https://api.coingecko.com/api/v3/coins/bitcoin/history"


@dataclass
class BTCPriceSnapshot:
    price: float
    timestamp: float


class BTCPriceFetcher:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "polymarket-weather-bot/0.1"})
        self._cache: Optional[BTCPriceSnapshot] = None

    def get_current_price(self) -> Optional[float]:
        try:
            resp = self.session.get(COINGECKO_URL, timeout=10)
            resp.raise_for_status()
            data = resp.json()
            price = float(data["bitcoin"]["usd"])
            import time
            self._cache = BTCPriceSnapshot(price, time.time())
            return price
        except Exception as e:
            log.warning("CoinGecko price fetch failed: %s", e)
            if self._cache:
                return self._cache.price
            return None
