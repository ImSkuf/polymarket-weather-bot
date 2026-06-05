import json
import logging
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
from typing import Optional

from ..executor.paper import PaperWallet

log = logging.getLogger(__name__)

DASHBOARD_HTML = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Polymarket Weather Bot — Dashboard</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4"></script>
<style>
*{margin:0;padding:0;box-sizing:border-box}
body{font-family:system-ui,-apple-system,sans-serif;background:#0d1117;color:#c9d1d9;padding:20px}
h1{font-size:1.5rem;margin-bottom:20px;color:#58a6ff}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin-bottom:24px}
.card{background:#161b22;border:1px solid #30363d;border-radius:8px;padding:16px}
.card .label{font-size:0.75rem;color:#8b949e;text-transform:uppercase}
.card .value{font-size:1.6rem;font-weight:600;margin-top:4px;font-variant-numeric:tabular-nums}
.card .value.green{color:#3fb950}
.card .value.red{color:#f85149}
.card .value.blue{color:#58a6ff}
.card .value.white{color:#c9d1d9}
h2{font-size:1.1rem;margin:20px 0 12px;color:#58a6ff}
table{width:100%;border-collapse:collapse;font-size:0.85rem}
th{text-align:left;padding:8px 10px;border-bottom:2px solid #30363d;color:#8b949e;text-transform:uppercase;font-size:0.7rem}
td{padding:8px 10px;border-bottom:1px solid #21262d}
td.green{color:#3fb950}
td.red{color:#f85149}
td.dim{color:#8b949e}
.empty{text-align:center;padding:30px;color:#8b949e;font-style:italic}
#chart-container{background:#161b22;border:1px solid #30363d;border-radius:8px;padding:16px;margin-bottom:20px;height:200px}
.badge{display:inline-block;padding:2px 8px;border-radius:4px;font-size:0.7rem;font-weight:600}
.badge.open{background:#1f6feb22;color:#58a6ff;border:1px solid #1f6feb44}
.badge.closed{background:#3fb95022;color:#3fb950;border:1px solid #3fb95044}
</style>
</head>
<body>
<h1>&#9881; Polymarket Weather Bot — Dashboard</h1>

<div class="stats">
  <div class="card"><div class="label">Balance</div><div class="value blue" id="balance">--</div></div>
  <div class="card"><div class="label">Equity</div><div class="value white" id="equity">--</div></div>
  <div class="card"><div class="label">Total P&amp;L</div><div class="value" id="pnl">--</div></div>
  <div class="card"><div class="label">Open Positions</div><div class="value blue" id="open-pos">--</div></div>
  <div class="card"><div class="label">Win Rate</div><div class="value white" id="winrate">--</div></div>
  <div class="card"><div class="label">Trades</div><div class="value white" id="trades">--</div></div>
</div>

<div id="chart-container"><canvas id="pnlChart"></canvas></div>

<h2>Open Positions</h2>
<table><thead><tr>
  <th>Market</th><th>Outcome</th><th>Size</th><th>Entry</th><th>Current</th><th>PnL</th>
</tr></thead><tbody id="positions-body">
  <tr><td class="empty" colspan="6">No open positions</td></tr>
</tbody></table>

<h2>Trade History</h2>
<table><thead><tr>
  <th>Market</th><th>Outcome</th><th>Size</th><th>Entry</th><th>Exit</th><th>PnL</th><th>Status</th>
</tr></thead><tbody id="history-body">
  <tr><td class="empty" colspan="7">No trades yet</td></tr>
</tbody></table>

<p style="margin-top:24px;font-size:0.75rem;color:#484f58;text-align:center">
  Auto-refresh every 10s &middot; Polymarket Weather Bot &middot; Paper Trading
</p>

<script>
let chart = null;
function initChart(labels, data) {
  const ctx = document.getElementById('pnlChart').getContext('2d');
  if (chart) { chart.destroy(); }
  chart = new Chart(ctx, {
    type: 'line',
    data: {
      labels: labels,
      datasets: [{
        label: 'PnL (USDC)',
        data: data,
        borderColor: '#3fb950',
        backgroundColor: '#3fb95022',
        fill: true,
        tension: 0.3,
        pointRadius: 3,
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { display: false } },
      scales: {
        x: { ticks: { color: '#8b949e', maxTicksLimit: 8 }, grid: { color: '#21262d' } },
        y: { ticks: { color: '#8b949e' }, grid: { color: '#21262d' } }
      }
    }
  });
}

async function refresh() {
  try {
    const resp = await fetch('/api/portfolio');
    const data = await resp.json();

    document.getElementById('balance').textContent = '$' + data.balance.toFixed(2);
    document.getElementById('equity').textContent = '$' + data.total_equity.toFixed(2);
    document.getElementById('open-pos').textContent = data.open_count;
    document.getElementById('winrate').textContent = data.win_rate + '%';
    document.getElementById('trades').textContent = data.trade_count;

    const pnlEl = document.getElementById('pnl');
    pnlEl.textContent = (data.total_pnl >= 0 ? '+' : '') + data.total_pnl.toFixed(2) + ' USDC';
    pnlEl.className = 'value ' + (data.total_pnl >= 0 ? 'green' : 'red');

    const posBody = document.getElementById('positions-body');
    if (data.positions.length === 0) {
      posBody.innerHTML = '<tr><td class="empty" colspan="6">No open positions</td></tr>';
    } else {
      posBody.innerHTML = data.positions.map(p => {
        const pnl = p.pnl_unrealized;
        const cls = pnl >= 0 ? 'green' : 'red';
        return `<tr><td>${p.question.slice(0,30)}</td><td>${p.outcome}</td>
          <td>$${p.size_usdc.toFixed(2)}</td><td>${p.entry_price.toFixed(4)}</td>
          <td>${p.current_price.toFixed(4)}</td><td class="${cls}">${pnl >= 0 ? '+' : ''}${pnl.toFixed(2)}</td></tr>`;
      }).join('');
    }

    const histBody = document.getElementById('history-body');
    if (data.history.length === 0) {
      histBody.innerHTML = '<tr><td class="empty" colspan="7">No trades yet</td></tr>';
    } else {
      histBody.innerHTML = data.history.slice().reverse().map(t => {
        const cls = t.pnl >= 0 ? 'green' : 'red';
        const badge = t.pnl >= 0 ? 'closed' : 'open';
        return `<tr><td>${t.question.slice(0,30)}</td><td>${t.outcome}</td>
          <td>$${t.size_usdc.toFixed(2)}</td><td>${t.entry_price.toFixed(4)}</td>
          <td>${t.exit_price.toFixed(4)}</td><td class="${cls}">${t.pnl >= 0 ? '+' : ''}${t.pnl.toFixed(2)}</td>
          <td><span class="badge ${badge}">${t.pnl >= 0 ? 'WIN' : 'LOSS'}</span></td></tr>`;
      }).join('');
    }

    const histData = data.history;
    if (histData.length > 0) {
      let cum = 0;
      const labels = [];
      const pnls = [];
      histData.forEach((t, i) => {
        cum += t.pnl;
        labels.push('#' + (i+1));
        pnls.push(cum);
      });
      initChart(labels, pnls);
    }
  } catch(e) {
    console.error('refresh error', e);
  }
}

refresh();
setInterval(refresh, 10000);
</script>
</body>
</html>"""


class DashboardHandler(BaseHTTPRequestHandler):
    wallet: PaperWallet = None

    def do_GET(self):
        if self.path == "/api/portfolio":
            self._json(self.wallet.to_dict() if self.wallet else {"error": "no wallet"})
        elif self.path.startswith("/api/"):
            self._json({"status": "ok"})
        else:
            self._html(DASHBOARD_HTML)

    def _json(self, data):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def _html(self, content):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(content.encode("utf-8"))

    def log_message(self, fmt, *args):
        log.debug("HTTP: " + fmt, *args)


class DashboardServer:
    def __init__(self, wallet: PaperWallet, host: str = "127.0.0.1", port: int = 8080):
        self.wallet = wallet
        self.host = host
        self.port = port
        DashboardHandler.wallet = wallet
        self._server = HTTPServer((host, port), DashboardHandler)

    def start(self, block: bool = False):
        log.info("Dashboard: http://%s:%d", self.host, self.port)
        if block:
            self._server.serve_forever()
        else:
            t = threading.Thread(target=self._server.serve_forever, daemon=True)
            t.start()
            return t

    def stop(self):
        self._server.shutdown()


def start_dashboard(wallet: PaperWallet, host: str = "127.0.0.1", port: int = 8080) -> DashboardServer:
    server = DashboardServer(wallet, host, port)
    server.start()
    return server
