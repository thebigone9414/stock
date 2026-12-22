"""
메타 선별기 — 전략 1개 + 종목 1개 pick

최종 스코어: backtest_score × regime_fit
 · 당일 신호 없는 전략은 후보에서 제외
 · 동점 시 (당일 신호 종목 수 많은 전략 → id 사전순)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from loguru import logger

from advisor.common import CACHE_DIR
from advisor.market_regime import Regime
from advisor.signal_collector import StrategyCandidates


@dataclass
class StrategyScore:
    strategy_id: str
    name: str
    long_name: str
    group: str
    backtest: float       # Phase 1: 균등 1.0
    regime_fit: float
    has_signal: bool
    signal_count: int
    final: float
    top1_code: Optional[str] = None
    top1_meta: dict = field(default_factory=dict)


@dataclass
class SelectionResult:
    winner: Optional[StrategyScore]
    ranking: list[StrategyScore]   # final 내림차순
    regime: Regime

    @property
    def pick_code(self) -> Optional[str]:
        return self.winner.top1_code if self.winner else None

    @property
    def pick_name(self) -> str:
        if self.winner and "name" in self.winner.top1_meta:
            return self.winner.top1_meta["name"]
        return ""


def _load_backtest_scores() -> tuple[dict[str, float], dict]:
    """advisor/cache/strategy_scores.json 에서 백테스트 점수 로드.
    없으면 ({}, {}) — 그 경우 initial_score_uniform fallback"""
    from advisor.backtest_scorer import load_strategy_scores
    return load_strategy_scores(CACHE_DIR / "strategy_scores.json")


def select(
    results: list[StrategyCandidates],
    regime: Regime,
    cfg: dict,
) -> SelectionResult:
    """전 전략 결과와 레짐으로 1 전략 pick

    backtest_score = cache 에 있으면 그 값, 없으면 initial_score_uniform
    regime_fit    = cfg['regime_fit'][strategy_id][regime.label]
    final         = backtest_score × regime_fit × (당일 신호 유무)
    """
    rfit = cfg.get("regime_fit", {})
    uniform = cfg.get("initial_score_uniform", 1.0)
    bt_scores, bt_meta = _load_backtest_scores()
    if bt_scores:
        logger.info(f"select: 백테스트 점수 cache 로드 ({bt_meta.get('generated_at', '')})")
    else:
        logger.info("select: 백테스트 cache 없음 → 균등가중 fallback")

    scores: list[StrategyScore] = []
    for sc in results:
        fit_map = rfit.get(sc.strategy_id, {})
        fit = float(fit_map.get(regime.label, 1.0))
        bt = float(bt_scores.get(sc.strategy_id, uniform))
        final = bt * fit if sc.has_signal else 0.0
        top1 = sc.top1
        scores.append(StrategyScore(
            strategy_id=sc.strategy_id,
            name=sc.name,
            long_name=sc.long_name,
            group=sc.group,
            backtest=bt,
            regime_fit=fit,
            has_signal=sc.has_signal,
            signal_count=len(sc.candidates),
            final=final,
            top1_code=top1[0] if top1 else None,
            top1_meta={**(top1[2] if top1 else {}), "score": top1[1] if top1 else 0.0},
        ))

    # 정렬: final 내림차순 → 신호수 내림차순 → id 사전순
    scores.sort(key=lambda s: (-s.final, -s.signal_count, s.strategy_id))

    # winner: final > 0 인 첫 전략
    winner = next((s for s in scores if s.final > 0 and s.has_signal), None)
    if winner is None:
        logger.warning("select: 당일 매수 신호 발생 전략 없음")
    else:
        logger.info(
            f"select → {winner.name} ({winner.strategy_id}) "
            f"final={winner.final:.3f}  pick={winner.top1_code} {winner.top1_meta.get('name', '')}"
        )
    return SelectionResult(winner=winner, ranking=scores, regime=regime)
