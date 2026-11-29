"""Optional LLM veto: reads recent headlines and may CANCEL a short when the pump has a strong catalyst.

Research (100 signals, 2026): the veto fired once and was right (+0.02R per trade on average). It is cheap
insurance against news-driven squeezes, not a source of profit. Off by default. Fails OPEN (no veto) on errors.
"""
from __future__ import annotations

import json
import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Dict, List, Optional
from urllib.parse import quote_plus

import requests

log = logging.getLogger(__name__)

NAMES = {
    "TRUMP": '"Official Trump" OR "TRUMP memecoin" OR "Trump coin"', "WLFI": '"World Liberty Financial" OR WLFI',
    "PUMP": '"pump.fun"', "WLD": 'Worldcoin OR "World Network"', "OP": 'Optimism crypto OR "OP Mainnet"',
    "ARB": 'Arbitrum', "ENA": 'Ethena OR USDe', "ZRO": 'LayerZero', "ASTER": '"Aster DEX"', "SEI": '"Sei Network"',
    "1000PEPE": '"Pepe coin" OR "PEPE memecoin"', "FARTCOIN": 'Fartcoin', "WIF": 'dogwifhat', "1000BONK": 'Bonk memecoin',
    "PENGU": '"Pudgy Penguins"', "VIRTUAL": '"Virtuals Protocol"', "JUP": '"Jupiter" Solana DEX', "XPL": '"Plasma" XPL',
    "MON": 'Monad crypto', "LDO": '"Lido DAO" OR "Lido Finance"', "ONDO": '"Ondo Finance"', "PYTH": '"Pyth Network"',
}

SYSTEM = (
    "You are a risk filter for a rules-based bot. The bot WILL short this coin now (a low-fundamental token that "
    "pumped while it and BTC are in a downtrend; stop and target are fixed by rules). In back-tests these shorts are "
    "profitable on average, so the default answer is NO VETO. Your only job is to catch the rare pumps that are NOT "
    "ordinary relief bounces.\n"
    "VETO only if the headlines show a STRONG, durable, coin-specific catalyst from the last 72h: listing on "
    "Binance/Coinbase/Upbit/Robinhood SPOT (not futures), ETF filing/approval, large buyback or burn, acquisition/"
    "merger, mainnet/major upgrade going live, regulatory win, a major partnership with named numbers, an issuer/"
    "founder announcement giving the token new concrete utility, OR explicit reports of an ongoing short squeeze / "
    "record short liquidations in this coin.\n"
    "NOT a reason to veto: generic market rally or BTC move, price predictions or TA, 'X surges' articles without a "
    "cause, influencer posts, rumours, old news, airdrop farming, unlock news (bearish), the chart itself.\n"
    "Quote the decisive headline in 'evidence'. If you cannot quote one, veto must be false.\n"
    'Return ONLY JSON: {"catalyst": "strong|weak|none", "squeeze_risk": "high|normal", "evidence": "...", '
    '"veto": true|false, "confidence": 0..1, "reason": "..."}')


def headlines(base: str, hours: int = 72, session: Optional[requests.Session] = None) -> List[str]:
    s = session or requests.Session()
    q = NAMES.get(base, base.replace("1000", "") + " crypto")
    url = f"https://news.google.com/rss/search?q={quote_plus(q + ' when:3d')}&hl=en-US&gl=US&ceid=US:en"
    try:
        r = s.get(url, timeout=20, headers={"User-Agent": "Mozilla/5.0 pump-fade-bot"})
        r.raise_for_status()
        root = ET.fromstring(r.content)
    except Exception as exc:
        log.warning("news for %s unavailable: %s", base, exc)
        return []
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    out = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        try:
            ts = parsedate_to_datetime(item.findtext("pubDate") or "").astimezone(timezone.utc)
        except Exception:
            continue
        if ts >= since and title:
            out.append((ts, f"{ts:%m-%d %H:%M} {title}"))
    return [t for _, t in sorted(out, reverse=True)][:30]


def check(cfg, base: str, chart_summary: str, stop_pct: float, take_pct: float) -> Dict:
    """Returns {"veto": bool, ...}. Never raises."""
    key = cfg.secrets.get("LLM_API_KEY")
    if not key:
        return {"veto": False, "reason": "LLM_API_KEY not set"}
    base_url = (cfg.secrets.get("LLM_BASE_URL") or "https://openrouter.ai/api/v1").rstrip("/")
    heads = headlines(base)
    user = (f"Now: {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC. Coin: {base}. The bot will SHORT now with stop "
            f"+{stop_pct:.1%} and target -{take_pct:.1%}, max 7 days.\n{chart_summary}\n\nHeadlines about {base}, "
            "last 72h (newest first, UTC):\n" + ("\n".join(f"- {h}" for h in heads) or "- (none found)"))
    try:
        r = requests.post(f"{base_url}/chat/completions", timeout=int(cfg.llm.get("timeout_seconds", 90)),
                          headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                          json={"model": cfg.llm.get("model"), "temperature": 0,
                                "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]})
        r.raise_for_status()
        text = r.json()["choices"][0]["message"]["content"]
        m = re.search(r"\{.*\}", text, re.S)
        d = json.loads(m.group(0)) if m else {}
        veto = bool(d.get("veto")) and float(d.get("confidence", 0)) >= float(cfg.llm.get("min_confidence", 0.6))
        return {**d, "veto": veto, "n_headlines": len(heads)}
    except Exception as exc:
        log.warning("LLM veto failed for %s: %s", base, exc)
        return {"veto": False, "reason": f"llm error: {exc}"}
