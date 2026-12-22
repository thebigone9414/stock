"""
백테스트 결과 → 전략별 성과지표 → 가중합 strategy score

사용자 지침: "수익률보다 승률이 중요" → 승률(winrate) 50% 가중.
매매 룰: +15% 익절 / -5% 손절 / 30일 만기 → 거래 빈도 많을수록 복리 효과.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd


@dataclass
class StrategyMetrics:
    strategy_id: str
    num_trades: int
    winrate: float          # 0~1
    avg_ret: float          # 평균 수익률 (per-trade)
    avg_win: float          # 승리 거래 평균
    avg_loss: float         # 패배 거래 평균
    expectancy: float       # winrate*avg_win + (1-winrate)*avg_loss
    median_ret: float
    cagr_approx: float      # 복리 추정 (trades 순차 재투자)
    sharpe: float           # avg/std (per-trade)
    mdd: float              # max drawdown (음수)
    pct_timeout: float      # 시간만료 (why=2)
    pct_stop: float         # 손절 (why=1)
    pct_win_tp: float       # +15% 익절 (why=0 & ret>0.10)


def compute_metrics(strategy_id: str, trades: list[dict]) -> StrategyMetrics:
    if not trades:
        return StrategyMetrics(
            strategy_id=strategy_id, num_trades=0, winrate=0.0, avg_ret=0.0,
            avg_win=0.0, avg_loss=0.0, expectancy=0.0, median_ret=0.0,
            cagr_approx=0.0, sharpe=0.0, mdd=0.0,
            pct_timeout=0.0, pct_stop=0.0, pct_win_tp=0.0,
        )

    rets = np.array([t["ret"] for t in trades], dtype=float)
    whys = np.array([t["why"] for t in trades], dtype=int)

    winrate = float((rets > 0).mean())
    avg_ret = float(rets.mean())
    wins = rets[rets > 0]
    losses = rets[rets <= 0]
    avg_win = float(wins.mean()) if len(wins) else 0.0
    avg_loss = float(losses.mean()) if len(losses) else 0.0
    expectancy = float(winrate * avg_win + (1 - winrate) * avg_loss)
    median_ret = float(np.median(rets))

    # 복리 재투자 equity curve
    trades_sorted = sorted(trades, key=lambda t: t.get("entry_date", ""))
    equity = 1.0
    peak = 1.0
    max_dd = 0.0
    for t in trades_sorted:
        equity *= (1 + t["ret"])
        peak = max(peak, equity)
        dd = (equity - peak) / peak if peak > 0 else 0.0
        max_dd = min(max_dd, dd)

    # CAGR 추정: 첫 entry ~ 마지막 exit 날짜 기간 기준
    try:
        first = trades_sorted[0].get("entry_date", "")
        last = trades_sorted[-1].get("exit_date", "")
        if first and last:
            d0 = datetime.strptime(first, "%Y-%m-%d")
            d1 = datetime.strptime(last, "%Y-%m-%d")
            years = max((d1 - d0).days / 365.25, 1 / 365.25)
            cagr = float(equity ** (1 / years) - 1) if equity > 0 else -1.0
        else:
            cagr = 0.0
    except Exception:
        cagr = 0.0

    sharpe = float(avg_ret / rets.std()) if rets.std() > 0 else 0.0

    pct_timeout = float((whys == 2).mean())
    pct_stop = float((whys == 1).mean())
    pct_win_tp = float(((whys == 0) & (rets > 0.10)).mean())

    return StrategyMetrics(
        strategy_id=strategy_id,
        num_trades=len(trades),
        winrate=winrate,
        avg_ret=avg_ret,
        avg_win=avg_win,
        avg_loss=avg_loss,
        expectancy=expectancy,
        median_ret=median_ret,
        cagr_approx=float(cagr),
        sharpe=float(sharpe),
        mdd=float(max_dd),
        pct_timeout=pct_timeout,
        pct_stop=pct_stop,
        pct_win_tp=pct_win_tp,
    )


def score_strategies(metrics_list: list[StrategyMetrics], weights: dict) -> dict[str, float]:
    """전략 간 상대 정규화 후 가중합. clip 최소 0.01 (0 방지)."""
    if not metrics_list:
        return {}
    ids = [m.strategy_id for m in metrics_list]
    winrates = np.array([m.winrate for m in metrics_list])
    expecs = np.array([m.expectancy for m in metrics_list])
    counts = np.array([m.num_trades for m in metrics_list], dtype=float)
    mdds = np.array([abs(m.mdd) for m in metrics_list])

    def norm01(a: np.ndarray) -> np.ndarray:
        if a.max() == a.min():
            return np.full_like(a, 0.5)
        return (a - a.min()) / (a.max() - a.min())

    winrate_n = winrates  # 이미 0~1
    expec_n = norm01(expecs)
    count_n = norm01(counts)
    mdd_n = norm01(mdds)
    # 복리 복합: 승률 × 거래빈도 — 둘 중 하나라도 낮으면 전체가 낮음
    compound_n = winrate_n * count_n

    scores = (
        weights.get("compound",         0.40) * compound_n
      + weights.get("winrate",          0.25) * winrate_n
      + weights.get("trade_count_norm", 0.15) * count_n
      + weights.get("expectancy",       0.15) * expec_n
      + weights.get("mdd_penalty",     -0.05) * mdd_n
    )
    # 거래 0 인 전략은 0 점수
    for i, m in enumerate(metrics_list):
        if m.num_trades == 0:
            scores[i] = 0.0
    scores = np.clip(scores, 0.0, None)
    # 최소 0.01 (0 이면 selector 에서 전략 완전 배제됨 — 거래 있는 전략은 살려줌)
    for i, m in enumerate(metrics_list):
        if m.num_trades > 0 and scores[i] < 0.01:
            scores[i] = 0.01
    return {ids[i]: float(scores[i]) for i in range(len(ids))}


def save_strategy_scores(path: Path, metrics_list: list[StrategyMetrics],
                          scores: dict[str, float], meta: dict = None) -> None:
    out = {
        "generated_at": pd.Timestamp.now().isoformat(),
        "rule_note": "+15% 익절 / -5% 손절 / 30일 만기",
        "weights_note": "winrate 중심 (사용자 룰)",
        "meta": meta or {},
        "strategies": {},
    }
    for m in metrics_list:
        out["strategies"][m.strategy_id] = {
            **asdict(m),
            "score": scores.get(m.strategy_id, 0.0),
        }
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)


def load_strategy_scores(path: Path) -> tuple[dict[str, float], dict]:
    """저장된 scores JSON 로드. (scores_dict, meta_dict) 반환. 파일 없으면 ({},{})"""
    if not path.exists():
        return {}, {}
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    scores = {sid: info.get("score", 1.0) for sid, info in data.get("strategies", {}).items()}
    meta = {
        "generated_at": data.get("generated_at"),
        "rule_note": data.get("rule_note"),
        **data.get("meta", {}),
        "detail": data.get("strategies", {}),
    }
    return scores, meta
