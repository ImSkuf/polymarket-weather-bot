from dataclasses import dataclass, field, asdict
from typing import Optional
import os
import json


_SECRET_FIELDS = {
    "polymarket_api_key",
    "polymarket_api_secret",
    "polymarket_passphrase",
    "wallet_private_key",
}


@dataclass
class Config:
    polymarket_api_key: str = ""
    polymarket_api_secret: str = ""
    polymarket_passphrase: str = ""

    polygon_rpc_url: str = "https://polygon-rpc.com"
    polymarket_clob_url: str = "https://clob.polymarket.com"

    wallet_private_key: str = ""
    wallet_address: str = ""

    max_position_size_usdc: float = 20.0
    bankroll_usdc: float = 500.0
    min_expected_value: float = 0.05
    max_concurrent_positions: int = 5
    daily_loss_limit_usdc: float = 50.0

    open_meteo_base: str = "https://api.open-meteo.com/v1"
    forecast_hours_ahead: int = 48
    confidence_std_dev: float = 2.0

    scan_interval_seconds: int = 300
    log_level: str = "INFO"

    data_dir: str = "data"
    paper_mode: bool = False
    paper_balance: float = 10.0
    dashboard_port: int = 8080
    dashboard_host: str = "127.0.0.1"

    @classmethod
    def from_env(cls) -> "Config":
        cfg = cls()
        cfg.polymarket_api_key = os.getenv("POLYMARKET_API_KEY", "")
        cfg.polymarket_api_secret = os.getenv("POLYMARKET_SECRET", "")
        cfg.polymarket_passphrase = os.getenv("POLYMARKET_PASSPHRASE", "")
        cfg.wallet_private_key = os.getenv("WALLET_PRIVATE_KEY", "")
        cfg.wallet_address = os.getenv("WALLET_ADDRESS", "")
        if max_pos := os.getenv("MAX_POSITION_SIZE"):
            cfg.max_position_size_usdc = float(max_pos)
        if min_ev := os.getenv("MIN_EXPECTED_VALUE"):
            cfg.min_expected_value = float(min_ev)
        if pb := os.getenv("PAPER_BALANCE"):
            cfg.paper_balance = float(pb)
        return cfg

    @classmethod
    def from_file(cls, path: str) -> "Config":
        with open(path) as f:
            data = json.load(f)
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})

    def save(self, path: str):
        data = asdict(self)
        for field_name in _SECRET_FIELDS:
            data[field_name] = ""
        with open(path, "w") as f:
            json.dump(data, f, indent=2, default=str)

    @property
    def is_trading_ready(self) -> bool:
        return bool(
            self.polymarket_api_key
            and self.wallet_private_key
            and self.wallet_address
        )
