"""
advisor 전용 pykrx 데이터 백필

engine_v3/stockdata/ohlcv.csv.gz 와 engine_v3/k200.csv 를
패널 마지막 날짜 다음 영업일부터 어제까지 pykrx 로 채운다.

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
K200_INDEX_CODE = "1028"  # pykrx KOSPI200 지수 코드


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


def fetch_day_universe(d: date, universe: dict[str, str]) -> pd.DataFrame:
    """특정일 KOSPI/KOSDAQ 전종목 OHLCV 중 유니버스만."""
    from pykrx import stock
    ymd = d.strftime("%Y%m%d")
    pieces = []
    for market in ("KOSPI", "KOSDAQ"):
        try:
            df = stock.get_market_ohlcv(ymd, market=market)
        except Exception as e:
            logger.exception(f"pykrx get_market_ohlcv {market} {ymd} 실패: {e}")
            continue
        if df is None or df.empty:
            continue
        df = df.reset_index().rename(columns={
            "티커": "code",
            "시가": "open", "고가": "high", "저가": "low", "종가": "close",
            "거래량": "volume",
        })
        df["code"] = df["code"].astype(str).str.zfill(6)
        df = df[df["code"].isin(universe)]
        pieces.append(df[["code", "open", "high", "low", "close", "volume"]])
    if not pieces:
        return pd.DataFrame()
    out = pd.concat(pieces, ignore_index=True)
    out["date"] = pd.Timestamp(d)
    out["name"] = out["code"].map(universe).fillna("")
    return out[["code", "name", "date", "open", "high", "low", "close", "volume"]]


def fetch_k200_range(start: date, end: date) -> pd.DataFrame:
    """KOSPI200 지수 OHLC 범위 조회."""
    from pykrx import stock
    df = stock.get_index_ohlcv(start.strftime("%Y%m%d"), end.strftime("%Y%m%d"), K200_INDEX_CODE)
    if df is None or df.empty:
        return pd.DataFrame()
    df = df.reset_index().rename(columns={
        "날짜": "date", "시가": "open", "고가": "high", "저가": "low", "종가": "close",
    })
    df["date"] = pd.to_datetime(df["date"])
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
        # 어제 KST
        from datetime import timezone
        now_utc = datetime.now(timezone.utc)
        kst_today = (now_utc + timedelta(hours=9)).date()
        end = kst_today - timedelta(days=1)

    if start > end:
        logger.info(f"nothing to fetch: start {start} > end {end}")
        return 0

    bdays = _business_days(start, end)
    logger.info(f"datafeed: {start} ~ {end}  영업일 {len(bdays)}일")

    universe = load_universe()
    logger.info(f"universe: {len(universe)}종목")

    # 종목 OHLCV 일별 수집
    all_pieces = []
    for d in bdays:
        df = fetch_day_universe(d, universe)
        if df.empty:
            logger.info(f"  {d}: 데이터 없음 (공휴일 가능성)")
            continue
        logger.info(f"  {d}: {len(df)}종목 수집")
        all_pieces.append(df)
    if all_pieces:
        new_ohlcv = pd.concat(all_pieces, ignore_index=True)
        write_ohlcv_merge(new_ohlcv)
    else:
        logger.warning("종목 OHLCV 수집 0건")

    # K200 지수 범위 수집
    k200 = fetch_k200_range(start, end)
    if not k200.empty:
        logger.info(f"  k200: {len(k200)}일 수집")
        write_k200_merge(k200)

    # panel.pkl 재빌드
    rebuild_panel()
    logger.info("datafeed 완료")
    return 0


if __name__ == "__main__":
    sys.exit(main())
