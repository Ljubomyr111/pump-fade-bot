"""Configuration: config.yaml (strategy/risk settings) + .env (secrets)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

import yaml

ROOT = Path(__file__).resolve().parents[1]


@dataclass
class StrategyCfg:
    name: str
    enabled: bool
    kind: str                       # pump | trend | breakdown
    universe: str
    sl_vol: float
    tp_vol: float
    risk_per_trade: float
    cooldown_hours: int
    trigger: float = 0.07
    hour_utc: int = 8


@dataclass
class Config:
    mode: str
    exchange_id: str
    sandbox: bool
    quote: str
    taker_fee: float
    slippage: float
    data_exchange: str
    history_hours: int
    paper_cash: float
    max_open: int
    max_leverage: int
    max_margin_share: float
    daily_loss_limit: float
    max_hold_hours: int
    filter_symbol: str
    strategies: List[StrategyCfg]
    universes: Dict[str, List[str]]
    llm: Dict
    telegram: bool
    paths: Dict[str, Path]
    secrets: Dict[str, str] = field(default_factory=dict)
    bull_bot: Dict = field(default_factory=dict)

    def universe(self, name: str) -> List[str]:
        if name == "all":
            seen, out = set(), []
            for k in ("shitcoins", "alts"):
                for b in self.universes.get(k, []):
                    if b not in seen:
                        seen.add(b)
                        out.append(b)
            return out
        return list(self.universes[name])

    def symbol(self, base: str) -> str:
        return f"{base}/{self.quote}:{self.quote}"

    @property
    def enabled(self) -> List[StrategyCfg]:
        return [s for s in self.strategies if s.enabled]

    def coins(self) -> List[str]:
        out = []
        for s in self.enabled:
            for b in self.universe(s.universe):
                if b not in out:
                    out.append(b)
        if self.filter_symbol not in out:
            out.append(self.filter_symbol)
        return out


def load(path: Optional[str] = None) -> Config:
    try:
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env")
    except ImportError:
        pass
    p = Path(path) if path else (ROOT / "config.yaml" if (ROOT / "config.yaml").exists() else ROOT / "config.example.yaml")
    raw = yaml.safe_load(p.read_text(encoding="utf-8-sig"))
    ex, acc, data = raw["exchange"], raw["account"], raw.get("data", {})
    strats = []
    for name, s in raw["strategies"].items():
        strats.append(StrategyCfg(name=name, enabled=bool(s.get("enabled", False)), kind=s["kind"],
                                  universe=s["universe"], sl_vol=float(s["sl_vol"]), tp_vol=float(s["tp_vol"]),
                                  risk_per_trade=float(s["risk_per_trade"]), cooldown_hours=int(s["cooldown_hours"]),
                                  trigger=float(s.get("trigger", 0.07)), hour_utc=int(s.get("hour_utc", 8))))
    paths = {k: (ROOT / v if not Path(v).is_absolute() else Path(v)) for k, v in raw.get("paths", {}).items()}
    for k in ("state", "logs", "reports"):
        paths.setdefault(k, ROOT / k)
    cfg = Config(mode=str(raw.get("mode", "paper")).lower(), exchange_id=ex["id"], sandbox=bool(ex.get("sandbox", False)),
                 quote=ex.get("quote", "USDT"), taker_fee=float(ex.get("taker_fee", 0.0005)),
                 slippage=float(ex.get("slippage", 0.0005)), data_exchange=data.get("exchange", "binanceusdm"),
                 history_hours=int(data.get("history_hours", 2400)), paper_cash=float(acc.get("paper_cash", 330)),
                 max_open=int(acc.get("max_open_positions", 5)), max_leverage=int(acc.get("max_leverage", 10)),
                 max_margin_share=float(acc.get("max_margin_share", 0.95)),
                 daily_loss_limit=float(acc.get("daily_loss_limit", 0.10)),
                 max_hold_hours=int(acc.get("max_hold_hours", 168)),
                 filter_symbol=raw.get("market_filter", {}).get("symbol", "BTC"), strategies=strats,
                 universes=raw["universes"], llm=raw.get("llm_veto", {}) or {},
                 telegram=bool(raw.get("notify", {}).get("telegram", False)), paths=paths,
                 secrets={k: os.environ.get(k, "") for k in ("EXCHANGE_API_KEY", "EXCHANGE_API_SECRET",
                                                             "EXCHANGE_API_PASSWORD", "LLM_API_KEY", "LLM_BASE_URL",
                                                             "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")},
                 bull_bot=raw.get("bull_bot", {}) or {})
    if cfg.mode not in ("paper", "live"):
        raise ValueError("mode must be 'paper' or 'live'")
    if cfg.history_hours < 2200:
        raise ValueError("data.history_hours must be >= 2200 (strategy uses 90 days of context)")
    return cfg
