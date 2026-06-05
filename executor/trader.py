from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple
from datetime import datetime, timezone, timedelta
import json
import logging
import os
import time

from ..config import Config
from ..analysis.arb_detector import Opportunity

log = logging.getLogger(__name__)

POSITION_TTL_HOURS = 24
STATE_FILE = os.path.join(os.path.dirname(__file__), "state.json")


@dataclass
class TradeResult:
    opportunity: Opportunity
    success: bool
    tx_hash: Optional[str] = None
    order_id: Optional[str] = None
    filled_size: float = 0.0
    avg_price: float = 0.0
    error: Optional[str] = None
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass
class TradeLog:
    trades: List[TradeResult] = field(default_factory=list)
    total_pnl: float = 0.0
    total_trades: int = 0
    winning_trades: int = 0
    losing_trades: int = 0


class PositionState:
    def __init__(self, path: str = STATE_FILE):
        self.path = path
        self._positions: Dict[str, str] = {}
        self._load()

    def _load(self):
        try:
            if os.path.exists(self.path):
                with open(self.path) as f:
                    data = json.load(f)
                now = datetime.now(timezone.utc)
                cutoff = now - timedelta(hours=POSITION_TTL_HOURS)
                self._positions = {}
                for market_id, ts_str in data.items():
                    ts = datetime.fromisoformat(ts_str)
                    if ts > cutoff:
                        self._positions[market_id] = ts_str
                self._save()
        except (json.JSONDecodeError, OSError, ValueError) as e:
            log.warning("Failed to load state.json: %s — starting fresh", e)
            self._positions = {}

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            with open(self.path, "w") as f:
                json.dump(self._positions, f, indent=2)
        except OSError as e:
            log.warning("Failed to save state.json: %s", e)

    def _key(self, market_id: str, outcome_name: str) -> str:
        return f"{market_id}::{outcome_name}"

    def is_open(self, market_id: str, outcome_name: str) -> bool:
        return self._key(market_id, outcome_name) in self._positions

    def open_positions(self) -> Set[str]:
        return set(self._positions.keys())

    def add(self, market_id: str, outcome_name: str):
        k = self._key(market_id, outcome_name)
        self._positions[k] = datetime.now(timezone.utc).isoformat()
        self._save()

    def remove(self, market_id: str, outcome_name: str):
        k = self._key(market_id, outcome_name)
        self._positions.pop(k, None)
        self._save()


class Trader:
    def __init__(self, config: Config):
        self.config = config
        self.trade_log = TradeLog()
        self.daily_pnl: float = 0.0
        self._last_reset_date: str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        self.session_start = time.time()
        self.position_state = PositionState()

        if config.is_trading_ready:
            log.info(
                "Trader initialized: wallet=%s, max_pos=%s USDC",
                config.wallet_address[:8],
                config.max_position_size_usdc,
            )
        else:
            log.warning("Trader in DRY-RUN mode — no API key or wallet configured")

    def execute(self, opportunity: Opportunity) -> TradeResult:
        if not self.config.is_trading_ready:
            return self._dry_run_execute(opportunity)

        return self._live_execute(opportunity)

    def execute_batch(self, opportunities: List[Opportunity]) -> List[TradeResult]:
        results = []
        for opp in opportunities:
            market_id = opp.market.market_id
            outcome_name = opp.outcome_name
            if self.position_state.is_open(market_id, outcome_name):
                log.info("Skipping %s/%s: position already open",
                         market_id[:12], outcome_name[:20])
                continue
            if self._would_exceed_daily_limit(opp):
                log.warning("Skipping %s: would exceed daily loss limit", outcome_name)
                continue
            result = self.execute(opp)
            self.trade_log.trades.append(result)
            results.append(result)
            if result.success and self.config.is_trading_ready:
                self.position_state.add(market_id, outcome_name)
                self.daily_pnl += result.filled_size * result.opportunity.expected_value
                if result.opportunity.expected_value > 0:
                    self.trade_log.winning_trades += 1
                else:
                    self.trade_log.losing_trades += 1
            time.sleep(1)
        self.trade_log.total_trades = len(self.trade_log.trades)
        return results

    def _dry_run_execute(self, opportunity: Opportunity) -> TradeResult:
        log.info(
            "[DRY-RUN] Would place order: %s @ %.4f | EV=%.4f | size=%.2f USDC",
            opportunity.outcome_name,
            opportunity.market_price,
            opportunity.expected_value,
            opportunity.position_size_usdc,
        )
        return TradeResult(
            opportunity=opportunity,
            success=True,
            order_id="dry-run-simulated",
            filled_size=opportunity.position_size_usdc,
            avg_price=opportunity.market_price,
        )

    def _live_execute(self, opportunity: Opportunity) -> TradeResult:
        try:
            order_data = self._build_order(opportunity)
            result = self._submit_order(order_data, opportunity)
            return result
        except Exception as e:
            log.error("Live execution failed: %s", e)
            return TradeResult(
                opportunity=opportunity,
                success=False,
                error=str(e),
            )

    def _build_order(self, opportunity: Opportunity) -> Dict:
        tick_size = 0.0001
        price = round(opportunity.market_price, 4)
        size = round(opportunity.position_size_usdc / price, 2) if price > 0 else 0

        return {
            "market": opportunity.market.market_id,
            "side": "BUY",
            "price": str(price),
            "size": str(size),
            "outcome": opportunity.outcome_name,
            "type": "LIMIT",
            "time_in_force": "GOOD_TIL_CANCELLED",
        }

    def _submit_order(self, order_data: Dict, opportunity: Opportunity) -> TradeResult:
        try:
            import requests

            resp = requests.post(
                f"{self.config.polymarket_clob_url}/order",
                json=order_data,
                headers={
                    "POLY_API_KEY": self.config.polymarket_api_key,
                    "Content-Type": "application/json",
                },
                timeout=15,
            )
            result = resp.json()
            if resp.status_code in (200, 201):
                log.info("Order placed: %s", result.get("id", "unknown"))
                return TradeResult(
                    opportunity=opportunity,
                    success=True,
                    order_id=result.get("id"),
                    filled_size=float(order_data.get("size", 0)),
                    avg_price=float(order_data.get("price", 0)),
                )
            else:
                log.error("Order rejected: %s", result.get("error", resp.text))
                return TradeResult(
                    opportunity=opportunity,
                    success=False,
                    error=result.get("error", "Unknown error"),
                )
        except Exception as e:
            log.error("Order submission failed: %s", e)
            return TradeResult(
                opportunity=opportunity,
                success=False,
                error=str(e),
            )

    def _would_exceed_daily_limit(self, opportunity: Opportunity) -> bool:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if today != self._last_reset_date:
            self.daily_pnl = 0.0
            self._last_reset_date = today

        potential_loss = opportunity.position_size_usdc
        return (self.daily_pnl - potential_loss) < -self.config.daily_loss_limit_usdc

    def get_summary(self) -> str:
        lines = [
            "=" * 50,
            "TRADER SUMMARY",
            "=" * 50,
            f"Mode: {'LIVE' if self.config.is_trading_ready else 'DRY-RUN'}",
            f"Total trades: {self.trade_log.total_trades}",
            f"Winning: {self.trade_log.winning_trades}",
            f"Losing: {self.trade_log.losing_trades}",
            f"Daily P&L: {self.daily_pnl:+.2f} USDC",
            f"Session duration: {self._session_duration():.0f}s",
            "-" * 50,
        ]
        return "\n".join(lines)

    def _session_duration(self) -> float:
        return time.time() - self.session_start
