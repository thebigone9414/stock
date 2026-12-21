"""
텔레그램 메시지 포맷 (plain text, no parse_mode)
"""
from __future__ import annotations

from datetime import date

from advisor.market_regime import Regime
from advisor.selector import SelectionResult


_WEEKDAY_KO = ["월", "화", "수", "목", "금", "토", "일"]


def _fmt_meta(meta: dict) -> list[str]:
    """스코어·name 제외 메타만 '  · 키: 값' 형식으로"""
    skip = {"name", "score"}
    lines = []
    for k, v in meta.items():
        if k in skip:
            continue
        lines.append(f"  · {k}: {v}")
    return lines


def format_report(
    sel: SelectionResult,
    as_of: date,
    top_strategy_display: int = 5,
    title_prefix: str = "[종목 추천]",
) -> str:
    wd = _WEEKDAY_KO[as_of.weekday()]
    header = f"{title_prefix} {as_of.strftime('%Y-%m-%d')} ({wd})"
    lines: list[str] = [header, ""]

    # 레짐
    r = sel.regime
    lines.append(
        f"■ 시장 레짐: {r.describe()}"
    )
    lines.append(
        f"  KOSPI200 {r.k200_close:.2f} / MA248 {r.k200_ma:.2f} ({r.pct_above_ma:+.2f}%)"
    )
    lines.append(
        f"  20일 변동성 rank {r.vol_rank_pct:.0f}p"
    )
    lines.append("")

    if sel.winner is None:
        lines.append("■ 오늘 매수 추천 없음 (모든 전략 당일 신호 X 또는 레짐 부적합)")
        lines.append("")
        lines.append("■ 전략별 상태:")
        for s in sel.ranking[:top_strategy_display]:
            tag = "신호O" if s.has_signal else "신호X"
            lines.append(f"  · {s.name:12s} [{tag}  {s.signal_count}건  fit×{s.regime_fit:.2f}]")
        return "\n".join(lines)

    w = sel.winner
    # 메인 추천
    lines.append(f"🎯 {w.top1_code}  {w.top1_meta.get('name', '')}")
    lines.append("")
    lines.append(f"■ 선정 전략: {w.long_name} ({w.strategy_id})")
    lines.extend(_fmt_meta(w.top1_meta))
    lines.append("")

    # 전략 선정 근거
    lines.append("■ 전략 선정 근거")
    lines.append(f"  총 {len(sel.ranking)}개 후보 중 — 현재 레짐 '{r.describe()}'")
    lines.append(f"  최종점수 = 백테스트점수 × 레짐적합도 × (당일 신호 유무)")
    lines.append("")
    for i, s in enumerate(sel.ranking[:top_strategy_display], 1):
        tag = "O" if s.has_signal else "X"
        lines.append(
            f"  {i}위 {s.name:12s}  점수 {s.final:.3f}  "
            f"[신호 {tag} {s.signal_count}건 · fit×{s.regime_fit:.2f}]"
        )
    lines.append("")
    lines.append(
        "⚠️ 수동 매매 지원용. 매수 결정·수량·시점은 반드시 본인 판단."
    )

    return "\n".join(lines)
