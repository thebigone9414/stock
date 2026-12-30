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
    # 메인 추천 — 종목코드 강조 (동일명 지주사/사업회사 혼동 방지)
    lines.append(f"🎯 [코드 {w.top1_code}]  {w.top1_meta.get('name', '')}")
    lines.append(f"   ⚠ 반드시 '종목코드 {w.top1_code}' 로 매매  (동일 이름 다른 회사 주의)")
    lines.append("")
    lines.append(f"■ 선정 전략: {w.long_name} ({w.strategy_id})")
    lines.extend(_fmt_meta(w.top1_meta))
    lines.append("")

    # testa 매수 직전 재확인 가이드 (복귀 다음날 깨짐 함정 방지)
    if w.strategy_id == "testa":
        lines.append("■ 매수 직전 재확인 (중요)")
        lines.append("  어제 종가 기준 5MA 위로 복귀 마감 신호. 하지만 오늘 시가부터")
        lines.append("  다시 5MA 아래로 떨어지면 신호 깨진 것 — 매수 보류 권장.")
        lines.append("  체크:")
        lines.append("    1) 오늘 시가 ≥ 어제 종가 (갭하락 아님)")
        lines.append("    2) 오늘 현재가 ≥ 5MA 유지")
        lines.append("    3) 2 가지 모두 OK 일 때만 매수")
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
            f"[신호 {tag} {s.signal_count}건 · bt {s.backtest:.2f} · fit×{s.regime_fit:.2f}]"
        )
    lines.append("")
    # 레짐별 경고 톤
    is_inverse = (w.top1_code == "114800")      # KODEX 인버스
    is_leverage = (w.top1_code == "122630")     # KODEX 레버리지

    if is_inverse:
        lines.append("📉 하락 베팅: KODEX 인버스는 KOSPI200 하락 시 상승.")
        lines.append("   변동성 큰 상품이므로 사이즈·손절 기준 꼭 세팅.")
    elif is_leverage:
        lines.append("📈 상승 베팅: KODEX 레버리지는 KOSPI200 2배 추종.")
        lines.append("   변동성 큰 상품이므로 사이즈·손절 기준 꼭 세팅.")
    elif sel.regime.label == "downtrend":
        lines.append("⚠️ 하락장 (KOSPI200 < MA248).")
        lines.append("   추세 전략 신호는 '베이스 효과'에 의한 일시적 돌파일 수 있음.")
        lines.append("   매수 신중히 — 현금 비중 유지 권고.")
    elif sel.regime.label == "sideways":
        lines.append("ℹ️ 횡보장. 포지션 사이즈 축소 권고.")
    lines.append("")
    lines.append("⚠️ 수동 매매 지원용. 매수 결정·수량·시점은 반드시 본인 판단.")

    return "\n".join(lines)
