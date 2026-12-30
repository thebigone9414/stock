#!/usr/bin/env python3
"""
engine_v3/stockdata/ohlcv.csv.gz 전체 재다운로드 (FDR 수정주가)

배경: 2026-12-30 심텍(036710) 추천 가격 7,530원 vs 실제 98,600원 (13배 차이).
     원인: 기존 pykrx 기반 10년치 데이터가 수정주가 미적용 → 액면병합/분할 이력
     종목 전부 과거 원본 가격. FDR(Naver)로 수정주가 전면 재수집하여 치유.

소스: KOSPI200 + KOSDAQ150 + KODEX 레버리지/인버스
기간: 10년
저장: engine_v3/stockdata/ohlcv.csv.gz (덮어쓰기)
"""
from __future__ import annotations
import json, sys, time
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
from loguru import logger

ROOT = Path(__file__).parent.parent
KOSPI_CACHE = ROOT / "data" / "kospi200_cache.json"
KOSDAQ_CACHE = ROOT / "data" / "kosdaq150_cache.json"
OUT_GZ = ROOT / "engine_v3" / "stockdata" / "ohlcv.csv.gz"
EXTRA_CODES = {"122630": "KODEX 레버리지", "114800": "KODEX 인버스"}


def load_universe() -> dict[str, str]:
    out: dict[str, str] = {}
    for p in (KOSPI_CACHE, KOSDAQ_CACHE):
        with open(p, "r", encoding="utf-8") as f:
            for s in json.load(f).get("stocks", []):
                code = s.get("code")
                name = s.get("name", code)
                if code:
                    out[str(code).zfill(6)] = name
    out.update(EXTRA_CODES)
    return out


def fetch_one(code: str, name: str, start: date, end: date, fdr) -> pd.DataFrame:
    """FDR 수정주가 일봉. 실패 시 빈 DataFrame."""
    try:
        df = fdr.DataReader(code, start, end + timedelta(days=1))
    except Exception as e:
        logger.warning(f"  {code} {name} 실패: {type(e).__name__}: {e}")
        return pd.DataFrame()
    if df is None or len(df) == 0:
        return pd.DataFrame()
    df = df.reset_index()
    df.columns = [c.lower() for c in df.columns]
    if "date" not in df.columns:
        df = df.rename(columns={df.columns[0]: "date"})
    df["date"] = pd.to_datetime(df["date"])
    df = df[df["date"].dt.weekday < 5]
    cols_in = [c for c in ["open", "high", "low", "close", "volume"] if c in df.columns]
    if len(cols_in) < 4:
        return pd.DataFrame()
    df["code"] = code
    df["name"] = name
    return df[["code", "name", "date", "open", "high", "low", "close", "volume"]].copy()


def main():
    import FinanceDataReader as fdr
    universe = load_universe()
    end = date.today()
    start = end - timedelta(days=365 * 10 + 30)
    logger.info(f"재다운로드 범위: {start} ~ {end}  대상 {len(universe)} 종목")

    pieces = []
    for i, (code, name) in enumerate(universe.items(), 1):
        df = fetch_one(code, name, start, end, fdr)
        if not df.empty:
            pieces.append(df)
        if i % 25 == 0 or i == len(universe):
            logger.info(f"  진행 {i}/{len(universe)}  수집행수={sum(len(p) for p in pieces):,}")
        time.sleep(0.05)  # Naver 과도호출 방지

    if not pieces:
        logger.error("수집 결과 없음 — 중단")
        sys.exit(1)

    full = pd.concat(pieces, ignore_index=True)
    # 중복 (code, date) 제거 — 마지막 유지
    full = full.drop_duplicates(subset=["code", "date"], keep="last").sort_values(["code", "date"])
    logger.info(f"최종 {len(full):,}행 · {full['code'].nunique()} 종목 · {full['date'].min().date()} ~ {full['date'].max().date()}")

    OUT_GZ.parent.mkdir(parents=True, exist_ok=True)
    full.to_csv(OUT_GZ, index=False, compression="gzip")
    logger.info(f"저장: {OUT_GZ}  ({OUT_GZ.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
