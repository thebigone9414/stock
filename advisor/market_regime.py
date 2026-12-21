"""
KOSPI200 레짐 판정 — 상승강세/상승/횡보/하락 × 변동성(저/중/고)
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import pandas as pd
from loguru import logger

from advisor.common import k200_regime_inputs


RegimeLabel = Literal["uptrend_strong", "uptrend", "sideways", "downtrend"]
VolLabel = Literal["low", "mid", "high"]


@dataclass
class Regime:
    label: RegimeLabel
    vol: VolLabel
    pct_above_ma: float
    k200_close: float
    k200_ma: float
    vol_std: float
    vol_rank_pct: float
    as_of: object  # date

    def describe(self) -> str:
        lut = {
            "uptrend_strong": "상승 강세",
            "uptrend":        "상승 보통",
            "sideways":       "횡보",
            "downtrend":      "하락",
        }
        vl = {"low": "저", "mid": "중", "high": "고"}
        return f"{lut[self.label]} · 변동성 {vl[self.vol]}"


def classify_regime(k200: pd.DataFrame, cfg: dict) -> Regime:
    inp = k200_regime_inputs(k200, cfg)
    rcfg = cfg.get("regime", {})
    strong_thr = rcfg.get("k200_strong_above_pct", 5.0)
    vol_high = rcfg.get("vol_high_pct", 75)
    vol_low = rcfg.get("vol_low_pct", 25)

    pct = inp["pct_above_ma"]
    if pct > strong_thr:
        label = "uptrend_strong"
    elif pct > 0:
        label = "uptrend"
    elif pct > -strong_thr:
        label = "sideways"
    else:
        label = "downtrend"

    vol_rank = inp["vol_rank_pct"]
    if vol_rank >= vol_high:
        vol = "high"
    elif vol_rank <= vol_low:
        vol = "low"
    else:
        vol = "mid"

    r = Regime(
        label=label,
        vol=vol,
        pct_above_ma=pct,
        k200_close=inp["last_close"],
        k200_ma=inp["ma"],
        vol_std=inp["vol_20d_std"],
        vol_rank_pct=vol_rank,
        as_of=inp["as_of"],
    )
    logger.info(
        f"regime: {r.describe()}  "
        f"K200 {r.k200_close:.2f} / MA200 {r.k200_ma:.2f} ({pct:+.2f}%)  "
        f"vol20 {r.vol_std * 100:.2f}% (rank {vol_rank:.0f}p)"
    )
    return r
