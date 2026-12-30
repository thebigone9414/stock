"""
advisor 공용 유틸 — 데이터 로더, 유니버스 필터, 레짐 입력
"""
from __future__ import annotations

import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
import yaml
from loguru import logger

ROOT = Path(__file__).resolve().parent.parent
ADVISOR_DIR = ROOT / "advisor"
CACHE_DIR = ADVISOR_DIR / "cache"
CONFIG_PATH = ADVISOR_DIR / "config.yaml"


def load_config() -> dict:
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_panel() -> pd.DataFrame:
    """engine_v3 패널 로드. 없으면 ohlcv.csv.gz 에서 생성."""
    sys.path.insert(0, str(ROOT / "engine_v3"))
    from stock_lib import build_panel
    return build_panel()


def load_k200() -> pd.DataFrame:
    """KOSPI200 지수 일별 OHLC. 컬럼: date(index), open, high, low, close"""
    path = ROOT / "engine_v3" / "k200.csv"
    df = pd.read_csv(path)
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date").sort_index()
    return df


def panel_today(panel: pd.DataFrame, as_of: Optional[date] = None) -> pd.DataFrame:
    """패널의 기준일 단면. as_of=None이면 패널의 최대 날짜 사용.
    반환: index=code, 컬럼=stock_lib 지표 전체."""
    if as_of is None:
        as_of_ts = panel.index.get_level_values("date").max()
    else:
        as_of_ts = pd.Timestamp(as_of)
    # 각 code 의 as_of 이하 가장 최근 행
    df = panel.loc[(slice(None), slice(None, as_of_ts)), :]
    df = df.groupby(level="code").tail(1)
    # MultiIndex → flat
    df = df.reset_index().set_index("code")
    return df, as_of_ts


def universe_filter(snap: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """가격·거래량 하한 + 블랙리스트 필터. snap은 panel_today() 결과."""
    uconf = cfg.get("universe", {})
    min_price = uconf.get("min_close_price", 0)
    min_vol = uconf.get("min_avg_volume_20d", 0)
    blacklist = set(str(c).zfill(6) for c in uconf.get("blacklist", []))

    mask = (snap["C"] >= min_price) & (snap["vma20"] >= min_vol) & (snap["trd"] == True)
    if blacklist:
        mask = mask & (~snap.index.astype(str).str.zfill(6).isin(blacklist))
    out = snap[mask].copy()
    bl_note = f", blacklist={len(blacklist)}" if blacklist else ""
    logger.info(
        f"universe_filter: {len(snap)} → {len(out)} "
        f"(min_price={min_price}, min_vma20={min_vol}{bl_note})"
    )
    return out


def k200_regime_inputs(k200: pd.DataFrame, cfg: dict) -> dict:
    """KOSPI200 로 레짐 판정에 필요한 입력 반환"""
    rcfg = cfg.get("regime", {})
    ma_period = rcfg.get("k200_ma_period", 200)
    vol_window = rcfg.get("vol_window", 20)

    C = k200["close"].astype(float)
    ma = C.rolling(ma_period, min_periods=ma_period // 2).mean()
    ret = C.pct_change()
    vol = ret.rolling(vol_window).std()

    last_c = float(C.iloc[-1])
    last_ma = float(ma.iloc[-1])
    last_vol = float(vol.iloc[-1])

    # 변동성 분포(과거 1년 252영업일)
    vol_hist = vol.dropna().iloc[-252:]
    vol_rank_pct = float((vol_hist <= last_vol).mean() * 100) if len(vol_hist) else 50.0

    return {
        "last_close": last_c,
        "ma": last_ma,
        "pct_above_ma": (last_c / last_ma - 1) * 100 if last_ma else 0.0,
        "vol_20d_std": last_vol,
        "vol_rank_pct": vol_rank_pct,
        "as_of": k200.index[-1].date(),
    }


def today_kst() -> date:
    """KST 기준 오늘"""
    from datetime import timezone
    now_utc = datetime.now(timezone.utc)
    return (now_utc + timedelta(hours=9)).date()
