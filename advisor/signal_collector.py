"""
9개 전략을 당일 패널에 돌려 전략별 매수 후보를 수집
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import pandas as pd
from loguru import logger

from advisor.common import load_config, load_k200, load_panel, panel_today, universe_filter
from advisor.datafeed import load_universe
from advisor.strategies import STRATEGY_CHECKS


@dataclass
class StrategyCandidates:
    strategy_id: str
    name: str
    long_name: str
    group: str
    candidates: list[tuple[str, float, dict]] = field(default_factory=list)
    # candidates: [(code, score, meta_dict)] 내림차순

    @property
    def has_signal(self) -> bool:
        return len(self.candidates) > 0

    @property
    def top1(self) -> Optional[tuple[str, float, dict]]:
        return self.candidates[0] if self.candidates else None


def collect_signals(
    panel: Optional[pd.DataFrame] = None,
    k200: Optional[pd.DataFrame] = None,
    cfg: Optional[dict] = None,
    as_of=None,
) -> tuple[list[StrategyCandidates], pd.Timestamp]:
    """전 전략 당일 신호 수집.

    반환: (리스트[StrategyCandidates], 기준일 Timestamp)
    """
    if cfg is None:
        cfg = load_config()
    if panel is None:
        panel = load_panel()
    if k200 is None:
        k200 = load_k200()

    snap, as_of_ts = panel_today(panel, as_of)
    snap = universe_filter(snap, cfg)
    universe_names = load_universe()  # kosdaq150/kospi200 cache 가 네이밍의 source of truth
    logger.info(f"collect_signals: 기준일={as_of_ts.date()}  유니버스={len(snap)}종목")

    results: list[StrategyCandidates] = []
    for s in cfg["strategies"]:
        sid = s["id"]
        check = STRATEGY_CHECKS.get(sid)
        if check is None:
            logger.warning(f"  skip {sid}: 체크 함수 없음")
            continue
        try:
            cands = check(snap, panel, k200, as_of_ts)
        except Exception as e:
            logger.exception(f"  {sid} 체크 실패: {e}")
            cands = []
        # 종목명 보강 — universe cache (kosdaq150/kospi200.json) 우선, 없으면 panel
        enriched: list[tuple[str, float, dict]] = []
        for code, score, meta in cands:
            name = universe_names.get(str(code).zfill(6))
            if not name and code in panel.index.get_level_values("code"):
                name = panel.loc[code, "name"].iloc[-1]
            enriched.append((code, score, {"name": name or "", **meta}))
        sc = StrategyCandidates(
            strategy_id=sid,
            name=s["name"],
            long_name=s["long_name"],
            group=s.get("group", ""),
            candidates=enriched,
        )
        logger.info(f"  {sid:20s}  {len(enriched):3d}건 후보")
        results.append(sc)

    return results, as_of_ts
