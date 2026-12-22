"""
advisor CLI

사용법:
  python -m advisor recommend                # 추천 1건 산출 후 텔레그램 전송
  python -m advisor recommend --dry-run      # stdout 만
  python -m advisor recommend --as-of 2026-12-19
  python -m advisor check-env                # 환경 점검
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime
from pathlib import Path

from loguru import logger

from advisor.common import load_config, load_k200, load_panel
from advisor.market_regime import classify_regime
from advisor.report import format_report
from advisor.selector import select
from advisor.signal_collector import collect_signals


def _parse_date(s: str) -> date:
    return datetime.strptime(s, "%Y-%m-%d").date()


def cmd_recommend(args) -> int:
    cfg = load_config()
    panel = load_panel()
    k200 = load_k200()

    as_of = _parse_date(args.as_of) if args.as_of else None

    results, as_of_ts = collect_signals(panel=panel, k200=k200, cfg=cfg, as_of=as_of)
    regime = classify_regime(k200.loc[:as_of_ts] if as_of else k200, cfg)
    sel = select(results, regime, cfg)

    rcfg = cfg.get("report", {})
    msg = format_report(
        sel,
        as_of=as_of_ts.date(),
        top_strategy_display=rcfg.get("top_strategy_display", 5),
        title_prefix=rcfg.get("title_prefix", "[종목 추천]"),
    )

    print("\n" + "=" * 60)
    print(msg)
    print("=" * 60 + "\n")

    if args.dry_run:
        logger.info("dry-run: 텔레그램 전송 생략")
        return 0

    # 텔레그램 전송 — advisor 는 KIS 불필요하므로 환경변수만 직접 읽음
    # (config.settings.Settings 은 KIS 필드를 필수로 요구해 ValidationError 유발)
    import os
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not bot_token or not chat_id:
        logger.error("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID 환경변수 없음")
        return 1
    try:
        from utils.notifier import Notifier, TelegramNotifier
        notifier = Notifier(telegram=TelegramNotifier(bot_token, chat_id))
        notifier.notify(msg)
        logger.info("텔레그램 전송 완료")
        return 0
    except Exception as e:
        logger.exception(f"텔레그램 전송 실패: {e}")
        return 1


def cmd_backtest_refresh(args) -> int:
    """9전략 × 3년 백테스트 → strategy_scores.json 생성"""
    from advisor.backtest_runner import DEFAULT_COST, DEFAULT_START, run_all_backtests
    from advisor.backtest_scorer import (
        compute_metrics, save_strategy_scores, score_strategies,
    )
    from advisor.common import CACHE_DIR

    cfg = load_config()
    bt_cfg = cfg.get("scoring", {}).get("backtest", {})
    start_date = args.start or bt_cfg.get("start_date", DEFAULT_START)
    cost = float(bt_cfg.get("cost", DEFAULT_COST))

    logger.info(f"▶ 백테스트 refresh start={start_date} cost={cost}")
    results = run_all_backtests(start_date=start_date, cost=cost)

    # 전략별 메트릭
    metrics_list = []
    for strategy_id, trades in results.items():
        m = compute_metrics(strategy_id, trades)
        metrics_list.append(m)
        logger.info(
            f"  {strategy_id:18s}  trades={m.num_trades:5d}  "
            f"win={m.winrate * 100:5.1f}%  avg={m.avg_ret * 100:+5.2f}%  "
            f"TP={m.pct_win_tp * 100:4.1f}%  stop={m.pct_stop * 100:4.1f}%  "
            f"CAGR={m.cagr_approx * 100:+6.1f}%  MDD={m.mdd * 100:+6.1f}%"
        )

    weights = cfg.get("scoring", {}).get("weights", {})
    scores = score_strategies(metrics_list, weights)
    # 정렬 출력
    for sid, sc in sorted(scores.items(), key=lambda x: -x[1]):
        logger.info(f"  score  {sid:18s}  {sc:.3f}")

    out_path = CACHE_DIR / "strategy_scores.json"
    save_strategy_scores(
        out_path, metrics_list, scores,
        meta={"start_date": start_date, "cost": cost, "weights": weights},
    )
    logger.info(f"저장: {out_path}")
    return 0


def cmd_check_env(args) -> int:
    """환경 점검"""
    import os
    logger.info("── env ──")
    for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
        v = os.environ.get(k)
        logger.info(f"  {k}: {'SET (len=%d)' % len(v) if v else 'UNSET'}")

    logger.info("── data ──")
    try:
        panel = load_panel()
        last_date = panel.index.get_level_values("date").max()
        codes = panel.index.get_level_values("code").unique()
        logger.info(f"  panel: {len(codes)}종목, 마지막 {last_date.date()}")
    except Exception as e:
        logger.exception(f"  panel 로드 실패: {e}")
        return 1
    try:
        k200 = load_k200()
        logger.info(f"  k200:  {len(k200)}일, 마지막 {k200.index[-1].date()}")
    except Exception as e:
        logger.exception(f"  k200 로드 실패: {e}")
        return 1
    logger.info("환경 점검 OK")
    return 0


def main(argv=None) -> int:
    logger.remove()
    logger.add(sys.stderr, level="INFO", format="<level>{level: <8}</level> | {message}")

    p = argparse.ArgumentParser(prog="python -m advisor")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("recommend", help="종목 추천 1건 산출")
    r.add_argument("--dry-run", action="store_true")
    r.add_argument("--as-of", type=str, default=None, help="기준일 YYYY-MM-DD")
    r.set_defaults(func=cmd_recommend)

    e = sub.add_parser("check-env", help="환경·데이터 점검")
    e.set_defaults(func=cmd_check_env)

    b = sub.add_parser("backtest-refresh", help="3년 백테스트 돌려 strategy_scores.json 생성")
    b.add_argument("--start", type=str, default=None, help="시작일 YYYY-MM-DD (기본 2024-01-01)")
    b.set_defaults(func=cmd_backtest_refresh)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
