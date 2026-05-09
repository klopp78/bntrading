from __future__ import annotations


EXCLUDED_BASE_ASSETS = {
    # 超高流动性与高市值主流币 (Market Cap Top 30 左右)
    "BTC", "ETH", "BNB", "SOL", "XRP", "DOGE", "ADA", "TRX", "TON", "LINK",
    "BCH", "LTC", "AVAX", "DOT", "SHIB", "DAI", "MATIC", "NEAR", "UNI", "ICP",
    "ETC", "FIL", "STX", "ATOM", "APT", "IMX", "HBAR", "KAS", "OP", "ARB",
    "LDO", "RENDER", "VET", "CRO",
    
    # 稳定币、法币锚定资产和非加密标的。
    "USDC", "FDUSD", "TUSD", "USDP", "BUSD", "PYUSD",
    "XAU", "XAG", "XPD",
}


def is_yaobi_symbol(symbol: str) -> bool:
    """过滤逻辑：只扫描 USDT 对，且排除上述非妖币资产。"""
    normalized = symbol.upper()
    if not normalized.endswith("USDT"):
        return False

    base = normalized.removesuffix("USDT")
    return base not in EXCLUDED_BASE_ASSETS
