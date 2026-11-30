"""Second bot for rising markets: Passivbot (https://github.com/enarjord/passivbot, The Unlicense).

pump-fade-bot only shorts while BTC falls. When the regime switch (regime.py) says "rising market", this module
runs Passivbot in normal mode (it buys dips with a trailing/martingale grid, long side). When the rising market
ends, Passivbot is restarted with live.forced_mode_long/short set to `on_market_turn`:

  tp_only        no new buys and no averaging down; open positions keep only their take-profit orders (default)
  graceful_stop  keeps managing open positions as usual (may still add to losers), opens no new ones
  panic          closes every Passivbot position at market

Passivbot keeps running in both states so open positions are always managed. In paper mode nothing is launched:
the switch is only logged, because Passivbot has no paper mode of its own.
"""
from __future__ import annotations

import json
import logging
import os
import signal
import atexit
import subprocess
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

log = logging.getLogger("pumpfade")

TURN_MODES = {"tp_only": "tp_only", "graceful_stop": "graceful_stop", "panic": "panic"}
ACTIVE_CONFIG = "configs/_pumpfade_active.json"


def _load_json(path: Path) -> Dict:
    text = path.read_text(encoding="utf-8-sig")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        import hjson                                   # Passivbot itself depends on hjson
        return json.loads(json.dumps(hjson.loads(text)))


class PassivbotController:
    def __init__(self, bb: Dict, root: Path, exclude_coins: List[str], live: bool, logs_dir: Path,
                 command: Optional[Callable[[Path], List[str]]] = None) -> None:
        self.bb = bb
        self.dir = (root / bb.get("passivbot_dir", "../passivbot")).resolve() \
            if not Path(bb.get("passivbot_dir", "")).is_absolute() else Path(bb["passivbot_dir"])
        self.user_config = self.dir / bb.get("config", "configs/pumpfade_bull.json")
        self.on_turn = str(bb.get("on_market_turn", "tp_only")).lower()
        if self.on_turn not in TURN_MODES:
            raise ValueError(f"bull_bot.on_market_turn must be one of {sorted(TURN_MODES)}")
        self.exclude = sorted(set(exclude_coins)) if bb.get("exclude_pump_fade_coins", True) else []
        self.live = live
        self.logs_dir = logs_dir
        self.command = command or self._default_command
        self.proc: Optional[subprocess.Popen] = None
        self.mode: Optional[str] = None                # "normal" or one of TURN_MODES, as currently running
        self.restarts: List[float] = []
        self.pid_file = logs_dir / "passivbot.pid"
        if live:
            self._kill_stale()                         # never run two Passivbots on one account
            atexit.register(self.stop)

    # ------------------------------------------------------------------ config
    def mode_for(self, bull_on: bool) -> str:
        return "normal" if bull_on else TURN_MODES[self.on_turn]

    def write_config(self, mode: str) -> Path:
        """Copy of the user's Passivbot config with the forced mode and the excluded coins applied."""
        cfg = self.build_config(mode)
        out = self.dir / ACTIVE_CONFIG
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        tmp.replace(out)
        return out

    def build_config(self, mode: str) -> Dict:
        cfg = _load_json(self.user_config)
        live = cfg.setdefault("live", {})
        forced = "" if mode == "normal" else mode
        live["forced_mode_long"] = forced
        live["forced_mode_short"] = forced
        if self.exclude:
            ign = live.get("ignored_coins") or {"long": [], "short": []}
            if isinstance(ign, list):
                ign = {"long": list(ign), "short": list(ign)}
            if isinstance(ign, dict):
                for side in ("long", "short"):
                    cur = ign.get(side) or []
                    if isinstance(cur, list):
                        ign[side] = sorted(set(cur) | set(self.exclude))
                live["ignored_coins"] = ign
            else:                                      # a file path: leave it, warn once
                log.warning("bull_bot: live.ignored_coins is a file path; pump-fade coins not added to it")
        return cfg

    def _default_command(self, cfg_path: Path) -> List[str]:
        exe = self.dir / ("venv/Scripts/passivbot.exe" if os.name == "nt" else "venv/bin/passivbot")
        return [str(exe), "live", str(cfg_path)]

    # ------------------------------------------------------------------ process
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _kill_stale(self) -> None:
        """A Passivbot left over from a previous run (window closed, crash) is stopped before a new one starts."""
        try:
            pid = int(self.pid_file.read_text().strip())
        except (OSError, ValueError):
            return
        if os.name == "nt":                            # only if that pid is still passivbot.exe
            subprocess.run(["taskkill", "/F", "/T", "/FI", f"PID eq {pid}", "/FI", "IMAGENAME eq passivbot.exe"],
                           capture_output=True)
        else:
            try:
                if "passivbot" not in Path(f"/proc/{pid}/cmdline").read_text(errors="ignore"):
                    raise OSError
                os.kill(pid, signal.SIGINT)
                time.sleep(5)
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        self.pid_file.unlink(missing_ok=True)
        log.info("bull_bot: stopped leftover Passivbot process %s", pid)

    def _start(self, mode: str) -> None:
        cfg_path = self.write_config(mode)
        cmd = self.command(cfg_path)
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        out = open(self.logs_dir / "passivbot.log", "a", encoding="utf-8")
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        self.proc = subprocess.Popen(cmd, cwd=str(self.dir), stdout=out, stderr=subprocess.STDOUT,
                                     creationflags=flags)
        self.mode = mode
        self.pid_file.write_text(str(self.proc.pid))
        log.info("bull_bot: Passivbot started in %s mode (pid %s)", mode, self.proc.pid)

    def stop(self, timeout: float = 60) -> None:
        if not self.running():
            self.proc = None
            return
        try:
            self.proc.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
            self.proc.wait(timeout=timeout)
        except Exception:
            self.proc.kill()
            self.proc.wait(timeout=10)
        log.info("bull_bot: Passivbot stopped")
        self.proc = None
        self.pid_file.unlink(missing_ok=True)

    # ------------------------------------------------------------------ called every hour by the engine
    def apply(self, bull_on: bool) -> Optional[str]:
        """Make the running Passivbot match the regime. Returns a short text when something changed."""
        want = self.mode_for(bull_on)
        if not self.live:
            if want != self.mode:
                self.mode = want
                return f"bull_bot (paper: not launched): Passivbot would run in {want} mode"
            return None
        if self.running() and self.mode == want:
            return None
        crashed = self.proc is not None and not self.running() and self.mode == want
        if crashed:
            now = time.time()
            self.restarts = [t for t in self.restarts if now - t < 3600] + [now]
            if len(self.restarts) > 3:
                return None                            # crashing repeatedly: wait for the next hour window
        self.stop()
        self._start(want)
        return (f"bull_bot: Passivbot restarted after exit, mode {want}" if crashed
                else f"bull_bot: Passivbot -> {want} mode")


def from_config(cfg, live: bool) -> Optional[PassivbotController]:
    bb = getattr(cfg, "bull_bot", None) or {}
    if not bb.get("enabled"):
        return None
    from pumpfade.config import ROOT
    exclude = []
    for s in cfg.enabled:
        exclude += cfg.universe(s.universe)
    ctl = PassivbotController(bb, ROOT, exclude, live, Path(cfg.paths["logs"]))
    if live and not ctl.user_config.exists():
        raise SystemExit(f"bull_bot.enabled but Passivbot config not found: {ctl.user_config} "
                         f"(run scripts\\install_passivbot.bat)")
    return ctl
