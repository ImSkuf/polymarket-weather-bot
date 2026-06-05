from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional
from datetime import datetime, timezone
import json
import logging
import os

from ..config import Config
from ..analysis.arb_detector import Opportunity

log = logging.getLogger(__name__)


@dataclass
class PaperPosition:
    market_id: str
    outcome: str
    question: str
    size_usdc: float
    entry_price: float
    current_price: float
    entry_time: str
    pnl_unrealized: float = 0.0


@dataclass
class PaperTradeLog:
    market_id: str
    outcome: str
    question: str
    size_usdc: float
    entry_price: float
    exit_price: float
    pnl: float
    entry_time: str
    exit_time: str


class PaperWallet:
    def __init__(self, initial_balance: float = 10.0, state_path: str = ""):
        self.initial_balance = initial_balance
        self.balance = initial_balance
        self.positions: Dict[str, PaperPosition] = {}
        self.history: List[PaperTradeLog] = []
        self.state_path = state_path or os.path.join(
            os.path.dirname(os.path.dirname(__file__)), "data", "paper_wallet.json"
        )
        self._load()

    def _key(self, market_id: str, outcome: str) -> str:
        return f"{market_id}::{outcome}"

    def _load(self):
        try:
            if os.path.exists(self.state_path):
                with open(self.state_path) as f:
                    data = json.load(f)
                self.balance = data.get("balance", self.initial_balance)
                self.initial_balance = data.get("initial_balance", self.initial_balance)
                raw_positions = data.get("positions", {})
                self.positions = {}
                for k, v in raw_positions.items():
                    self.positions[k] = PaperPosition(**v)
                self.history = [PaperTradeLog(**t) for t in data.get("history", [])]
        except (json.JSONDecodeError, OSError, KeyError) as e:
            log.warning("Failed to load paper wallet: %s — starting fresh", e)
            self.balance = self.initial_balance
            self.positions = {}
            self.history = []

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
            data = {
                "balance": self.balance,
                "initial_balance": self.initial_balance,
                "positions": {k: asdict(v) for k, v in self.positions.items()},
                "history": [asdict(t) for t in self.history],
            }
            with open(self.state_path, "w") as f:
                json.dump(data, f, indent=2)
        except OSError as e:
            log.warning("Failed to save paper wallet: %s", e)

    def buy(self, opportunity: Opportunity) -> bool:
        k = self._key(opportunity.market.market_id, opportunity.outcome_name)
        if k in self.positions:
            log.info("Paper: position %s already open", k[:30])
            return False

        cost = opportunity.position_size_usdc
        if cost > self.balance:
            log.warning("Paper: insufficient balance %.2f < %.2f", self.balance, cost)
            return False

        self.balance -= cost
        self.positions[k] = PaperPosition(
            market_id=opportunity.market.market_id,
            outcome=opportunity.outcome_name,
            question=opportunity.market.question[:60],
            size_usdc=cost,
            entry_price=opportunity.market_price,
            current_price=opportunity.market_price,
            entry_time=datetime.now(timezone.utc).isoformat(),
            pnl_unrealized=0.0,
        )
        self._save()
        log.info("Paper: bought %s for %.2f USDC", opportunity.outcome_name, cost)
        return True

    def update_prices(self, current_prices: Dict[str, float]):
        for k, pos in self.positions.items():
            mid = current_prices.get(pos.market_id)
            if mid is not None:
                pos.current_price = mid
                pos.pnl_unrealized = pos.size_usdc * (mid - pos.entry_price) / max(pos.entry_price, 0.0001)
        self._save()

    def close_position(self, market_id: str, outcome: str, exit_price: float):
        k = self._key(market_id, outcome)
        pos = self.positions.pop(k, None)
        if not pos:
            return

        pnl = pos.size_usdc * (exit_price - pos.entry_price) / max(pos.entry_price, 0.0001)
        self.balance += pos.size_usdc + pnl

        self.history.append(PaperTradeLog(
            market_id=pos.market_id,
            outcome=pos.outcome,
            question=pos.question,
            size_usdc=pos.size_usdc,
            entry_price=pos.entry_price,
            exit_price=exit_price,
            pnl=pnl,
            entry_time=pos.entry_time,
            exit_time=datetime.now(timezone.utc).isoformat(),
        ))
        self._save()
        log.info("Paper: closed %s PnL=%.2f", outcome, pnl)

    @property
    def total_equity(self) -> float:
        pos_value = sum(p.size_usdc for p in self.positions.values())
        return self.balance + pos_value

    @property
    def total_pnl(self) -> float:
        return self.total_equity - self.initial_balance

    @property
    def open_count(self) -> int:
        return len(self.positions)

    @property
    def trade_count(self) -> int:
        return len(self.history)

    @property
    def win_count(self) -> int:
        return sum(1 for t in self.history if t.pnl > 0)

    def to_dict(self) -> dict:
        return {
            "balance": round(self.balance, 2),
            "initial_balance": self.initial_balance,
            "total_equity": round(self.total_equity, 2),
            "total_pnl": round(self.total_pnl, 2),
            "open_count": self.open_count,
            "trade_count": self.trade_count,
            "win_count": self.win_count,
            "win_rate": round(self.win_count / max(self.trade_count, 1) * 100, 1),
            "positions": [asdict(p) for p in self.positions.values()],
            "history": [asdict(t) for t in self.history[-50:]],
        }

    def __bool__(self):
        return True
