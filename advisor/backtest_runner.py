"""
백테스트 러너 — engine_v3/sim_trades (numba) 를 각 전략 × 종목에 호출

사용자 매매 룰:
  +15% 익절 / -5% 손절 / 30일 만기 공통 (backtest_signals 에서 적용)
  거래비용: 매수 0.015% + 매도 0.215% = 0.23% (레거시 백테스트 기준)
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
from loguru import logger

from advisor.backtest_signals import DIRECTION_ETF_CODES, STRATEGY_SIGNALS
from advisor.common import ROOT, load_config, load_k200, load_panel

DEFAULT_START = "2024-01-01"
DEFAULT_COST = 0.0023  # 0.015% 매수 + 0.215% 매도


def _import_sim_trades():
    sys.path.insert(0, str(ROOT / "engine_v3"))
    from stock_lib import sim_trades  # noqa: F401
    return sim_trades


def compute_mkt_arrays(k200: pd.DataFrame, cfg: dict):
    """K200 시계열로 상승/하락 마스크, pct 벡터, date index 계산"""
    period = cfg.get("regime", {}).get("k200_ma_period", 248)
    C = k200["close"].astype(float)
    ma = C.rolling(period).mean()
    mkt_up = (C > ma).fillna(False).astype(bool).values
    mkt_pct = (C / ma - 1).fillna(0).values
    return k200.index, mkt_up, mkt_pct


def _run_one_code(sim_trades, x: pd.DataFrame, sig: dict,
                  start_idx: int, end_idx: int, cost: float) -> list[dict]:
    """한 종목에 대해 sim_trades 호출, trades list 반환"""
    O = x["O"].values.astype(np.float64)
    H = x["H"].values.astype(np.float64)
    L = x["L"].values.astype(np.float64)
    C = x["C"].values.astype(np.float64)
    atr = x["atr"].values.astype(np.float64)

    stopcap = sig["stopcap"] if sig["stopcap"] is not None else -1.0
    rs, si, xi, hd, wy = sim_trades(
        O, H, L, C, atr,
        sig["ent"], sig["ex"], sig["alo"], sig["ahi"],
        float(sig["stopk"]), float(stopcap), int(sig["maxhold"]),
        int(start_idx), int(end_idx), float(cost),
    )
    dates = x.index
    out = []
    for k in range(len(rs)):
        si_k = int(si[k]); xi_k = int(xi[k])
        out.append({
            "ret":  float(rs[k]),
            "hold": int(hd[k]),
            "why":  int(wy[k]),
            "entry_date": dates[si_k].strftime("%Y-%m-%d") if 0 <= si_k < len(dates) else "",
            "exit_date":  dates[xi_k].strftime("%Y-%m-%d") if 0 <= xi_k < len(dates) else "",
        })
    return out


def run_strategy_backtest(panel: pd.DataFrame, k200_dates: pd.DatetimeIndex,
                           mkt_up: np.ndarray, mkt_pct: np.ndarray,
                           strategy_id: str, signal_func,
                           is_direction_etf: bool = False,
                           start_date: Optional[str] = DEFAULT_START,
                           end_date=None,
                           cost: float = DEFAULT_COST) -> list[dict]:
    """한 전략의 panel 전체 종목 백테스트"""
    sim_trades = _import_sim_trades()

    codes = panel.index.get_level_values("code").unique()
    if is_direction_etf:
        target_codes = [c for c in codes if c in DIRECTION_ETF_CODES]
    else:
        # ETF 2종은 direction_etf 전용이므로 일반 전략에서 제외
        target_codes = [c for c in codes if c not in DIRECTION_ETF_CODES]

    all_trades = []
    for i, code in enumerate(target_codes, 1):
        x = panel.loc[code]
        x_dates = x.index

        s_mkt_up = pd.Series(mkt_up, index=k200_dates).reindex(x_dates, method="ffill").fillna(False).astype(bool).values
        s_mkt_pct = pd.Series(mkt_pct, index=k200_dates).reindex(x_dates, method="ffill").fillna(0.0).values

        try:
            if is_direction_etf:
                _, etf_signal_func = DIRECTION_ETF_CODES[code]
                sig = etf_signal_func(x, s_mkt_up, s_mkt_pct)
            else:
                sig = signal_func(x, s_mkt_up)
        except Exception as e:
            logger.warning(f"  {strategy_id} {code} signal 실패: {e}")
            continue

        # 기간 필터
        if start_date:
            start_idx = int(np.searchsorted(x_dates.values, np.datetime64(start_date)))
        else:
            start_idx = 0
        if end_date:
            end_idx = int(np.searchsorted(x_dates.values, np.datetime64(pd.Timestamp(end_date).date()), side="right"))
        else:
            end_idx = len(x)
        if end_idx <= start_idx + 10:
            continue

        try:
            trades = _run_one_code(sim_trades, x, sig, start_idx, end_idx, cost)
        except Exception as e:
            logger.warning(f"  {strategy_id} {code} sim 실패: {e}")
            continue

        for t in trades:
            t["code"] = code
            t["strategy"] = strategy_id if not is_direction_etf else f"direction_etf_{code}"
            all_trades.append(t)

        if i % 50 == 0 or i == len(target_codes):
            logger.info(f"  {strategy_id}: {i}/{len(target_codes)} 종목, 누적 trades {len(all_trades)}")

    return all_trades


def run_all_backtests(start_date: str = DEFAULT_START,
                       end_date=None,
                       cost: float = DEFAULT_COST) -> dict[str, list[dict]]:
    """9 일반 전략 + direction_etf 통합 백테스트"""
    cfg = load_config()
    panel = load_panel()
    k200 = load_k200()

    panel_end = panel.index.get_level_values("date").max()
    if end_date is None:
        end_date = panel_end
    logger.info(f"backtest 기간: {start_date} ~ {pd.Timestamp(end_date).date()}")
    logger.info(f"유니버스(panel): {panel.index.get_level_values('code').nunique()}종목")

    k200_dates, mkt_up, mkt_pct = compute_mkt_arrays(k200, cfg)

    results: dict[str, list[dict]] = {}
    for strategy_id, signal_func in STRATEGY_SIGNALS.items():
        logger.info(f"▶ {strategy_id}")
        trades = run_strategy_backtest(
            panel, k200_dates, mkt_up, mkt_pct, strategy_id, signal_func,
            is_direction_etf=False, start_date=start_date, end_date=end_date, cost=cost,
        )
        logger.info(f"  → {strategy_id} trades {len(trades)}건")
        results[strategy_id] = trades

    # direction_etf (ETF 2종만)
    logger.info("▶ direction_etf (ETF 2종)")
    etf_trades = run_strategy_backtest(
        panel, k200_dates, mkt_up, mkt_pct, "direction_etf", None,
        is_direction_etf=True, start_date=start_date, end_date=end_date, cost=cost,
    )
    logger.info(f"  → direction_etf trades {len(etf_trades)}건")
    results["direction_etf"] = etf_trades

    return results
