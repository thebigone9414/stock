"""
advisor 전용 FinanceDataReader 데이터 백필

engine_v3/stockdata/ohlcv.csv.gz 와 engine_v3/k200.csv 를
패널 마지막 날짜 다음 영업일부터 어제까지 FDR 로 채운다.

pykrx 1.2.10 이 KRX 응답 포맷 변경 미대응으로 '시가/고가/저가/종가' KeyError
를 내는 상태라 FDR (finance-datareader) 를 1차 수집 소스로 사용한다.

실행:
  python -m advisor.datafeed              # panel last_date 다음부터 어제까지
  python -m advisor.datafeed --since 2026-10-13
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
from loguru import logger

from advisor.common import ROOT, load_panel

UNIVERSE_SOURCES = [
    ROOT / "data" / "kospi200_cache.json",
    ROOT / "data" / "kosdaq150_cache.json",
]
# ETF 2종 (KODEX 레버리지 / KODEX 인버스)
EXTRA_CODES = {"122630": "KODEX 레버리지", "114800": "KODEX 인버스"}

OHLCV_GZ = ROOT / "engine_v3" / "stockdata" / "ohlcv.csv.gz"
K200_CSV = ROOT / "engine_v3" / "k200.csv"
K200_INDEX_CODE = "KS200"  # FDR KOSPI200 지수 심볼


def load_universe() -> dict[str, str]:
    out: dict[str, str] = {}
    for p in UNIVERSE_SOURCES:
        if not p.exists():
            logger.warning(f"missing universe file: {p}")
            continue
        with open(p, "r", encoding="utf-8") as f:
            for s in json.load(f).get("stocks", []):
                code = s.get("code")
                name = s.get("name", code)
                if code:
                    out[str(code).zfill(6)] = name
    out.update(EXTRA_CODES)
    return out


def _business_days(start: date, end: date) -> list[date]:
    """start~end (포함) 영업일(월~금)만. KRX 공휴일 제외는 pykrx 조회로 자연스럽게."""
    out = []
    d = start
    while d <= end:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def _fdr(symbol: str, start: date, end: date):
    """FDR DataReader 호출, 실패시 None. end 는 포함(+1일로 넣어 inclusive)."""
    import FinanceDataReader as fdr
    try:
        df = fdr.DataReader(symbol, start, end + timedelta(days=1))
    except Exception as e:
        logger.warning(f"  FDR {symbol} 실패: {type(e).__name__}: {e}")
        return None
    if df is None or len(df) == 0:
        return None
    # FDR 컬럼: Open, High, Low, Close, Volume, Change
    df = df.reset_index()
    df.columns = [c.lower() for c in df.columns]
    if "date" not in df.columns:
        # 첫 컬럼이 날짜
        df = df.rename(columns={df.columns[0]: "date"})
    df["date"] = pd.to_datetime(df["date"])
    return df


def fetch_universe_range(universe: dict[str, str], start: date, end: date) -> pd.DataFrame:
    """유니버스 전종목에 대해 FDR 로 start~end 범위 OHLCV 수집."""
    pieces = []
    total = len(universe)
    for i, (code, name) in enumerate(universe.items(), 1):
        df = _fdr(code, start, end)
        if df is None:
            continue
        # 영업일만 (volume>0 이거나 open/close 존재)
        df = df[df["date"].dt.weekday < 5]
        if "open" not in df.columns or "close" not in df.columns:
            continue
        df["code"] = code
        df["name"] = name
        cols = ["code", "name", "date", "open", "high", "low", "close", "volume"]
        for c in cols:
            if c not in df.columns:
                df[c] = 0
        pieces.append(df[cols])
        if i % 50 == 0 or i == total:
            logger.info(f"  수집 진행 {i}/{total}")
    if not pieces:
        return pd.DataFrame()
    out = pd.concat(pieces, ignore_index=True)
    # 숫자 컬럼 int 강제 안 함 — ohlcv.csv.gz 는 float 허용
    return out


def fetch_k200_range(start: date, end: date) -> pd.DataFrame:
    """KOSPI200 지수 OHLC 범위 조회 (FDR)."""
    df = _fdr(K200_INDEX_CODE, start, end)
    if df is None:
        return pd.DataFrame()
    df = df[df["date"].dt.weekday < 5]
    for c in ("open", "high", "low", "close"):
        if c not in df.columns:
            df[c] = df.get("close", 0)
    return df[["date", "open", "high", "low", "close"]].sort_values("date")


def write_ohlcv_merge(new: pd.DataFrame) -> int:
    """ohlcv.csv.gz 에 머지 (중복 (code,date) 는 교체)."""
    if new.empty:
        return 0
    existing = pd.read_csv(OHLCV_GZ, dtype={"code": str})
    existing["date"] = pd.to_datetime(existing["date"])
    key = set(zip(new["code"], new["date"]))
    before = len(existing)
    existing = existing[~pd.Series(list(zip(existing["code"], existing["date"])), index=existing.index).isin(key)]
    merged = pd.concat([existing, new], ignore_index=True).sort_values(["code", "date"]).reset_index(drop=True)
    merged.to_csv(OHLCV_GZ, index=False, compression="gzip")
    added = len(merged) - before
    logger.info(f"  ohlcv.csv.gz: +{added}행 (누적 {len(merged)})")
    return added


def write_k200_merge(new: pd.DataFrame) -> int:
    """k200.csv 에 머지 (중복 date 교체)."""
    if new.empty:
        return 0
    if K200_CSV.exists():
        existing = pd.read_csv(K200_CSV)
        existing["date"] = pd.to_datetime(existing["date"])
    else:
        existing = pd.DataFrame(columns=["date", "open", "high", "low", "close"])
    before = len(existing)
    existing = existing[~existing["date"].isin(new["date"])]
    merged = pd.concat([existing, new], ignore_index=True).sort_values("date").reset_index(drop=True)
    merged.to_csv(K200_CSV, index=False)
    added = len(merged) - before
    logger.info(f"  k200.csv: +{added}행 (누적 {len(merged)})")
    return added


def rebuild_panel() -> None:
    """stock_lib.build_panel(force=True) 로 panel.pkl 재빌드"""
    sys.path.insert(0, str(ROOT / "engine_v3"))
    from stock_lib import build_panel
    build_panel(force=True)
    logger.info("  panel.pkl rebuilt")


def main(argv=None) -> int:
    logger.remove()
    logger.add(sys.stderr, level="INFO", format="<level>{level: <8}</level> | {message}")

    p = argparse.ArgumentParser(prog="python -m advisor.datafeed")
    p.add_argument("--since", type=str, default=None, help="YYYY-MM-DD, 없으면 panel 마지막일 다음부터")
    p.add_argument("--until", type=str, default=None, help="YYYY-MM-DD, 없으면 어제(KST)")
    args = p.parse_args(argv)

    # 범위 결정
    if args.since:
        start = datetime.strptime(args.since, "%Y-%m-%d").date()
    else:
        panel = load_panel()
        last = panel.index.get_level_values("date").max().date()
        start = last + timedelta(days=1)
    if args.until:
        end = datetime.strptime(args.until, "%Y-%m-%d").date()
    else:
        # 오늘 KST (장 마감 15:30 지나면 당일 종가 이미 FDR 에 들어옴).
        # cron 20:00 KST 는 항상 장 마감 후 → 당일 포함해야 "오늘 기준" 추천.
        # 장 시작 전 수동 트리거 시엔 당일 데이터 없어서 수집 0건으로 넘어감.
        from datetime import timezone
        now_utc = datetime.now(timezone.utc)
        end = (now_utc + timedelta(hours=9)).date()

    if start > end:
        logger.info(f"nothing to fetch: start {start} > end {end}")
        return 0

    logger.info(f"datafeed: {start} ~ {end}  (FDR 범위 수집)")

    universe = load_universe()
    logger.info(f"universe: {len(universe)}종목")

    # 종목 OHLCV 범위 수집 (symbol × range)
    new_ohlcv = fetch_universe_range(universe, start, end)
    if not new_ohlcv.empty:
        logger.info(f"  종목 수집 완료: {len(new_ohlcv)}행 ({new_ohlcv['code'].nunique()}종목)")
        write_ohlcv_merge(new_ohlcv)
    else:
        logger.warning("종목 OHLCV 수집 0건")

    # K200 지수 범위 수집
    k200 = fetch_k200_range(start, end)
    if not k200.empty:
        logger.info(f"  k200: {len(k200)}일 수집")
        write_k200_merge(k200)
    else:
        logger.warning("K200 지수 수집 0건")

    # panel.pkl 재빌드
    rebuild_panel()
    logger.info("datafeed 완료")
    return 0


if __name__ == "__main__":
    sys.exit(main())
