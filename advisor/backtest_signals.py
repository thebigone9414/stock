"""
전략별 매수(ent) · 매도(ex) 마스크 생성 — 사용자 매매 룰 반영

공통 매매 룰 (모든 전략 적용):
  익절: 진입가 × 1.15 (+15%)  → ahi = 신호일 C × 1.15
  손절: -5%                     → stopcap=0.05, stopk 크게 (사실상 5% 고정)
  최대 보유: 30 영업일            → maxhold=30
  단기 매매 + 복리 효과 겨냥

각 전략의 ent/ex 는 고유 로직. sim_trades 는 다음 우선순위로 청산:
  1) 장중 저가가 -5% 손절선 터치
  2) 종가가 +15% 익절선 돌파 또는 전략 ex 조건 성립
  3) 30일 만기

engine_v3/sim_trades() 포맷:
  ent: (n,) bool     — 매수 신호일 (다음날 종가에 진입)
  ex:  (n,) bool     — 상태(매도 이유 소멸 조건). True 인 날이 오면 다음날 시가 청산
  alo: (n,) float    — 손절 하단 (신호일 기준 레벨). 보유중 C < alo[i] 이면 청산 (하단 추가 안전망)
  ahi: (n,) float    — 익절 상단. C > ahi[i] 이면 청산
  stopk, stopcap, maxhold — ATR 손절 파라미터
"""
from __future__ import annotations

from typing import Callable

import numpy as np
import pandas as pd


# ────────────────────────── 공통 매매 룰 상수 ──────────────────────────

TAKE_PROFIT = 0.15    # +15% 익절
STOP_LOSS   = 0.05    # -5% 손절 (ATR 무시하고 사실상 고정)
MAX_HOLD    = 30      # 30 영업일 만기
STOPK_LARGE = 10.0    # stopk*atr 이 항상 stopcap*close 보다 크도록


# ────────────────────────── 유틸 ──────────────────────────

def _xup(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """a 가 b 를 상향돌파한 날 (전일 a<=b, 당일 a>b)"""
    a = np.asarray(a, float); b = np.asarray(b, float)
    pa = np.roll(a, 1); pb = np.roll(b, 1)
    m = (a > b) & (pa <= pb); m[0] = False
    return np.nan_to_num(m, nan=0).astype(bool)


def _prev(a: np.ndarray) -> np.ndarray:
    """1일 뒤로 밀기"""
    a = np.asarray(a, float); p = np.roll(a, 1); p[0] = np.nan
    return p


def _b(a) -> np.ndarray:
    """nan-safe bool 변환"""
    if np.asarray(a).dtype == bool:
        return np.asarray(a)
    return np.nan_to_num(np.asarray(a, float), nan=0).astype(bool)


def _nan_arr(n: int) -> np.ndarray:
    return np.full(n, np.nan)


def _common_rules(x: pd.DataFrame, ent: np.ndarray, ex: np.ndarray,
                  alo: np.ndarray | None = None) -> dict:
    """공통 +15%/-5%/30d 매매 룰 적용 래퍼"""
    n = len(x)
    C = x["C"].values
    ahi = C * (1 + TAKE_PROFIT)  # 신호일 종가 기준 +15% 목표가
    if alo is None:
        alo = _nan_arr(n)
    return dict(
        ent=ent, ex=ex, alo=alo, ahi=ahi,
        stopk=STOPK_LARGE, stopcap=STOP_LOSS, maxhold=MAX_HOLD,
    )


# ────────────────────────── 전략별 신호 ──────────────────────────

def signals_ma_cross(x: pd.DataFrame, mkt_up: np.ndarray) -> dict:
    """S2: 5MA 상향돌파 21MA + 62MA 상승"""
    ma5 = x["ma5"].values; ma21 = x["ma21"].values; sl62 = x["sl62"].values
    ent = _xup(ma5, ma21) & _b(sl62 > 0)
    ex = _b(ma5 < ma21)  # 데드크로스
    return _common_rules(x, ent, ex)


def signals_rsi(x: pd.DataFrame, mkt_up: np.ndarray) -> dict:
    """RSI(14) 과매도 진입"""
    rsi = x["rsi"].values
    rsi_under_30 = _b(rsi < 30)
    ent = rsi_under_30 & ~_b(np.roll(rsi_under_30, 1))
    ex = _b(rsi > 50)
    return _common_rules(x, ent, ex)


def signals_volume_breakout(x: pd.DataFrame, mkt_up: np.ndarray) -> dict:
    """20일 고가 돌파 + 거래량 1.5배"""
    C = x["C"].values; hh20 = x["hh20"].values; ll10 = x["ll10"].values
    vr = x["vr"].values; ll20 = x["ll20"].values
    ent = _xup(C, _prev(hh20)) & _b(vr > 1.5)
    ex = _b(C < _prev(ll10))
    return _common_rules(x, ent, ex, alo=_prev(ll20))


def signals_momentum(x: pd.DataFrame, mkt_up: np.ndarray) -> dict:
    """20일 +10% 이상 + 60일 + + ma5>ma21"""
    r20 = x["r20"].values; r60 = x["r60"].values
    ma5 = x["ma5"].values; ma21 = x["ma21"].values
    ent = _b(r20 > 0.10) & _b(r60 > 0) & _b(ma5 > ma21)
    ent = ent & ~_b(np.roll(ent, 1))
    ex = _b(r20 < -0.05)
    return _common_rules(x, ent, ex)


def signals_canslim(x: pd.DataFrame, mkt_up: np.ndarray) -> dict:
    """CANSLIM 간소 N·S·L·M"""
    C = x["C"].values; hh252 = x["hh252"].values; vr = x["vr"].values
    r60 = x["r60"].values; ma21 = x["ma21"].values
    ent = _b(C >= hh252 * 0.92) & _b(vr > 1.5) & _b(r60 > 0.20) & _b(mkt_up)
    ent = ent & ~_b(np.roll(ent, 1))
    ex = _b(C < ma21)
    return _common_rules(x, ent, ex)


def signals_sepa(x: pd.DataFrame, mkt_up: np.ndarray) -> dict:
    """SEPA Trend Template + VCP + hh55 돌파 근접"""
    C = x["C"].values; ma21 = x["ma21"].values; ma62 = x["ma62"].values; ma248 = x["ma248"].values
    sl62 = x["sl62"].values; sl248 = x["sl248"].values
    hh252 = x["hh252"].values; hh55 = x["hh55"].values; atrq = x["atrq"].values
    t1 = _b(C > ma21) & _b(ma21 > ma62) & _b(ma62 > ma248)
    t2 = _b(sl62 > 0); t3 = _b(sl248 > 0); t4 = _b(C > ma248); t5 = _b(C >= hh252 * 0.75)
    vcp = _b(atrq < 0.4); brk = _b(C >= hh55 * 0.98)
    ent = t1 & t2 & t3 & t4 & t5 & vcp & brk
    ent = ent & ~_b(np.roll(ent, 1))
    ex = _b(C < ma21)
    return _common_rules(x, ent, ex)


def signals_darvas(x: pd.DataFrame, mkt_up: np.ndarray) -> dict:
    """Darvas Box: 좁은 20일 박스(<15%) 상단 돌파 + 거래량 + 시장 상승"""
    C = x["C"].values; hh20 = x["hh20"].values; ll20 = x["ll20"].values
    ll10 = x["ll10"].values; vr = x["vr"].values
    ll20_p = _prev(ll20); hh20_p = _prev(hh20)
    with np.errstate(divide="ignore", invalid="ignore"):
        box_width = np.where(ll20_p > 0, (hh20_p - ll20_p) / ll20_p, 1.0)
    ent = _xup(C, hh20_p) & _b(box_width < 0.15) & _b(vr > 1.5) & _b(mkt_up)
    ex = _b(C < _prev(ll10))
    return _common_rules(x, ent, ex, alo=ll20_p)


def signals_connors(x: pd.DataFrame, mkt_up: np.ndarray) -> dict:
    """Connors RSI(2) < 10 + C > MA248 — 시장 필터 제거 (종목별 추세로 충분)"""
    C = x["C"]
    delta = C.diff()
    gain = delta.clip(lower=0).ewm(alpha=0.5, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=0.5, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    rsi2 = (100 - 100 / (1 + rs)).fillna(50).values
    C_arr = C.values; ma248 = x["ma248"].values
    ent = _b(rsi2 < 10) & _b(C_arr > ma248)
    ent = ent & ~_b(np.roll(ent, 1))
    ex = _b(rsi2 > 65)
    return _common_rules(x, ent, ex)


def signals_ma_golden_align(x: pd.DataFrame, mkt_up: np.ndarray) -> dict:
    """5>21>62>248 정배열 신규 완성 + ma62, ma248 상승"""
    C = x["C"].values
    ma5 = x["ma5"].values; ma21 = x["ma21"].values; ma62 = x["ma62"].values; ma248 = x["ma248"].values
    sl62 = x["sl62"].values; sl248 = x["sl248"].values
    align = _b(ma5 > ma21) & _b(ma21 > ma62) & _b(ma62 > ma248) & _b(C > ma5)
    ent = align & ~_b(np.roll(align, 1)) & _b(sl62 > 0) & _b(sl248 > 0)
    ex = _b(C < ma21)
    return _common_rules(x, ent, ex)


# ────────────────────────── Direction ETF (레짐 기반) ──────────────────────────

def signals_testa(x: pd.DataFrame, mkt_up: np.ndarray) -> dict:
    """테스타 눌림목 매매법 (5/25/75 이평선, 손익비 1:3)

    매수:
      - 5MA > 25MA > 75MA (정배열)
      - 75MA 머리가 위 (10일 전보다 위)
      - 전일 C < 5MA, 당일 C >= 5MA (5일선 위로 복귀 마감)
    손절: 전일까지 5일 저가 (눌림 저점)
    익절: C + 3×(C - 손절가) — 손익비 1:3
    """
    C_s = x["C"]
    C = C_s.values
    L = x["L"].values

    # 5/25/75 테스타 원본 이평선 (우리 panel에 없어서 직접 계산)
    ma5 = C_s.rolling(5, min_periods=1).mean().values
    ma25 = C_s.rolling(25, min_periods=1).mean().values
    ma75 = C_s.rolling(75, min_periods=1).mean().values

    # 75MA 머리 위: 10일 전보다 위
    ma75_up = ma75 > np.roll(ma75, 10)
    ma75_up[:10] = False

    align = _b(ma5 > ma25) & _b(ma25 > ma75)
    head_up = _b(ma75_up)

    O = x["O"].values
    prev_below = _b(np.roll(C < ma5, 1)); prev_below[0] = False
    today_above = _b(C >= ma5)
    today_bullish = _b(C > O)           # 당일 양봉 — "힘 있는 복귀" 확인
    recovery = prev_below & today_above & today_bullish

    ent = align & head_up & recovery
    ent = ent & ~_b(np.roll(ent, 1))

    # 손절: 전일까지 5일 저가
    ll5 = pd.Series(L).rolling(5, min_periods=1).min().values
    alo = _prev(ll5)
    # 익절: 1:3 손익비
    ahi = 4.0 * C - 3.0 * alo
    ahi = np.minimum(ahi, C * 1.40)  # 상한 +40%
    ahi = np.maximum(ahi, C * 1.05)  # 하한 +5%

    ex = _b(C < ma25)  # 25MA 하회 시 추세 이탈

    return dict(
        ent=ent, ex=ex, alo=alo, ahi=ahi,
        stopk=2.0, stopcap=0.08,  # ATR 보조 손절 (최대 -8%)
        maxhold=40,
    )


def signals_direction_etf_leverage(x: pd.DataFrame, mkt_up: np.ndarray, mkt_pct: np.ndarray) -> dict:
    """KODEX 레버리지: K200 > MA248 +2% 진입, -2% 이하 상태 시 청산"""
    ent = _b(mkt_pct > 0.02)
    ent = ent & ~_b(np.roll(ent, 1))
    ex = _b(mkt_pct < -0.02)
    return _common_rules(x, ent, ex)


def signals_direction_etf_inverse(x: pd.DataFrame, mkt_up: np.ndarray, mkt_pct: np.ndarray) -> dict:
    """KODEX 인버스: K200 < MA248 -2% 진입, +2% 이상 상태 시 청산"""
    ent = _b(mkt_pct < -0.02)
    ent = ent & ~_b(np.roll(ent, 1))
    ex = _b(mkt_pct > 0.02)
    return _common_rules(x, ent, ex)


# ────────────────────────── 레지스트리 ──────────────────────────

STRATEGY_SIGNALS: dict[str, Callable] = {
    "testa":           signals_testa,
    "ma_cross":        signals_ma_cross,
    "rsi":             signals_rsi,
    "volume_breakout": signals_volume_breakout,
    "momentum":        signals_momentum,
    "canslim":         signals_canslim,
    "sepa":            signals_sepa,
    "darvas":          signals_darvas,
    "connors":         signals_connors,
    "ma_golden_align": signals_ma_golden_align,
}

DIRECTION_ETF_CODES = {
    "122630": ("KODEX 레버리지", signals_direction_etf_leverage),
    "114800": ("KODEX 인버스",   signals_direction_etf_inverse),
}
