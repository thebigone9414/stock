"""
9개 전략 매수 체크 — engine_v3 panel 위에서 벡터화 로직으로 포팅
각 함수는 (snap, panel, k200, as_of) 받아 매수 후보 [(code, score, meta)] 반환 (score 내림차순)

snap: panel_today() 결과 (code index, 당일 지표 flat)
panel: 전체 MultiIndex panel
k200: KOSPI200 지수 일별 (date index)
as_of: pd.Timestamp 기준일
"""
from __future__ import annotations

from typing import Callable

import numpy as np
import pandas as pd


# ────────────────────────── 테스타 눌림목 매매법 (5/25/75) ──────────────────────────

def check_testa(snap: pd.DataFrame, panel: pd.DataFrame, k200: pd.DataFrame, as_of) -> list[tuple[str, float, dict]]:
    """테스타 눌림목 매매

    매수:
      - 5MA > 25MA > 75MA (정배열)
      - 75MA 머리가 위 (10일 전보다 위)
      - 전일 C < 5MA, 당일 C >= 5MA (5일선 위로 복귀 마감)
    손절가: 전일까지 5일 저가 (눌림 저점)
    익절가: C + 3×(C - 손절가) — 손익비 1:3
    """
    out = []
    for code in snap.index:
        g = panel.loc[code]
        if len(g) < 80:
            continue
        C = g["C"]
        L = g["L"]
        ma5 = C.rolling(5, min_periods=1).mean()
        ma25 = C.rolling(25, min_periods=1).mean()
        ma75 = C.rolling(75, min_periods=1).mean()

        O_arr = g["O"]
        c_t = C.iloc[-1]; c_t1 = C.iloc[-2]
        o_t = O_arr.iloc[-1]
        ma5_t = ma5.iloc[-1]; ma5_t1 = ma5.iloc[-2]
        ma25_t = ma25.iloc[-1]
        ma75_t = ma75.iloc[-1]
        ma75_t10 = ma75.iloc[-11] if len(ma75) > 10 else np.nan

        if any(np.isnan(v) for v in [ma5_t, ma5_t1, ma25_t, ma75_t, ma75_t10, o_t]):
            continue
        # 1) 정배열
        if not (ma5_t > ma25_t > ma75_t):
            continue
        # 2) 75MA 머리 위
        if not (ma75_t > ma75_t10):
            continue
        # 3) 5일선 위로 복귀 마감 + 당일 양봉 ("힘 있는 복귀" 확인)
        if not (c_t1 < ma5_t1 and c_t >= ma5_t and c_t > o_t):
            continue

        # 손절가 = 전일까지 5일 저가 (눌림 저점)
        stop = float(L.iloc[-6:-1].min()) if len(L) >= 6 else float(L.iloc[-5:].min())
        if stop >= c_t:
            continue
        risk = c_t - stop

        # 최종 익절가: 손익비 1:3
        final_target = c_t + 3 * risk
        final_target = min(final_target, c_t * 1.40)
        final_target = max(final_target, c_t * 1.05)
        rr = (final_target - c_t) / risk

        # 1차 익절 (절반): 직전 고점 (= 왼쪽 벽) — 최근 60일 최고 종가
        H = g["H"]
        hh60 = float(H.iloc[-61:-1].max()) if len(H) >= 61 else float(H.iloc[-30:-1].max() if len(H) > 30 else c_t * 1.10)
        # 매수가 위에 있어야 유효. 아니면 최종의 절반 지점으로 대체
        if hh60 > c_t * 1.02:
            half_target = hh60
            half_source = "직전 고점(60일)"
        else:
            half_target = c_t + 1.5 * risk
            half_source = "1:1.5 (고점 없음)"
        # 최종 익절보다 위면 보정
        half_target = min(half_target, final_target)

        ma75_up_pct = (ma75_t / ma75_t10 - 1)
        score = rr + max(ma75_up_pct, 0) * 2

        out.append((code, float(score), {
            "조건": "테스타: 5>25>75 + 75↑ + 5일선 복귀",
            "매수가": f"{c_t:,.0f}",
            "손절가": f"{stop:,.0f}  ({(stop / c_t - 1) * 100:+.1f}%)",
            "1차 익절(½)": f"{half_target:,.0f}  ({(half_target / c_t - 1) * 100:+.1f}%)  ← {half_source}",
            "최종 익절": f"{final_target:,.0f}  ({(final_target / c_t - 1) * 100:+.1f}%)  ← 손익비 1:{rr:.1f}",
            "75MA↑": f"{ma75_up_pct * 100:+.2f}%",
            "매매팁": "1차 익절 시 절반 매도 → 나머지는 최종 익절까지 보유",
        }))
    return sorted(out, key=lambda x: -x[1])


# ────────────────────────── Group A: 가벼운 당일 조건 ──────────────────────────

def check_ma_cross(snap: pd.DataFrame, panel: pd.DataFrame, k200: pd.DataFrame, as_of) -> list[tuple[str, float, dict]]:
    """S2: 5MA가 21MA를 상향돌파 (전일 ma5 ≤ ma21, 당일 ma5 > ma21) + ma62 상승"""
    out = []
    for code, row in snap.iterrows():
        g = panel.loc[code]
        if len(g) < 25:
            continue
        ma5_prev = g["ma5"].iloc[-2] if len(g) >= 2 else np.nan
        ma21_prev = g["ma21"].iloc[-2] if len(g) >= 2 else np.nan
        ma5 = row["ma5"]; ma21 = row["ma21"]; sl62 = row["sl62"]
        if np.isnan(ma5) or np.isnan(ma21) or np.isnan(ma5_prev) or np.isnan(ma21_prev):
            continue
        # 상향돌파 && 62MA 상승
        if (ma5 > ma21) and (ma5_prev <= ma21_prev) and (sl62 > 0):
            # 스코어: (ma5/ma21 - 1) + r20 가점
            score = (ma5 / ma21 - 1) + max(row.get("r20", 0) or 0, 0) * 0.3
            out.append((code, float(score), {
                "조건": "5MA > 21MA 상향돌파 + 62MA 상승",
                "ma5": round(ma5, 2),
                "ma21": round(ma21, 2),
                "r20": f"{(row.get('r20', 0) or 0) * 100:.1f}%",
            }))
    return sorted(out, key=lambda x: -x[1])


def check_rsi(snap: pd.DataFrame, panel: pd.DataFrame, k200: pd.DataFrame, as_of) -> list[tuple[str, float, dict]]:
    """RSI(14) < 30 & 전일 ≥ 30 종가(=당일 하향돌파 RSI 과매도 초입) — 반등 역추세"""
    out = []
    for code, row in snap.iterrows():
        g = panel.loc[code]
        if len(g) < 20:
            continue
        rsi_today = row["rsi"]
        rsi_prev = g["rsi"].iloc[-2] if len(g) >= 2 else np.nan
        if np.isnan(rsi_today) or rsi_today >= 30:
            continue
        # 과매도 영역 진입 (전일 ≥30 → 당일 <30) 혹은 이미 과매도 상태의 반전 (당일 C>O)
        is_entry = (not np.isnan(rsi_prev) and rsi_prev >= 30) or (row["C"] > row["O"])
        if not is_entry:
            continue
        # 스코어: 30 - rsi 크기 (더 과매도일수록 매수)
        score = 30 - rsi_today
        out.append((code, float(score), {
            "조건": "RSI(14) < 30 과매도",
            "rsi": round(rsi_today, 1),
            "C_vs_O": "양봉" if row["C"] > row["O"] else "음봉",
        }))
    return sorted(out, key=lambda x: -x[1])


def check_volume_breakout(snap: pd.DataFrame, panel: pd.DataFrame, k200: pd.DataFrame, as_of) -> list[tuple[str, float, dict]]:
    """당일 C가 전일까지의 hh20 돌파 + 거래량 1.5배 이상"""
    out = []
    for code, row in snap.iterrows():
        g = panel.loc[code]
        if len(g) < 22:
            continue
        hh20_prev = g["hh20"].iloc[-2] if len(g) >= 2 else np.nan
        if np.isnan(hh20_prev):
            continue
        if row["C"] > hh20_prev and row["vr"] > 1.5:
            score = (row["C"] / hh20_prev - 1) + (row["vr"] - 1.5) * 0.1
            out.append((code, float(score), {
                "조건": "20일 고가 돌파 + 거래량 1.5배",
                "hh20_prev": round(hh20_prev, 2),
                "C": round(row["C"], 2),
                "vr": f"{row['vr']:.2f}배",
            }))
    return sorted(out, key=lambda x: -x[1])


def check_momentum(snap: pd.DataFrame, panel: pd.DataFrame, k200: pd.DataFrame, as_of, top_n: int = 30) -> list[tuple[str, float, dict]]:
    """20일 수익률 상위 top_n + r60>0 (중기 상승 유지) + 당일 ma5>ma21"""
    out = []
    # 조건 통과 후보군
    for code, row in snap.iterrows():
        if np.isnan(row.get("r20", np.nan)) or np.isnan(row.get("r60", np.nan)):
            continue
        if row["r20"] > 0 and row["r60"] > 0 and row["ma5"] > row["ma21"]:
            score = row["r20"]
            out.append((code, float(score), {
                "조건": "20일 수익률 상위 + 60일 +",
                "r20": f"{row['r20'] * 100:.1f}%",
                "r60": f"{row['r60'] * 100:.1f}%",
            }))
    out = sorted(out, key=lambda x: -x[1])[:top_n]
    return out


# ────────────────────────── Group B: 복잡 조건 포팅 ──────────────────────────

def _k200_market_up(k200: pd.DataFrame, period: int = 248) -> bool:
    """KOSPI200 종가 > period-MA 인지 (기본 248선)"""
    if len(k200) < period:
        return True  # 데이터 부족 시 보수적으로 up
    ma = k200["close"].rolling(period).mean().iloc[-1]
    return float(k200["close"].iloc[-1]) > float(ma)


def check_canslim(snap: pd.DataFrame, panel: pd.DataFrame, k200: pd.DataFrame, as_of) -> list[tuple[str, float, dict]]:
    """CANSLIM 간소판: N(52주 신고가 근처) · S(거래량) · L(60일 +30% RS) · M(시장 상승)
    원본은 재무(EPS/ROE) 필요하지만 engine_v3 panel 재무 없음 → 가격·거래량 기반으로 간소화."""
    out = []
    market_up = _k200_market_up(k200, period=248)
    if not market_up:
        return out  # M 실패: 시장 하락장이면 매수 없음
    for code, row in snap.iterrows():
        g = panel.loc[code]
        if len(g) < 252:
            continue
        hh252 = row.get("hh252", np.nan)
        if np.isnan(hh252) or hh252 <= 0:
            continue
        # N: 52주 신고가의 92% 이상
        n_cond = row["C"] >= hh252 * 0.92
        # S: 거래량 1.5배 이상
        s_cond = row.get("vr", 0) > 1.5
        # L: 60일 수익률 +20% 이상 (RS 리더십)
        l_cond = (not np.isnan(row.get("r60", np.nan))) and row["r60"] > 0.20
        if n_cond and s_cond and l_cond:
            score = (row["C"] / hh252) + row["r60"] * 0.5
            out.append((code, float(score), {
                "조건": "N(52주고 근접) + S(거래량) + L(RS>+20%) + M(시장 ↑)",
                "C/52wH": f"{row['C'] / hh252 * 100:.1f}%",
                "vr": f"{row['vr']:.2f}배",
                "r60": f"{row['r60'] * 100:.1f}%",
            }))
    return sorted(out, key=lambda x: -x[1])


def check_sepa(snap: pd.DataFrame, panel: pd.DataFrame, k200: pd.DataFrame, as_of) -> list[tuple[str, float, dict]]:
    """SEPA/VCP 간소판: Minervini Trend Template T1~T7 + VCP(변동성 수축) + 돌파"""
    out = []
    for code, row in snap.iterrows():
        g = panel.loc[code]
        if len(g) < 252:
            continue
        C = row["C"]; ma5 = row["ma5"]; ma21 = row["ma21"]; ma62 = row["ma62"]; ma248 = row["ma248"]
        hh252 = row.get("hh252", np.nan); ll252 = g["ll55"].iloc[-1]  # 근사: 55일 저가
        if any(np.isnan(v) for v in (C, ma5, ma21, ma62, ma248, hh252)):
            continue
        # 정배열
        t1 = C > ma21 > ma62 > ma248
        # ma62 상승
        t2 = row["sl62"] > 0
        # ma248 상승 (sl248 대용)
        t3 = row["sl248"] > 0
        # C > ma248
        t4 = C > ma248
        # 52주 고점 25% 내
        t5 = C >= hh252 * 0.75
        # 52주 저점에서 30% 이상
        t6 = (not np.isnan(ll252)) and C > ll252 * 1.30
        if not (t1 and t2 and t3 and t4 and t5 and t6):
            continue
        # VCP: atrq 낮음 (변동성 압축)
        if row.get("atrq", 1.0) > 0.4:
            continue
        # 돌파: hh55 신고가 근접
        hh55 = row.get("hh55", np.nan)
        if np.isnan(hh55) or C < hh55 * 0.98:
            continue
        score = (C / hh252) + (1 - row["atrq"]) * 0.3
        out.append((code, float(score), {
            "조건": "Minervini T1~T7 + VCP + hh55 근접",
            "C/52wH": f"{C / hh252 * 100:.1f}%",
            "atrq": f"{row['atrq']:.2f}",
            "ma정배열": "5>21>62>248",
        }))
    return sorted(out, key=lambda x: -x[1])


def check_darvas(snap: pd.DataFrame, panel: pd.DataFrame, k200: pd.DataFrame, as_of) -> list[tuple[str, float, dict]]:
    """Darvas Box: 좁은 20일 박스(<15%) 상단 돌파 + 거래량 1.5배 + KOSPI200 > MA65"""
    out = []
    if not _k200_market_up(k200, period=65):
        return out
    for code, row in snap.iterrows():
        g = panel.loc[code]
        if len(g) < 22:
            continue
        hh20_prev = g["hh20"].iloc[-2] if len(g) >= 2 else np.nan
        ll20_prev = g["ll20"].iloc[-2] if len(g) >= 2 else np.nan
        if np.isnan(hh20_prev) or np.isnan(ll20_prev) or ll20_prev <= 0:
            continue
        box_width = (hh20_prev - ll20_prev) / ll20_prev
        if box_width > 0.15:
            continue
        if row["C"] > hh20_prev and row.get("vr", 0) > 1.5:
            score = row["vr"] * (1.0 - box_width)
            out.append((code, float(score), {
                "조건": "좁은 박스(<15%) 상단 돌파 + 거래량 1.5배",
                "박스폭": f"{box_width * 100:.1f}%",
                "C/hh20": f"{row['C'] / hh20_prev * 100:.1f}%",
                "vr": f"{row['vr']:.2f}배",
            }))
    return sorted(out, key=lambda x: -x[1])


def _rsi_connors(series: pd.Series, period: int = 2) -> pd.Series:
    """Connors RSI(2) — Wilder RSI with period=2"""
    delta = series.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def check_connors(snap: pd.DataFrame, panel: pd.DataFrame, k200: pd.DataFrame, as_of) -> list[tuple[str, float, dict]]:
    """Connors RSI(2) < 10 + C > MA248 — 시장 필터 제거 (종목별 추세로 충분)"""
    out = []
    for code, row in snap.iterrows():
        g = panel.loc[code]
        if len(g) < 20:
            continue
        rsi2 = _rsi_connors(g["C"], period=2).iloc[-1]
        if np.isnan(rsi2) or rsi2 >= 10:
            continue
        # 추세 필터: ma248 위
        if np.isnan(row["ma248"]) or row["C"] < row["ma248"]:
            continue
        score = 10 - rsi2
        out.append((code, float(score), {
            "조건": "Connors RSI(2) < 10 + C>MA248",
            "rsi2": round(rsi2, 2),
            "C/ma248": f"{row['C'] / row['ma248'] * 100:.1f}%",
        }))
    return sorted(out, key=lambda x: -x[1])


def check_ma_golden_align(snap: pd.DataFrame, panel: pd.DataFrame, k200: pd.DataFrame, as_of) -> list[tuple[str, float, dict]]:
    """5/21/62/248 정배열 유지 중 당일 ma5 vs ma21 가까워진 종목 (재진입 기회)
    engine_v3 panel 엔 ma20/ma21/ma62/ma248 존재. ma120 없음 → 62를 중기로 대체.
    조건: ma5 > ma21 > ma62 > ma248 (정배열) + C > ma5 + ma21 상승 (sl62대용은 sl62>0 사용)"""
    out = []
    for code, row in snap.iterrows():
        C = row["C"]; ma5 = row["ma5"]; ma21 = row["ma21"]; ma62 = row["ma62"]; ma248 = row["ma248"]
        if any(np.isnan(v) for v in (C, ma5, ma21, ma62, ma248)):
            continue
        align = (ma5 > ma21) and (ma21 > ma62) and (ma62 > ma248) and (C > ma5)
        if not align:
            continue
        if row["sl62"] <= 0 or row["sl248"] <= 0:
            continue
        # 스코어: ma5/ma21 이격이 작을수록(=최근 정렬) 높은 점수
        gap = ma5 / ma21 - 1
        score = max(0.03 - abs(gap - 0.015), 0)  # ~1.5% 이격 근처 최대
        out.append((code, float(score), {
            "조건": "5>21>62>248 정배열 + ma62·248 상승",
            "ma5/ma21": f"+{gap * 100:.2f}%",
            "r20": f"{(row.get('r20', 0) or 0) * 100:.1f}%",
        }))
    return sorted(out, key=lambda x: -x[1])


# ────────────────────────── Group C: 레짐 기반 방향 ETF ──────────────────────────

ETF_LEVERAGE = "122630"   # KODEX 레버리지 (KOSPI200 2배 롱)
ETF_INVERSE  = "114800"   # KODEX 인버스  (KOSPI200 숏)


def check_direction_etf(snap: pd.DataFrame, panel: pd.DataFrame, k200: pd.DataFrame, as_of) -> list[tuple[str, float, dict]]:
    """레짐 기반 방향 ETF 매수.
      K200 > MA248 (상승)          → KODEX 레버리지 매수
      K200 < MA248 (하락)          → KODEX 인버스  매수 (지수 하락 시 상승)
      |K200/MA248 - 1| < 2% (횡보) → 신호 X
    """
    out = []
    if len(k200) < 248:
        return out
    C = k200["close"].astype(float)
    ma248 = C.rolling(248).mean().iloc[-1]
    last_c = float(C.iloc[-1])
    if ma248 <= 0 or np.isnan(ma248):
        return out
    pct = last_c / float(ma248) - 1

    # 20일 기울기 (추세 가속 확인용)
    r20_k200 = (C.iloc[-1] / C.iloc[-21] - 1) if len(C) >= 21 else 0.0

    if pct > 0.02:
        code, name = ETF_LEVERAGE, "KODEX 레버리지"
        direction = "상승"
    elif pct < -0.02:
        code, name = ETF_INVERSE, "KODEX 인버스"
        direction = "하락"
    else:
        return out  # 횡보 ±2% 는 X

    # ETF 는 가격 필터(2000원)에 안 걸리도록 snap 대신 panel 직접 조회
    all_codes = panel.index.get_level_values("code").unique()
    if code not in all_codes:
        return out
    etf_last = panel.loc[code].iloc[-1]
    etf_price = float(etf_last["C"]) if not np.isnan(etf_last["C"]) else None

    # 스코어: 레짐 이탈 폭 × 추세 가속 가중
    accel = 1.0 + (abs(r20_k200) * 0.5 if (direction == "상승") == (r20_k200 > 0) else -0.2)
    score = max(abs(pct) * accel, 0.0)

    meta = {
        "조건": f"K200 {direction} 레짐 ({pct * 100:+.2f}%)",
        "K200": f"{last_c:.2f}",
        "MA248": f"{float(ma248):.2f}",
        "K200 20일": f"{r20_k200 * 100:+.2f}%",
        "방향": direction,
    }
    if etf_price is not None:
        meta["ETF 종가"] = f"{etf_price:,.0f}원"
    out.append((code, float(score), meta))
    return out


# ────────────────────────── 레지스트리 ──────────────────────────

STRATEGY_CHECKS: dict[str, Callable] = {
    "testa":           check_testa,
    "ma_cross":        check_ma_cross,
    "rsi":             check_rsi,
    "volume_breakout": check_volume_breakout,
    "momentum":        check_momentum,
    "canslim":         check_canslim,
    "sepa":            check_sepa,
    "darvas":          check_darvas,
    "connors":         check_connors,
    "ma_golden_align": check_ma_golden_align,
    "direction_etf":   check_direction_etf,
}
