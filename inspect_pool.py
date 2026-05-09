import asyncio
from yaobi_scanner_pro.config import ScannerConfig
from yaobi_scanner_pro.exchange import build_market_provider
from yaobi_scanner_pro.skills import build_skills_provider
from yaobi_scanner_pro.scanner import YaobiScannerPro

async def inspect():
    config = ScannerConfig.from_env(".env")
    skills = build_skills_provider(config.skills_mode)
    
    from yaobi_scanner_pro.exchange import fetch_binance_futures_snapshot
    tickers = await fetch_binance_futures_snapshot()
    
    # 筛选逻辑同步
    preliminary_symbols = [t.symbol for t in sorted(tickers, key=lambda x: x.volume_zscore, reverse=True) if t.volume_zscore >= config.min_volume_zscore][:15]
    alpha_signals = await skills.get_alpha_signals(preliminary_symbols)
    
    from yaobi_scanner_pro.funnel import FunnelEngine
    funnel = FunnelEngine(min_volume_zscore=config.min_volume_zscore, min_score=config.min_score)
    candidates = funnel.build_candidate_pool(tickers, alpha_signals)
    
    candidate_symbols = [c.symbol for c in sorted(candidates, key=lambda x: x.ticker.volume_zscore, reverse=True)[:10]]
    sentiments = await skills.get_market_sentiment(candidate_symbols)
    holdings = await skills.get_holding_analysis(candidate_symbols)
    
    demon_pool = funnel.build_demon_pool(candidates, sentiments, holdings)
    
    print(f"\n{'SYMBOL':<12} | {'FINAL':<6} | {'VOL':<6} | {'OI':<6} | {'SOCIAL':<6} | {'OI CHANGE':<8}")
    print("-" * 75)
    for token in demon_pool:
        s = token.score
        print(f"{token.symbol:<12} | {s.final_score:<6.1f} | {s.volume_component:<6.1f} | {s.oi_component:<6.1f} | {s.social_component:<6.1f} | {token.holding.oi_change_pct:>+7.2f}%")

if __name__ == "__main__":
    asyncio.run(inspect())
