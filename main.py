#!/usr/bin/env python3
"""
Polymarket Weather Arbitrage Bot
Auto-discovers temperature markets on Polymarket, fetches NOAA/GFS forecasts,
and executes trades when model vs market price discrepancies exceed threshold.
"""

import argparse
import logging
import os
import sys
import time
from datetime import datetime, timezone
from typing import List, Optional

from rich.console import Console
from rich.table import Table
from rich.live import Live
from rich.layout import Layout
from rich.panel import Panel

from .config import Config
from .fetchers.weather import WeatherFetcher
from .fetchers.polymarket import PolymarketClient
from .fetchers.btc_price import BTCPriceFetcher
from .analysis.arb_detector import ArbitrageDetector, Opportunity, ScanResult
from .analysis.btc_detector import BTCMarketDetector
from .executor.trader import Trader
from .executor.paper import PaperWallet
from .dashboard import start_dashboard

console = Console()
log = logging.getLogger("pm_weather_bot")


def setup_logging(level: str = "INFO"):
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s | %(name)-16s | %(levelname)-6s | %(message)s",
        datefmt="%H:%M:%S",
    )


def format_opportunity_table(opportunities: List[Opportunity]) -> Table:
    table = Table(title="Weather Arbitrage Opportunities", border_style="cyan")
    table.add_column("Market", style="white", max_width=40)
    table.add_column("Outcome", style="yellow")
    table.add_column("Model Prob", justify="right", style="green")
    table.add_column("Market Price", justify="right", style="red")
    table.add_column("EV", justify="right", style="bold")
    table.add_column("Edge %", justify="right", style="bold")
    table.add_column("Size (USDC)", justify="right", style="blue")
    table.add_column("Confidence", style="magenta")

    for opp in sorted(opportunities, key=lambda o: o.expected_value, reverse=True):
        ev_color = "green" if opp.expected_value > 0 else "red"
        table.add_row(
            opp.market.question[:40],
            opp.outcome_name[:20],
            f"{opp.model_probability:.1%}",
            f"{opp.market_price:.4f}",
            f"[{ev_color}]{opp.expected_value:+.4f}[/]",
            f"[{ev_color}]{opp.edge_pct:+.1f}%[/]",
            f"{opp.position_size_usdc:.2f}",
            opp.confidence,
        )
    return table


def format_market_table(markets) -> Table:
    table = Table(title="Active Weather Markets", border_style="dim")
    table.add_column("ID", style="dim", no_wrap=True, max_width=12)
    table.add_column("Question", style="white", max_width=50)
    table.add_column("Outcomes", justify="right")
    table.add_column("Volume", justify="right", style="blue")

    for m in markets:
        prices = ", ".join(f"{o.name}={o.price:.3f}" for o in m.outcomes[:3])
        table.add_row(
            m.market_id[:12],
            m.question[:50],
            prices,
            f"${m.volume_usdc:,.0f}" if m.volume_usdc else "-",
        )
    return table


def format_report(result: ScanResult, trader_summary: Optional[str] = None) -> Layout:
    layout = Layout()
    layout.split_column(
        Layout(name="header", size=3),
        Layout(name="body"),
        Layout(name="footer", size=5),
    )

    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    layout["header"].update(
        Panel(
            f"Scan: {result.total_scanned} total markets, "
            f"{result.total_weather_markets} weather, "
            f"{len(result.opportunities)} opportunities "
            f"| {result.duration_seconds:.1f}s | {timestamp}",
            style="bold white on black",
        )
    )

    if result.opportunities:
        layout["body"].update(format_opportunity_table(result.opportunities))
    else:
        layout["body"].update(Panel("No opportunities found", style="dim"))

    if trader_summary:
        layout["footer"].update(Panel(trader_summary, style="dim"))
    else:
        layout["footer"].update(Panel("Trader: DRY-RUN mode — configure POLYMARKET_API_KEY to trade live", style="yellow"))

    return layout


def run_scan(config: Config, scan_once: bool = False, paper_wallet: Optional[PaperWallet] = None):
    weather = WeatherFetcher(base_url=config.open_meteo_base)
    btc_price = BTCPriceFetcher()
    polymarket = PolymarketClient(
        clob_url=config.polymarket_clob_url,
        api_key=config.polymarket_api_key,
        api_secret=config.polymarket_api_secret,
        passphrase=config.polymarket_passphrase,
    )
    weather_detector = ArbitrageDetector(
        weather_fetcher=weather,
        polymarket_client=polymarket,
        min_expected_value=config.min_expected_value,
        max_position_size=config.max_position_size_usdc,
        max_concurrent=config.max_concurrent_positions,
        bankroll_usdc=config.bankroll_usdc,
    )
    btc_detector = BTCMarketDetector(
        polymarket_client=polymarket,
        btc_price_fetcher=btc_price,
        min_expected_value=0.03,
        max_position_size=min(config.max_position_size_usdc, 5.0),
        bankroll_usdc=config.bankroll_usdc,
    )
    trader = Trader(config)

    iteration = 0
    while True:
        iteration += 1
        console.clear()
        console.print(f"[bold cyan]Polymarket Arbitrage Bot — Iteration {iteration}[/]")

        if paper_wallet:
            console.print(f"[dim]Paper wallet: ${paper_wallet.balance:.2f} | "
                          f"PnL: {paper_wallet.total_pnl:+.2f} | "
                          f"Positions: {paper_wallet.open_count}[/]")

        all_opportunities = []

        weather_result = weather_detector.scan()
        if weather_result.opportunities:
            all_opportunities.extend(weather_result.opportunities)

        btc_opps = btc_detector.scan()
        if btc_opps:
            console.print(f"[yellow]Found {len(btc_opps)} BTC 5-min opportunities[/]")
            all_opportunities.extend(btc_opps)

        if weather_result.weather_markets and not all_opportunities:
            console.print(format_market_table(weather_result.weather_markets[:10]))
            console.print()

        if all_opportunities:
            console.print(format_opportunity_table(all_opportunities))
            console.print()

            if paper_wallet:
                bought = 0
                for opp in all_opportunities:
                    if paper_wallet.buy(opp):
                        bought += 1
                        console.print(f"[green]Paper bought: {opp.outcome_name} @ {opp.market_price} | size=${opp.position_size_usdc:.2f}[/]")
                console.print(f"[green]Paper bought {bought}/{len(all_opportunities)} positions[/]")
            else:
                trade_results = trader.execute_batch(all_opportunities)
                successful = sum(1 for t in trade_results if t.success)
                console.print(f"[green]Executed {successful}/{len(trade_results)} trades[/]")
        else:
            console.print(Panel("No opportunities found. Waiting for markets...", style="dim"))

        if paper_wallet:
            mode = "PAPER"
        elif config.is_trading_ready:
            mode = "LIVE"
        else:
            mode = "DRY-RUN"

        console.print(f"[dim]Mode: {mode} | Interval: {config.scan_interval_seconds}s | Ctrl+C to exit[/]")

        if scan_once:
            break

        try:
            time.sleep(config.scan_interval_seconds)
        except KeyboardInterrupt:
            console.print("\n[yellow]Shutting down...[/]")
            break

    if paper_wallet:
        wallet = paper_wallet.to_dict()
        console.print(f"[bold]Paper Wallet Summary[/]")
        console.print(f"  Balance: ${wallet['balance']:.2f}")
        console.print(f"  Equity: ${wallet['total_equity']:.2f}")
        console.print(f"  PnL: ${wallet['total_pnl']:+.2f}")
        console.print(f"  Trades: {wallet['trade_count']} (Wins: {wallet['win_count']}, Win rate: {wallet['win_rate']}%)")
    else:
        console.print(trader.get_summary())


def main():
    parser = argparse.ArgumentParser(
        description="Polymarket Weather Arbitrage Bot",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s --scan-once
  %(prog)s --interval 600
  %(prog)s --min-ev 0.10 --max-size 50
  %(prog)s --config config.json
        """,
    )
    parser.add_argument("--config", help="Path to JSON config file")
    parser.add_argument("--scan-once", action="store_true", help="Scan once and exit")
    parser.add_argument("--interval", type=int, default=None, help="Scan interval in seconds")
    parser.add_argument("--min-ev", type=float, default=None, help="Minimum expected value threshold")
    parser.add_argument("--max-size", type=float, default=None, help="Max position size in USDC")
    parser.add_argument("--daily-limit", type=float, default=None, help="Daily loss limit in USDC")
    parser.add_argument("--log-level", choices=["DEBUG", "INFO", "WARNING", "ERROR"], default="INFO")
    parser.add_argument("--export-config", help="Export default config to path")
    parser.add_argument("--live", action="store_true", help="Enable live trading (requires API key + wallet)")
    parser.add_argument("--paper", action="store_true", help="Paper trading mode with virtual wallet")
    parser.add_argument("--dashboard", action="store_true", help="Start web dashboard")
    parser.add_argument("--dashboard-port", type=int, default=8080, help="Dashboard port (default: 8080)")
    parser.add_argument("--paper-balance", type=float, default=10.0, help="Paper wallet initial balance (default: 10)")

    args = parser.parse_args()

    if args.export_config:
        Config().save(args.export_config)
        console.print(f"[green]Default config saved to {args.export_config}[/]")
        return

    setup_logging(args.log_level)

    config = Config.from_env()
    if args.config:
        config = Config.from_file(args.config)
        config_overrides = Config.from_env()
        for key in config.__dataclass_fields__:
            env_val = getattr(config_overrides, key, None)
            if env_val:
                setattr(config, key, env_val)

    if args.interval:
        config.scan_interval_seconds = args.interval
    if args.min_ev is not None:
        config.min_expected_value = args.min_ev
    if args.max_size is not None:
        config.max_position_size_usdc = args.max_size
    if args.daily_limit is not None:
        config.daily_loss_limit_usdc = args.daily_limit

    if not args.live:
        config.polymarket_api_key = ""
        config.polymarket_api_secret = ""
        config.polymarket_passphrase = ""
        config.wallet_private_key = ""

    config.paper_mode = args.paper
    config.paper_balance = args.paper_balance
    config.dashboard_port = args.dashboard_port

    paper_wallet = PaperWallet(initial_balance=config.paper_balance) if args.paper else None

    is_live = bool(args.live and config.is_trading_ready)
    mode_str = "LIVE" if is_live else "PAPER" if args.paper else "DRY-RUN"

    if args.dashboard and paper_wallet:
        start_dashboard(paper_wallet, host=config.dashboard_host, port=config.dashboard_port)
        console.print(f"[green]Dashboard: http://{config.dashboard_host}:{config.dashboard_port}[/]")

    console.print("[bold cyan]Polymarket Weather Arbitrage Bot[/]")
    console.print(f"Config: interval={config.scan_interval_seconds}s, "
                  f"min_ev={config.min_expected_value}, "
                  f"max_size={config.max_position_size_usdc} USDC, "
                  f"daily_limit={config.daily_loss_limit_usdc} USDC")
    if args.paper:
        console.print(f"Paper wallet: ${paper_wallet.balance:.2f}")
    console.print(f"Mode: {mode_str}")
    console.print()

    try:
        run_scan(config, scan_once=args.scan_once, paper_wallet=paper_wallet)
    except KeyboardInterrupt:
        console.print("\n[yellow]Bot stopped by user[/]")
    except Exception as e:
        log.exception("Fatal error: %s", e)
        sys.exit(1)


if __name__ == "__main__":
    main()
