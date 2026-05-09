const apiBase = window.location.protocol === "file:" ? "http://127.0.0.1:8766" : "";

const tagDictionary = {
  "#okx-radar": { text: "全网雷达预警", class: "tag-radar" },
  "#kol-signal": { text: "核心KOL点名", class: "tag-kol" },
  "#bsb": { text: "情绪突破加速", class: "tag-bsb" },
  "#smart-money": { text: "聪明钱流入", class: "tag-smart" },
  "#bullish": { text: "情绪极度看涨", class: "tag-bullish" },
  "#neutral": { text: "多空分歧中性", class: "tag-neutral" },
  "#momentum": { text: "动量主升浪", class: "tag-mom" },
  "#fomo": { text: "散户狂热区", class: "tag-fomo" },
  "#fallback": { text: "模拟热度数据", class: "tag-fallback" },
};

const decisionText = {
  Long: "做多",
  Short: "做空",
  Watch: "观察",
};

const decisionClass = {
  Long: "long",
  Short: "short",
  Watch: "watch",
};

const state = {
  opportunities: [],
  majors: [],
  majorsConnected: false,
  majorsLastTickAt: 0,
  majorsLastError: "",
  selectedIndex: 0,
  loading: false,
  execution: null,
  executionLoading: false,
  runtime: {},
  latestScan: null,
  logsExpanded: false,
  holdingView: "open",
  openRecordCount: 0,
  closedRecordCount: 0,
  closedPage: 1,
  closedPageSize: 40,
  closedTotalPages: 1,
  closedTotalRecords: 0,
  closedExpandedKeys: new Set(),
  closedSearchQuery: "",
  currentPage: "dashboard",
  chartDrawerChart: null,
  chartDrawerSeries: null,
  chartDrawerVolumeSeries: null,
  chartDrawerPriceLines: [],
  chartDrawerSymbol: "",
  chartDrawerInterval: "15m",
  chartDrawerBaseClose: Number.NaN,
  chartDrawerCurrentClose: Number.NaN,
  chartDrawerRaf: 0,
  chartDrawerHoverClose: Number.NaN,
  chartDrawerLastPriceText: "",
  chartDrawerLastPctText: "",
  chartDrawerHoverLine: null,
  chartDrawerResizeObserver: null,
  chartDrawerDetailBySymbol: {},
  chartDrawerAnalysisBySymbol: {},
  positionPriceSymbols: [],
  positionPriceBySymbol: {},
  positionPriceUpdatedAt: 0,
  positionPriceRestConnected: false,
};

const els = {
  dashboardPage: document.querySelector("#dashboardPage"),
  positionsPage: document.querySelector("#positionsPage"),
  navItems: Array.from(document.querySelectorAll(".side-nav .nav-item[data-route]")),
  updatedAt: document.querySelector("#updatedAt"),
  marketHeat: document.querySelector("#marketHeat"),
  heatFill: document.querySelector("#heatFill"),
  majorTicker: document.querySelector("#majorTicker"),
  alertCount: document.querySelector("#alertCount"),
  telegramStatus: document.querySelector("#telegramStatus"),
  connectionStatus: document.querySelector("#connectionStatus"),
  refreshButton: document.querySelector("#refreshButton"),
  connectionText: document.querySelector("#connectionText"),
  tokenRows: document.querySelector("#tokenRows"),
  selectedSymbol: document.querySelector("#selectedSymbol"),
  selectedPrice: document.querySelector("#selectedPrice"),
  selectedScore: document.querySelector("#selectedScore"),
  decisionPill: document.querySelector("#decisionPill"),
  insightTime: document.querySelector("#insightTime"),
  analysisMode: document.querySelector("#analysisMode"),
  logicTags: document.querySelector("#logicTags"),
  insightText: document.querySelector("#insightText"),
  riskText: document.querySelector("#riskText"),
  candidateCount: document.querySelector("#candidateCount"),
  demonCount: document.querySelector("#demonCount"),
  anomalyValue: document.querySelector("#anomalyValue"),
  anomalyChart: document.querySelector("#anomalyChart"),
  anomalyMetrics: document.querySelector("#anomalyMetrics"),
  detailSubtitle: document.querySelector("#detailSubtitle"),
  detailScore: document.querySelector("#detailScore"),
  scoreValue: document.querySelector("#scoreValue"),
  oiValue: document.querySelector("#oiValue"),
  scoreChart: document.querySelector("#scoreChart"),
  oiChart: document.querySelector("#oiChart"),
  detailGrid: document.querySelector("#detailGrid"),
  feedList: document.querySelector("#feedList"),
  positionRecordCount: document.querySelector("#positionRecordCount"),
  holdingMode: document.querySelector("#holdingMode"),
  executionEnabled: document.querySelector("#executionEnabled"),
  openPositions: document.querySelector("#openPositions"),
  openFloatingPnl: document.querySelector("#openFloatingPnl"),
  openFloatingPct: document.querySelector("#openFloatingPct"),
  lastExecutionEvent: document.querySelector("#lastExecutionEvent"),
  closedWinCount: document.querySelector("#closedWinCount"),
  closedLossCount: document.querySelector("#closedLossCount"),
  closedPnlCard: document.querySelector("#closedPnlCard"),
  closedPnlAmount: document.querySelector("#closedPnlAmount"),
  closedPnlPctSub: document.querySelector("#closedPnlPctSub"),
  closedWinRateCard: document.querySelector("#closedWinRateCard"),
  closedWinRateRing: document.querySelector("#closedWinRateRing"),
  closedWinRate: document.querySelector("#closedWinRate"),
  recentPnlCard: document.querySelector("#recentPnlCard"),
  recentPnlAmount: document.querySelector("#recentPnlAmount"),
  recentPnlMeta: document.querySelector("#recentPnlMeta"),
  symbolPnlCard: document.querySelector("#symbolPnlCard"),
  symbolPnlBest: document.querySelector("#symbolPnlBest"),
  symbolPnlWorst: document.querySelector("#symbolPnlWorst"),
  holdingTabs: document.querySelector("#holdingTabs"),
  holdingOpenWrap: document.querySelector("#holdingOpenWrap"),
  holdingClosedWrap: document.querySelector("#holdingClosedWrap"),
  positionRows: document.querySelector("#positionRows"),
  closedRows: document.querySelector("#closedRows"),
  closedSearchInput: document.querySelector("#closedSearchInput"),
  closedPrevPage: document.querySelector("#closedPrevPage"),
  closedNextPage: document.querySelector("#closedNextPage"),
  closedPageInfo: document.querySelector("#closedPageInfo"),
  logsDrawerToggle: document.querySelector("#logsDrawerToggle"),
  logsDrawerBody: document.querySelector("#logsDrawerBody"),
  logsDrawerLabel: document.querySelector("#logsDrawerLabel"),
  chartDrawer: document.querySelector("#chartDrawer"),
  chartDrawerBackdrop: document.querySelector("#chartDrawerBackdrop"),
  chartDrawerTitle: document.querySelector("#chartDrawerTitle"),
  chartDrawerMeta: document.querySelector("#chartDrawerMeta"),
  chartDrawerDecision: document.querySelector("#chartDrawerDecision"),
  chartDrawerPrice: document.querySelector("#chartDrawerPrice"),
  chartDrawerChange: document.querySelector("#chartDrawerChange"),
  chartDrawerSummaryGrid: document.querySelector("#chartDrawerSummaryGrid"),
  chartDrawerProgress: document.querySelector("#chartDrawerProgress"),
  chartDrawerSignalGrid: document.querySelector("#chartDrawerSignalGrid"),
  chartDrawerAnalysis: document.querySelector("#chartDrawerAnalysis"),
  chartDrawerCanvas: document.querySelector("#chartDrawerCanvas"),
  chartDrawerClose: document.querySelector("#chartDrawerClose"),
  chartDrawerIntervals: Array.from(document.querySelectorAll("[data-chart-interval]")),
};

function safeNumber(value, fallback = 0) {
  if (value === null || value === undefined || value === "") return fallback;
  const n = Number(value);
  return Number.isFinite(n) ? n : fallback;
}

function valueClass(value) {
  if (value > 0) return "positive";
  if (value < 0) return "negative";
  return "neutral";
}

function formatNumber(value, digits = 2) {
  if (!Number.isFinite(value)) return "--";
  if (Math.abs(value) >= 1_000_000_000) return `${(value / 1_000_000_000).toFixed(2)}B`;
  if (Math.abs(value) >= 1_000_000) return `${(value / 1_000_000).toFixed(2)}M`;
  if (Math.abs(value) >= 1_000) return `${(value / 1_000).toFixed(2)}K`;
  return value.toFixed(digits);
}

function formatPrice(value) {
  if (!Number.isFinite(value)) return "--";
  if (value >= 1000) return value.toLocaleString("zh-CN", { maximumFractionDigits: 2 });
  if (value >= 1) return value.toFixed(4);
  return value.toPrecision(5);
}

function signedPct(value) {
  if (!Number.isFinite(value)) return "--";
  return `${value > 0 ? "+" : ""}${value.toFixed(2)}%`;
}

function formatDateTime(value) {
  if (!value) return "--";
  let raw = value;
  if (typeof raw === "string") raw = raw.trim();
  if (typeof raw === "string" && /^\d+$/.test(raw)) {
    raw = Number(raw);
  }
  if (typeof raw === "number" && Number.isFinite(raw) && raw > 0 && raw < 10_000_000_000) {
    raw *= 1000;
  }
  const d = new Date(raw);
  if (Number.isNaN(d.getTime())) return "--";
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  const hh = String(d.getHours()).padStart(2, "0");
  const mm = String(d.getMinutes()).padStart(2, "0");
  const ss = String(d.getSeconds()).padStart(2, "0");
  return `${m}-${day} ${hh}:${mm}:${ss}`;
}

function escapeHtml(text) {
  return String(text ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function average(values) {
  const arr = values.map((x) => safeNumber(x, Number.NaN)).filter(Number.isFinite);
  if (!arr.length) return 0;
  return arr.reduce((a, b) => a + b, 0) / arr.length;
}

function currentPosition(symbol) {
  const positions = Array.isArray(state.execution?.positions) ? state.execution.positions : [];
  return positions.find((p) => p.symbol === symbol) || null;
}

function latestSymbolPrice(symbol) {
  const target = String(symbol || "").toUpperCase();
  if (!target) return Number.NaN;
  const hit = (Array.isArray(state.opportunities) ? state.opportunities : [])
    .find((item) => String(item?.symbol || "").toUpperCase() === target);
  return safeNumber(hit?.price, Number.NaN);
}

function effectiveMarkPrice(position) {
  const symbol = String(position?.symbol || "").toUpperCase();
  const wsPrice = safeNumber(state.positionPriceBySymbol?.[symbol], Number.NaN);
  if (Number.isFinite(wsPrice)) return wsPrice;
  const markDirect = safeNumber(position?.mark_price, Number.NaN);
  if (Number.isFinite(markDirect)) return markDirect;
  const fromScan = latestSymbolPrice(position?.symbol);
  if (Number.isFinite(fromScan)) return fromScan;
  return Number.NaN;
}

function findOpenPosition(symbol) {
  const target = String(symbol || "").toUpperCase();
  if (!target) return null;
  const positions = Array.isArray(state.execution?.positions) ? state.execution.positions : [];
  return positions.find((item) => String(item?.symbol || "").toUpperCase() === target) || null;
}

function findOpportunityBySymbol(symbol) {
  const target = String(symbol || "").toUpperCase();
  if (!target) return null;
  return state.chartDrawerDetailBySymbol[target]
    || state.opportunities.find((item) => String(item?.symbol || "").toUpperCase() === target)
    || null;
}

function signedAmount(value, suffix = "") {
  if (!Number.isFinite(value)) return "--";
  return `${value > 0 ? "+" : ""}${formatNumber(value, 3)}${suffix}`;
}

function detailSourceLabel(item) {
  const source = String(item?.detail_source || "");
  if (source === "live_rest") return "实时市场";
  if (source === "live_unavailable") return "实时暂缺";
  if (source === "current_scan") return "当前扫描";
  if (source === "history_snapshot") return "历史快照";
  return "未标记";
}

function relativeAgeText(ts) {
  if (!ts) return "--";
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return String(ts);
  const diff = Math.max(0, Math.floor((Date.now() - d.getTime()) / 1000));
  if (diff < 60) return `${diff}s前`;
  const minutes = Math.floor(diff / 60);
  if (minutes < 60) return `${minutes}m前`;
  const hours = Math.floor(minutes / 60);
  return `${hours}h前`;
}

function analysisStatusMeta(status) {
  const code = String(status || "watch").trim().toLowerCase();
  if (code === "hold") return { text: "继续持有", cls: "analysis-hold" };
  if (code === "defend") return { text: "防守优先", cls: "analysis-defend" };
  if (code === "trim") return { text: "考虑减仓", cls: "analysis-trim" };
  return { text: "继续观察", cls: "analysis-watch" };
}

function pnlPctForPosition(position) {
  const direct = safeNumber(position?.pnl_pct, Number.NaN);
  if (Number.isFinite(direct)) return direct;
  const entry = safeNumber(position?.entry_price, Number.NaN);
  const mark = effectiveMarkPrice(position);
  if (!Number.isFinite(entry) || !Number.isFinite(mark) || entry <= 0) return Number.NaN;
  if (position?.decision === "Short") return ((entry - mark) / entry) * 100;
  return ((mark - entry) / entry) * 100;
}

function pnlAmountForPosition(position) {
  const direct = safeNumber(
    position?.unrealized_profit ?? position?.unrealizedPnl,
    Number.NaN,
  );
  if (Number.isFinite(direct)) return direct;
  const qty = safeNumber(position?.remaining_quantity ?? position?.quantity, Number.NaN);
  const entry = safeNumber(position?.entry_price, Number.NaN);
  const mark = effectiveMarkPrice(position);
  if (!Number.isFinite(qty) || !Number.isFinite(entry) || !Number.isFinite(mark)) {
    return Number.NaN;
  }
  const sideSign = String(position?.decision || "") === "Short" ? -1 : 1;
  return qty * (mark - entry) * sideSign;
}

function openScoreValue(item) {
  return safeNumber(
    item?.open_score ?? item?.score_at_entry ?? item?.entry_score,
    Number.NaN,
  );
}

function openedAtValue(item) {
  return (
    item?.opened_at
    || item?.open_time
    || item?.openTime
    || item?.updateTime
    || item?.update_time
    || item?.create_time
    || ""
  );
}

function normalizeDecision(value) {
  const raw = String(value || "").trim();
  if (raw === "Long" || raw === "BUY" || raw === "做多") return "Long";
  if (raw === "Short" || raw === "SELL" || raw === "做空") return "Short";
  return "Watch";
}

function scoreMarketCapFallback(item) {
  const quoteVolume = Math.max(1, safeNumber(item?.quote_volume_24h, Number.NaN));
  if (!Number.isFinite(quoteVolume)) return 50;
  const logVolume = Math.log10(quoteVolume);
  const center = Math.log10(80_000_000);
  const sigma = 0.72;
  const bell = Math.exp(-((logVolume - center) ** 2) / (2 * sigma * sigma));
  let score = 25 + 75 * bell;
  if (quoteVolume < 5_000_000) score *= 0.55;
  else if (quoteVolume > 1_200_000_000) score *= 0.58;
  return Math.max(0, Math.min(100, score));
}

function scoreIntradayFallback(item) {
  let rangePosition = safeNumber(item?.score?.intraday_position, Number.NaN);
  if (!Number.isFinite(rangePosition) || rangePosition <= 0) {
    rangePosition = safeNumber(item?.range_position_1h_pct, Number.NaN);
  }
  if (!Number.isFinite(rangePosition) || rangePosition <= 0) {
    const high = safeNumber(item?.high_price_24h, Number.NaN);
    const low = safeNumber(item?.low_price_24h, Number.NaN);
    const price = safeNumber(item?.price, Number.NaN);
    const span = high - low;
    rangePosition = Number.isFinite(span) && span > 0 ? ((price - low) / span) * 100 : 50;
  }
  const closePosition = safeNumber(item?.last_candle_close_position_pct, rangePosition);
  let score = rangePosition * 0.65 + closePosition * 0.35;
  const pullback = safeNumber(item?.pullback_from_1h_high_pct, 0);
  if (pullback >= 18) score *= 0.6;
  else if (pullback >= 10) score *= 0.78;
  return Math.max(0, Math.min(100, score));
}

function scoreSentimentFallback(item) {
  const heat = safeNumber(item?.heat_score, 50);
  const resonance = safeNumber(item?.resonance_score, heat);
  const keywords = new Set((item?.keywords || []).map((x) => String(x).toLowerCase()));
  let directionalBias = 0;
  if (keywords.has("#bullish") || keywords.has("#bsb") || keywords.has("#sentiment-boost") || keywords.has("#smart-money")) {
    directionalBias += 12;
  }
  if (keywords.has("#neutral") || keywords.has("#fallback")) directionalBias -= 10;
  if (keywords.has("#risk-off") || keywords.has("#bearish")) directionalBias -= 14;
  const resonanceSpread = (resonance - heat) * 1.4;
  const value = 50 + resonanceSpread + directionalBias;
  return Math.max(0, Math.min(100, value));
}

function scoreMomentumValue(item) {
  const raw = safeNumber(item?.score?.momentum, Number.NaN);
  if (Number.isFinite(raw) && raw > 0) return Math.max(0, Math.min(100, raw));
  return priceMomentumScore(item);
}

function scoreMarketCapValue(item) {
  const raw = safeNumber(item?.score?.market_cap, Number.NaN);
  if (Number.isFinite(raw) && raw > 0) return Math.max(0, Math.min(100, raw));
  return scoreMarketCapFallback(item);
}

function scoreSentimentValue(item) {
  const raw = safeNumber(item?.score?.sentiment, Number.NaN);
  if (Number.isFinite(raw) && raw > 0) return Math.max(0, Math.min(100, raw));
  return scoreSentimentFallback(item);
}

function scoreIntradayValue(item) {
  const raw = safeNumber(item?.score?.intraday_position, Number.NaN);
  if (Number.isFinite(raw) && raw > 0) return Math.max(0, Math.min(100, raw));
  return scoreIntradayFallback(item);
}

function phaseLabel(phase) {
  const map = {
    stage_1: "第一",
    stage_2: "第二",
    trail: "第三",
    exchange_live: "跟随",
    legacy: "旧仓",
  };
  return map[String(phase || "")] || "--";
}

function protectionLabel(position) {
  if (!position) return "--";
  if (position.trail_active || String(position.phase) === "trail") return "移动止损";
  if (position.tp1_hit || String(position.phase) === "stage_2") return "保本上移";
  if (String(position.phase) === "stage_1") return "初始保护";
  if (String(position.phase) === "exchange_live") return "交易所同步";
  return "持仓中";
}

function tacticalPhaseMeta(position) {
  const phase = String(position?.phase || "");
  if (position?.trail_active || phase === "trail") {
    return { text: "Trailing: 利润追踪", cls: "phase-trailing" };
  }
  if (position?.tp1_hit || phase === "stage_2") {
    return { text: "Stage 2: 减仓保本", cls: "phase-stage2" };
  }
  if (phase === "stage_1" || phase === "exchange_live") {
    return { text: "Stage 1: 观察中", cls: "phase-stage1" };
  }
  return { text: "Stage 1: 观察中", cls: "phase-stage1" };
}

function roiProgress(position) {
  const decision = String(position?.decision || "");
  const entry = safeNumber(position?.entry_price, Number.NaN);
  const mark = safeNumber(position?.mark_price, Number.NaN);
  const tp1 = safeNumber(position?.tp1_price, Number.NaN);
  const tp = safeNumber(position?.take_profit_price, Number.NaN);
  const sl = safeNumber(position?.stop_loss_price, Number.NaN);
  const winTarget = Number.isFinite(tp1) ? tp1 : tp;
  if (!Number.isFinite(entry) || !Number.isFinite(mark)) {
    return { hasTarget: false, winBar: 0, lossBar: 0 };
  }

  let win = 0;
  let loss = 0;
  if (decision === "Long") {
    if (Number.isFinite(winTarget) && winTarget > entry) {
      win = ((mark - entry) / (winTarget - entry)) * 100;
    }
    if (Number.isFinite(sl) && sl < entry) {
      loss = ((entry - mark) / (entry - sl)) * 100;
    }
  } else if (decision === "Short") {
    if (Number.isFinite(winTarget) && winTarget < entry) {
      win = ((entry - mark) / (entry - winTarget)) * 100;
    }
    if (Number.isFinite(sl) && sl > entry) {
      loss = ((mark - entry) / (sl - entry)) * 100;
    }
  }

  const winPct = Math.max(0, Math.min(100, win));
  const lossPct = Math.max(0, Math.min(100, loss));
  return {
    hasTarget: Number.isFinite(winTarget) || Number.isFinite(sl),
    winBar: winPct * 0.5,
    lossBar: lossPct * 0.5,
  };
}

function renderChartDrawerDetails(symbol) {
  const position = findOpenPosition(symbol);
  const item = findOpportunityBySymbol(symbol);
  const phaseMeta = tacticalPhaseMeta(position || {});
  const decision = normalizeDecision(position?.decision || item?.decision);
  const score = Number.isFinite(openScoreValue(position)) ? openScoreValue(position) : safeNumber(item?.score?.final, Number.NaN);
  const quantity = safeNumber(position?.remaining_quantity ?? position?.quantity, Number.NaN);
  const initialQuantity = safeNumber(position?.initial_quantity ?? position?.quantity, Number.NaN);
  const entry = safeNumber(position?.entry_price, Number.NaN);
  const liveMark = position ? effectiveMarkPrice(position) : safeNumber(item?.price, Number.NaN);
  const renderMark = Number.isFinite(state.chartDrawerCurrentClose) ? state.chartDrawerCurrentClose : liveMark;
  const detailPosition = position ? { ...position, mark_price: liveMark } : null;
  const margin = marginEstimateForPosition(detailPosition || {});
  const pnlPct = detailPosition ? pnlPctForPosition(detailPosition) : Number.NaN;
  const pnlAmount = detailPosition ? pnlAmountForPosition(detailPosition) : Number.NaN;
  const stopLoss = safeNumber(position?.stop_loss_price, Number.NaN);
  const takeProfit = safeNumber(position?.take_profit_price, Number.NaN);
  const tp1 = safeNumber(position?.tp1_price, Number.NaN);
  const tp2 = safeNumber(position?.tp2_price, Number.NaN);
  const leverage = safeNumber(position?.leverage, Number.NaN);
  const openedAt = openedAtValue(position || {});
  const oiChange = safeNumber(item?.oi_change_pct, Number.NaN);
  const fundingRate = safeNumber(item?.funding_rate, Number.NaN);
  const netInflow = safeNumber(item?.large_order_net_inflow, Number.NaN);
  const heatScore = safeNumber(item?.heat_score, Number.NaN);
  const price24h = safeNumber(item?.price_change_24h, Number.NaN);
  const price15m = safeNumber(item?.price_change_15m, Number.NaN);
  const price1h = safeNumber(item?.price_change_1h, Number.NaN);
  const pullback = safeNumber(item?.pullback_from_1h_high_pct, Number.NaN);
  const rebound = safeNumber(item?.rebound_from_1h_low_pct, Number.NaN);
  const detailSource = detailSourceLabel(item);
  const detailGeneratedAt = String(item?.detail_generated_at || "").trim() || "--";
  const detailGeneratedText = detailGeneratedAt !== "--" ? formatDateTime(detailGeneratedAt) : "--";
  const priceUpdatedAt = state.positionPriceUpdatedAt ? relativeAgeText(new Date(state.positionPriceUpdatedAt).toISOString()) : "--";

  if (els.chartDrawerTitle) els.chartDrawerTitle.textContent = `${String(symbol || "").replace("USDT", "")} 持仓详情`;
  if (els.chartDrawerMeta) {
    els.chartDrawerMeta.textContent = position
      ? `${String(symbol || "").toUpperCase()} / ${state.chartDrawerInterval} / 开仓 ${formatDateTime(openedAt)}`
      : `${String(symbol || "").toUpperCase()} / ${state.chartDrawerInterval}`;
  }

  if (els.chartDrawerDecision) els.chartDrawerDecision.textContent = position ? phaseMeta.text : (decisionText[decision] || "观察");
  if (els.chartDrawerPrice) els.chartDrawerPrice.textContent = formatPrice(renderMark);
  if (els.chartDrawerChange) {
    if (detailPosition) {
      els.chartDrawerChange.textContent = `${signedPct(pnlPct)} / ${signedAmount(pnlAmount, " USDT")}`;
      els.chartDrawerChange.className = valueClass(pnlAmount);
    } else {
      els.chartDrawerChange.textContent = `24h ${signedPct(price24h)}`;
      els.chartDrawerChange.className = valueClass(price24h);
    }
  }

  if (els.chartDrawerSummaryGrid) {
    els.chartDrawerSummaryGrid.innerHTML = `
      <div><span>方向</span><strong class="${decision === "Long" ? "positive" : decision === "Short" ? "negative" : "neutral"}">${escapeHtml(decisionText[decision] || "观察")}</strong></div>
      <div><span>评分</span><strong>${Number.isFinite(score) ? formatNumber(score, 0) : "--"}</strong></div>
      <div><span>开仓价</span><strong>${formatPrice(entry)}</strong></div>
      <div><span>现价</span><strong>${formatPrice(liveMark)}</strong></div>
      <div><span>剩余仓位</span><strong>${formatNumber(quantity, 4)}</strong></div>
      <div><span>杠杆</span><strong>${Number.isFinite(leverage) ? `${formatNumber(leverage, 0)}x` : "--"}</strong></div>
      <div><span>保证金</span><strong>${Number.isFinite(margin) ? `${formatNumber(margin, 2)} USDT` : "--"}</strong></div>
      <div><span>开仓时间</span><strong>${formatDateTime(openedAt)}</strong></div>
    `;
  }

  if (els.chartDrawerProgress) {
    const tp1Hit = !!position?.tp1_hit || phaseMeta.cls === "phase-stage2" || phaseMeta.cls === "phase-trailing";
    const tp2Hit = !!position?.tp2_hit;
    const trailing = !!position?.trail_active || phaseMeta.cls === "phase-trailing";
    const reducedQtyFromHistory = safeNumber(position?.reduced_quantity_total, Number.NaN);
    const reducedPctFromHistory = safeNumber(position?.reduced_pct_total, Number.NaN);
    const reducedQtyByDiff = Number.isFinite(initialQuantity) && Number.isFinite(quantity)
      ? Math.max(0, initialQuantity - quantity)
      : Number.NaN;
    const reducedPctByDiff = Number.isFinite(initialQuantity) && initialQuantity > 0 && Number.isFinite(quantity)
      ? Math.max(0, Math.min(100, ((initialQuantity - quantity) / initialQuantity) * 100))
      : Number.NaN;
    const reducedQty = Number.isFinite(reducedQtyFromHistory) ? reducedQtyFromHistory : reducedQtyByDiff;
    const reducedPct = Number.isFinite(reducedPctFromHistory) ? reducedPctFromHistory : reducedPctByDiff;
    const reducedText = (
      Number.isFinite(reducedQty) && Number.isFinite(reducedPct)
        ? `${formatNumber(reducedQty, 4)} (${formatNumber(reducedPct, 1)}%)`
        : "--"
    );
    els.chartDrawerProgress.innerHTML = `
      <div class="progress-pill ${tp1Hit ? "active" : ""}"><b>T1</b><span>${formatPrice(tp1)}</span></div>
      <div class="progress-pill ${tp2Hit ? "active" : ""}"><b>T2</b><span>${formatPrice(tp2)}</span></div>
      <div class="progress-pill ${Number.isFinite(stopLoss) ? "active" : ""}"><b>止损</b><span>${formatPrice(stopLoss)}</span></div>
      <div class="progress-pill ${trailing ? "active trailing" : ""}"><b>Trailing</b><span>${trailing ? "已启动" : "未启动"}</span></div>
      <div class="progress-pill wide"><b>止盈</b><span>${formatPrice(takeProfit)}</span></div>
      <div class="progress-pill wide"><b>已减仓</b><span>${reducedText}</span></div>
    `;
  }

  if (els.chartDrawerSignalGrid) {
    els.chartDrawerSignalGrid.innerHTML = `
      <div class="chart-detail-source">
        <span>数据来源</span>
        <strong>${detailSource}</strong>
        <em>细节更新 ${escapeHtml(detailGeneratedText)}</em>
      </div>
      <div class="chart-detail-metric"><span>刷新</span><strong>${priceUpdatedAt}</strong></div>
      <div class="chart-detail-metric"><span>24H</span><strong class="${valueClass(price24h)}">${signedPct(price24h)}</strong></div>
      <div class="chart-detail-metric"><span>15M</span><strong class="${valueClass(price15m)}">${signedPct(price15m)}</strong></div>
      <div class="chart-detail-metric"><span>1H</span><strong class="${valueClass(price1h)}">${signedPct(price1h)}</strong></div>
      <div class="chart-detail-metric"><span>OI</span><strong class="${valueClass(oiChange)}">${signedPct(oiChange)}</strong></div>
      <div class="chart-detail-metric"><span>费率</span><strong class="${valueClass(fundingRate)}">${Number.isFinite(fundingRate) ? `${formatNumber(fundingRate * 100, 4)}%` : "--"}</strong></div>
      <div class="chart-detail-metric"><span>净流</span><strong class="${valueClass(netInflow)}">${signedAmount(netInflow)}</strong></div>
      <div class="chart-detail-metric"><span>热度</span><strong>${Number.isFinite(heatScore) ? formatNumber(heatScore, 1) : "--"}</strong></div>
      <div class="chart-detail-metric"><span>回撤</span><strong class="${Number.isFinite(pullback) ? "negative" : "neutral"}">${Number.isFinite(pullback) ? `${formatNumber(pullback, 1)}%` : "--"}</strong></div>
      <div class="chart-detail-metric"><span>反弹</span><strong class="${valueClass(rebound)}">${Number.isFinite(rebound) ? `${formatNumber(rebound, 1)}%` : "--"}</strong></div>
    `;
  }

  if (els.chartDrawerAnalysis) {
    const analysis = state.chartDrawerAnalysisBySymbol[String(symbol || "").toUpperCase()] || null;
    if (!analysis) {
      els.chartDrawerAnalysis.innerHTML = `
        <div class="analysis-card analysis-loading">
          <div class="analysis-head">
            <b class="analysis-status analysis-watch">AI 正在深度诊断...</b>
          </div>
          <p class="analysis-summary">正在复用当前市场细节快照生成持仓建议。</p>
        </div>
      `;
    } else {
      const meta = analysisStatusMeta(analysis.status);
      const generatedAt = String(analysis.generated_at || "").trim();
      const reasons = Array.isArray(analysis.reasons)
        ? analysis.reasons.filter((itemText) => String(itemText || "").trim()).slice(0, 3)
        : [];
      els.chartDrawerAnalysis.innerHTML = `
        <div class="analysis-card ${meta.cls}">
          <div class="analysis-head">
            <b class="analysis-status ${meta.cls}">${meta.text}</b>
            <span class="analysis-time">${generatedAt ? formatDateTime(generatedAt) : "--"}</span>
          </div>
          <p class="analysis-summary">${escapeHtml(String(analysis.summary || "--"))}</p>
          <div class="analysis-reasons">
            ${reasons.map((reason) => `<span>${escapeHtml(String(reason))}</span>`).join("")}
          </div>
          <p class="analysis-action">${escapeHtml(String(analysis.action_hint || "--"))}</p>
        </div>
      `;
    }
  }
}

function marginEstimateForPosition(position) {
  const margin = safeNumber(position?.margin, Number.NaN);
  if (Number.isFinite(margin) && margin > 0) return margin;
  const qty = safeNumber(position?.remaining_quantity ?? position?.quantity, Number.NaN);
  const mark = safeNumber(position?.mark_price, Number.NaN);
  const entry = safeNumber(position?.entry_price, Number.NaN);
  const leverage = safeNumber(position?.leverage, Number.NaN);
  const basis = Number.isFinite(mark) && mark > 0 ? mark : entry;
  if (!Number.isFinite(qty) || !Number.isFinite(basis) || qty <= 0 || basis <= 0) return Number.NaN;
  if (!Number.isFinite(leverage) || leverage <= 0) return qty * basis;
  return (qty * basis) / leverage;
}

function closedRecordGroupKey(record) {
  return [
    String(record?.symbol || "").toUpperCase(),
    normalizeDecision(record?.side),
    String(openedAtValue(record) || ""),
  ].join("|");
}

function pnlAmountFromRecord(record) {
  const qty = safeNumber(record?.quantity, Number.NaN);
  const entry = safeNumber(record?.entry_price, Number.NaN);
  const exit = safeNumber(record?.close_price, Number.NaN);
  const sideSign = normalizeDecision(record?.side) === "Short" ? -1 : 1;
  if (Number.isFinite(qty) && Number.isFinite(entry) && Number.isFinite(exit) && qty > 0) {
    return qty * (exit - entry) * sideSign;
  }
  if (Number.isFinite(qty) && Number.isFinite(entry) && qty > 0) {
    const pct = safeNumber(record?.pnl_pct, Number.NaN);
    if (Number.isFinite(pct)) return qty * entry * (pct / 100);
  }
  return Number.NaN;
}

function buildClosedTradeGroups(records) {
  const groups = new Map();
  records.forEach((record) => {
    const key = closedRecordGroupKey(record);
    if (!groups.has(key)) {
      groups.set(key, {
        key,
        symbol: String(record?.symbol || "--"),
        side: normalizeDecision(record?.side),
        openedAt: String(openedAtValue(record) || ""),
        closedAt: String(record?.closed_at || ""),
        qty: 0,
        entryValue: 0,
        exitValue: 0,
        pnlAmount: 0,
        openScoreValue: 0,
        openScoreWeight: 0,
        reasons: new Set(),
        records: [],
      });
    }
    const group = groups.get(key);
    const qty = safeNumber(record?.quantity, 0);
    const entry = safeNumber(record?.entry_price, 0);
    const exit = safeNumber(record?.close_price, 0);
    const pnlAmount = pnlAmountFromRecord(record);
    const openScore = openScoreValue(record);
    group.qty += qty;
    group.entryValue += qty * entry;
    group.exitValue += qty * exit;
    group.pnlAmount += Number.isFinite(pnlAmount) ? pnlAmount : 0;
    if (Number.isFinite(openScore)) {
      const weight = qty > 0 ? qty : 1;
      group.openScoreValue += openScore * weight;
      group.openScoreWeight += weight;
    }
    group.reasons.add(exitReasonLabel(record));
    if (String(record?.closed_at || "") > group.closedAt) group.closedAt = String(record?.closed_at || "");
    if (!group.openedAt && openedAtValue(record)) group.openedAt = String(openedAtValue(record));
    group.records.push(record);
  });

  return Array.from(groups.values())
    .map((group) => {
      const qty = group.qty;
      const avgEntry = qty > 0 ? group.entryValue / qty : Number.NaN;
      const avgExit = qty > 0 ? group.exitValue / qty : Number.NaN;
      const baseValue = qty > 0 ? group.entryValue : Number.NaN;
      const pnlPct = Number.isFinite(baseValue) && baseValue > 0
        ? (group.pnlAmount / baseValue) * 100
        : Number.NaN;
      return {
        ...group,
        avgEntry,
        avgExit,
        pnlPct,
        openScore: group.openScoreWeight > 0
          ? (group.openScoreValue / group.openScoreWeight)
          : Number.NaN,
        reasons: Array.from(group.reasons),
        records: [...group.records].sort((a, b) => {
          const ta = Date.parse(String(a?.closed_at || a?.timestamp || "")) || 0;
          const tb = Date.parse(String(b?.closed_at || b?.timestamp || "")) || 0;
          return ta - tb;
        }),
      };
    })
    .sort((a, b) => {
      const ta = Date.parse(String(a?.closedAt || "")) || 0;
      const tb = Date.parse(String(b?.closedAt || "")) || 0;
      return tb - ta;
    });
}

function closedGroupStats(groups) {
  let wins = 0;
  let losses = 0;
  let totalPnl = 0;
  let totalEntry = 0;
  groups.forEach((group) => {
    if (group.pnlAmount > 0) wins += 1;
    else if (group.pnlAmount < 0) losses += 1;
    totalPnl += safeNumber(group.pnlAmount, 0);
    totalEntry += safeNumber(group.entryValue, 0);
  });
  const totalPct = totalEntry > 0 ? (totalPnl / totalEntry) * 100 : 0;
  return {
    count: groups.length,
    wins,
    losses,
    totalPnl,
    totalPct,
  };
}

function closedInsights(records) {
  const now = Date.now();
  const dayMs = 24 * 60 * 60 * 1000;
  let recentPnl = 0;
  let recentEntry = 0;
  let recentCount = 0;
  const bySymbol = new Map();
  (Array.isArray(records) ? records : []).forEach((record) => {
    const entry = safeNumber(record?.entry_price, Number.NaN);
    const close = safeNumber(record?.close_price, Number.NaN);
    const qty = safeNumber(record?.quantity, Number.NaN);
    const side = normalizeDecision(record?.side || record?.decision);
    const sideSign = side === "Short" ? -1 : 1;
    const pnlFromPrice = (
      Number.isFinite(entry) && Number.isFinite(close) && Number.isFinite(qty)
        ? (close - entry) * qty * sideSign
        : Number.NaN
    );
    const pnl = safeNumber(record?.pnl_amount, pnlFromPrice);
    const entryValue = Number.isFinite(entry) && Number.isFinite(qty) ? Math.abs(entry * qty) : 0;
    const closedAt = Date.parse(String(record?.closed_at || record?.close_time || record?.timestamp || ""));
    const symbol = String(record?.symbol || "--");

    if (!bySymbol.has(symbol)) bySymbol.set(symbol, { pnl: 0, count: 0 });
    const s = bySymbol.get(symbol);
    s.pnl += Number.isFinite(pnl) ? pnl : 0;
    s.count += 1;

    if (Number.isFinite(closedAt) && now - closedAt <= dayMs) {
      recentPnl += Number.isFinite(pnl) ? pnl : 0;
      recentEntry += entryValue;
      recentCount += 1;
    }
  });
  const recentPct = recentEntry > 0 ? (recentPnl / recentEntry) * 100 : 0;
  const symbolRows = Array.from(bySymbol.entries()).sort((a, b) => b[1].pnl - a[1].pnl);
  const best = symbolRows[0] || null;
  const worst = symbolRows[symbolRows.length - 1] || null;
  return {
    recentPnl,
    recentPct,
    recentCount,
    best,
    worst,
  };
}

function reasonSummaryLabel(group) {
  if (!Array.isArray(group?.reasons) || !group.reasons.length) return "--";
  if (group.reasons.length === 1) return group.reasons[0];
  return `${group.reasons[0]} 等${group.reasons.length}类`;
}

function sourceOrderSummary(group) {
  if (!Array.isArray(group?.records) || !group.records.length) return "--";
  const ids = [];
  group.records.forEach((record) => {
    const id = String(record?.order_id || "").trim();
    if (!id) return;
    if (!ids.includes(id)) ids.push(id);
  });
  if (!ids.length) return "--";
  if (ids.length === 1) return ids[0];
  return `${ids[0]} 等${ids.length}`;
}

function exitReasonClass(reasonOrRecord) {
  const code = typeof reasonOrRecord === "string"
    ? String(reasonOrRecord || "")
    : String(reasonOrRecord?.reason || "");
  if (code === "tp1" || code === "tp2") return "reason-profit";
  if (code === "momentum_trim" || code === "momentum_exit") return "reason-momentum";
  if (code === "stop_loss") return "reason-stop";
  if (typeof reasonOrRecord !== "string" && code === "exchange_sync_close") {
    const audit = String(reasonOrRecord?.audit_tag || "");
    if (audit === "exchange_take_profit_market") return "reason-profit";
    if (audit === "exchange_algo_stop_market" || audit === "exchange_stop_market") return "reason-stop";
  }
  if (code === "exchange_sync_close" || code === "exchange_sync_partial") return "reason-sync";
  return "reason-other";
}

function reasonClassForGroup(group) {
  if (!Array.isArray(group?.records) || !group.records.length) return "reason-other";
  const classes = new Set(group.records.map((record) => exitReasonClass(record)));
  return classes.size === 1 ? Array.from(classes)[0] : "reason-mixed";
}

function updateClosedStats(groups, globalStats = null) {
  const pageStats = closedGroupStats(groups);
  const hasGlobalStats = globalStats && Number.isFinite(Number(globalStats.count));
  const stats = hasGlobalStats
    ? {
      count: safeNumber(globalStats.count, pageStats.count),
      wins: safeNumber(globalStats.wins, pageStats.wins),
      losses: safeNumber(globalStats.losses, pageStats.losses),
      totalPnl: safeNumber(globalStats.total_pnl, pageStats.totalPnl),
      totalPct: safeNumber(globalStats.total_pct, pageStats.totalPct),
    }
    : {
      count: pageStats.count,
      wins: pageStats.wins,
      losses: pageStats.losses,
      totalPnl: pageStats.totalPnl,
      totalPct: pageStats.totalPct,
    };
  const winRate = stats.count > 0 ? (stats.wins / stats.count) * 100 : 0;
  if (els.closedWinCount) els.closedWinCount.textContent = String(stats.wins);
  if (els.closedLossCount) els.closedLossCount.textContent = String(stats.losses);
  if (els.closedPnlAmount) {
    els.closedPnlAmount.textContent = `${stats.totalPnl > 0 ? "+" : ""}${formatNumber(stats.totalPnl, 3)} USDT`;
    els.closedPnlAmount.className = valueClass(stats.totalPnl);
  }
  if (els.closedPnlPctSub) {
    els.closedPnlPctSub.textContent = signedPct(stats.totalPct);
    els.closedPnlPctSub.className = valueClass(stats.totalPct);
  }
  if (els.closedPnlCard) {
    els.closedPnlCard.classList.remove("positive", "negative");
    if (stats.totalPnl > 0) els.closedPnlCard.classList.add("positive");
    if (stats.totalPnl < 0) els.closedPnlCard.classList.add("negative");
  }
  if (els.closedWinRate) {
    els.closedWinRate.textContent = `${winRate.toFixed(1)}%`;
  }
  if (els.closedWinRateRing) {
    els.closedWinRateRing.style.background = `conic-gradient(#20f5cb 0deg ${winRate * 3.6}deg, rgba(133,154,169,0.22) ${winRate * 3.6}deg 360deg)`;
  }
  if (els.closedWinRateCard) {
    els.closedWinRateCard.classList.remove("positive", "negative");
    if (winRate >= 50) els.closedWinRateCard.classList.add("positive");
    if (stats.count > 0 && winRate < 50) els.closedWinRateCard.classList.add("negative");
  }
}

function renderClosedInsights(records, globalInsights = null) {
  const info = (
    globalInsights
      ? {
        recentPnl: safeNumber(globalInsights?.recent_24h?.pnl, 0),
        recentPct: safeNumber(globalInsights?.recent_24h?.pct, 0),
        recentCount: safeNumber(globalInsights?.recent_24h?.count, 0),
        best: String(globalInsights?.symbol_pnl?.best_symbol || "--") !== "--"
          ? [
            String(globalInsights?.symbol_pnl?.best_symbol || "--"),
            { pnl: safeNumber(globalInsights?.symbol_pnl?.best_pnl, 0) },
          ]
          : null,
        worst: String(globalInsights?.symbol_pnl?.worst_symbol || "--") !== "--"
          ? [
            String(globalInsights?.symbol_pnl?.worst_symbol || "--"),
            { pnl: safeNumber(globalInsights?.symbol_pnl?.worst_pnl, 0) },
          ]
          : null,
      }
      : closedInsights(records)
  );
  if (els.recentPnlAmount) {
    els.recentPnlAmount.textContent = `${info.recentPnl > 0 ? "+" : ""}${formatNumber(info.recentPnl, 3)} USDT`;
    els.recentPnlAmount.className = valueClass(info.recentPnl);
  }
  if (els.recentPnlMeta) {
    els.recentPnlMeta.textContent = `${info.recentCount} 笔 / ${signedPct(info.recentPct)}`;
    els.recentPnlMeta.className = valueClass(info.recentPnl);
  }
  if (els.recentPnlCard) {
    els.recentPnlCard.classList.remove("positive", "negative");
    if (info.recentPnl > 0) els.recentPnlCard.classList.add("positive");
    if (info.recentPnl < 0) els.recentPnlCard.classList.add("negative");
  }

  if (els.symbolPnlBest) {
    if (info.best) {
      els.symbolPnlBest.textContent = `最佳: ${info.best[0]} ${info.best[1].pnl > 0 ? "+" : ""}${formatNumber(info.best[1].pnl, 3)}`;
      els.symbolPnlBest.className = valueClass(info.best[1].pnl);
    } else {
      els.symbolPnlBest.textContent = "最佳: --";
      els.symbolPnlBest.className = "";
    }
  }
  if (els.symbolPnlWorst) {
    if (info.worst) {
      els.symbolPnlWorst.textContent = `最弱: ${info.worst[0]} ${info.worst[1].pnl > 0 ? "+" : ""}${formatNumber(info.worst[1].pnl, 3)}`;
      els.symbolPnlWorst.className = valueClass(info.worst[1].pnl);
    } else {
      els.symbolPnlWorst.textContent = "最弱: --";
      els.symbolPnlWorst.className = "";
    }
  }
}

function renderClosedRows(groups) {
  if (!els.closedRows) return;
  if (!groups.length) {
    els.closedRows.innerHTML = state.closedSearchQuery
      ? "<p>未找到匹配的交易对</p>"
      : "<p>暂无平仓记录</p>";
    return;
  }

  const allowedKeys = new Set(groups.map((group) => group.key));
  state.closedExpandedKeys.forEach((key) => {
    if (!allowedKeys.has(key)) state.closedExpandedKeys.delete(key);
  });

  const html = groups.map((group) => {
    const side = normalizeDecision(group.side);
    const sideClass = side === "Long" ? "positive" : "negative";
    const expanded = state.closedExpandedKeys.has(group.key);
    const canExpand = Array.isArray(group.records) && group.records.length > 1;
    const mainRow = `
      <div class="closed-row closed-main-row ${expanded ? "expanded" : ""}" data-closed-toggle="${escapeHtml(group.key)}">
        <span class="closed-main-symbol">
          ${canExpand ? `<button type="button" class="closed-expand ${expanded ? "open" : ""}" data-closed-expand="${escapeHtml(group.key)}">▸</button>` : `<span class="closed-expand-spacer"></span>`}
          <b>${escapeHtml(group.symbol || "--")}</b>
          <i class="open-score">评分 ${Number.isFinite(group.openScore) ? formatNumber(group.openScore, 0) : "--"}</i>
          ${canExpand ? `<em>${group.records.length} 笔</em>` : ""}
        </span>
        <span class="${sideClass}">${escapeHtml(decisionText[side] || "观察")}</span>
        <span>${formatPrice(group.avgEntry)}</span>
        <span>${formatPrice(group.avgExit)}</span>
        <span>${formatNumber(group.qty, 4)}</span>
        <span class="${valueClass(group.pnlAmount)}">
          ${group.pnlAmount > 0 ? "+" : ""}${formatNumber(group.pnlAmount, 3)}
          <small class="${valueClass(group.pnlPct)}">${signedPct(group.pnlPct)}</small>
        </span>
        <span><i class="reason-chip ${reasonClassForGroup(group)}">${escapeHtml(reasonSummaryLabel(group))}</i></span>
        <span>${formatDateTime(group.openedAt)}</span>
        <span>${formatDateTime(group.closedAt)}</span>
        <span class="source-order-id" title="${escapeHtml(sourceOrderSummary(group))}">${escapeHtml(sourceOrderSummary(group))}</span>
        <span class="row-action">
          <button
            type="button"
            class="chart-trigger"
            data-chart-symbol="${escapeHtml(group.symbol || "")}"
            aria-label="查看 ${escapeHtml(group.symbol || "")} 15m 图表"
          >📊</button>
        </span>
      </div>
    `;

    if (!canExpand) return mainRow;
    const detailRows = group.records.map((record, idx) => {
      const recordSide = normalizeDecision(record.side);
      const recordPnlAmount = pnlAmountFromRecord(record);
      const recordPnlPct = safeNumber(record?.pnl_pct, Number.NaN);
      return `
        <div class="closed-sub-row">
          <span>#${idx + 1}</span>
          <span class="${recordSide === "Long" ? "positive" : recordSide === "Short" ? "negative" : "neutral"}">${escapeHtml(decisionText[recordSide] || "观察")}</span>
          <span>${formatPrice(safeNumber(record.entry_price, Number.NaN))}</span>
          <span>${formatPrice(safeNumber(record.close_price, Number.NaN))}</span>
          <span>${formatNumber(safeNumber(record.quantity, Number.NaN), 4)}</span>
          <span class="${valueClass(recordPnlAmount)}">
            ${Number.isFinite(recordPnlAmount) ? `${recordPnlAmount > 0 ? "+" : ""}${formatNumber(recordPnlAmount, 3)}` : "--"}
            <small class="${valueClass(recordPnlPct)}">${signedPct(recordPnlPct)}</small>
          </span>
          <span><i class="reason-chip ${exitReasonClass(record)}">${escapeHtml(exitReasonLabel(record))}</i></span>
          <span>${formatDateTime(openedAtValue(record))}</span>
          <span>${formatDateTime(record.closed_at)}</span>
          <span class="source-order-id" title="${escapeHtml(String(record?.order_id || "--"))}">${escapeHtml(String(record?.order_id || "--"))}</span>
          <span class="row-action">
            <button
              type="button"
              class="chart-trigger"
              data-chart-symbol="${escapeHtml(record.symbol || group.symbol || "")}"
              aria-label="查看 ${escapeHtml(record.symbol || group.symbol || "")} 15m 图表"
            >📊</button>
          </span>
        </div>
      `;
    }).join("");

    return `${mainRow}
      <div class="closed-subpanel" data-closed-detail="${escapeHtml(group.key)}" ${expanded ? "" : "hidden"}>
        <div class="closed-sub-head">
          <span>明细</span>
          <span>方向</span>
          <span>入场价</span>
          <span>出场价</span>
          <span>仓位</span>
          <span>盈亏</span>
          <span>原因</span>
          <span>开仓时间</span>
          <span>平仓时间</span>
          <span>来源ID</span>
          <span>操作</span>
        </div>
        ${detailRows}
      </div>`;
  }).join("");

  els.closedRows.innerHTML = html;
  document.querySelectorAll("[data-closed-toggle]").forEach((row) => {
    row.addEventListener("click", () => {
      const key = String(row.getAttribute("data-closed-toggle") || "");
      if (!key) return;
      const group = groups.find((item) => item.key === key);
      if (!group || !Array.isArray(group.records) || group.records.length <= 1) return;
      if (state.closedExpandedKeys.has(key)) state.closedExpandedKeys.delete(key);
      else state.closedExpandedKeys.add(key);
      renderClosedRows(groups);
    });
  });
}

function filterClosedGroups(groups) {
  return Array.isArray(groups) ? groups : [];
}

function refreshPositionRecordCount() {
  if (!els.positionRecordCount) return;
  const count = state.holdingView === "closed"
    ? (state.closedTotalRecords || state.closedRecordCount)
    : state.openRecordCount;
  els.positionRecordCount.textContent = `(${count}) 笔`;
}

function updateClosedPager(meta = null) {
  const current = Number(meta?.page || state.closedPage || 1);
  const totalPages = Number(meta?.total_pages || state.closedTotalPages || 1);
  const totalRecords = Number(meta?.total_records || state.closedTotalRecords || 0);
  state.closedPage = Math.max(1, current);
  state.closedTotalPages = Math.max(1, totalPages);
  state.closedTotalRecords = Math.max(0, totalRecords);
  if (els.closedPageInfo) {
    els.closedPageInfo.textContent = `第 ${state.closedPage} / ${state.closedTotalPages} 页`;
  }
  if (els.closedPrevPage) {
    els.closedPrevPage.disabled = state.closedPage <= 1;
  }
  if (els.closedNextPage) {
    els.closedNextPage.disabled = state.closedPage >= state.closedTotalPages;
  }
}

function shortLabel(value) {
  return formatNumber(value, Math.abs(value) >= 100 ? 0 : 1);
}

async function fetchJsonWithTimeout(url, timeoutMs = 10000) {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(url, { cache: "no-store", signal: controller.signal });
    if (!response.ok) throw new Error(await response.text());
    return await response.json();
  } finally {
    window.clearTimeout(timer);
  }
}

async function loadChartDrawerDetail(symbol) {
  const target = String(symbol || "").toUpperCase();
  if (!target) return null;
  try {
    const payload = await fetchJsonWithTimeout(`${apiBase}/api/symbol-detail?symbol=${encodeURIComponent(target)}&ts=${Date.now()}`, 8000);
    const detail = payload?.detail && typeof payload.detail === "object" ? payload.detail : null;
    if (detail) {
      if (!detail.detail_generated_at && payload?.generated_at) detail.detail_generated_at = payload.generated_at;
      state.chartDrawerDetailBySymbol[target] = detail;
      return detail;
    }
  } catch (error) {
    console.error("Chart drawer detail failed:", error);
  }
  state.chartDrawerDetailBySymbol[target] = {
    symbol: target,
    detail_source: "live_unavailable",
    detail_generated_at: "",
  };
  return null;
}

async function loadChartDrawerAnalysis(symbol) {
  const target = String(symbol || "").toUpperCase();
  if (!target) return null;
  try {
    const payload = await fetchJsonWithTimeout(`${apiBase}/api/execution/analyze?symbol=${encodeURIComponent(target)}&ts=${Date.now()}`, 10000);
    const analysis = payload?.analysis && typeof payload.analysis === "object" ? payload.analysis : null;
    if (analysis) {
      state.chartDrawerAnalysisBySymbol[target] = analysis;
      return analysis;
    }
  } catch (error) {
    console.error("Chart drawer analysis failed:", error);
  }
  state.chartDrawerAnalysisBySymbol[target] = {
    status: "watch",
    summary: "分析暂时不可用。",
    reasons: [],
    action_hint: "稍后重试。",
    source: "unavailable",
    model: "",
    generated_at: "",
  };
  return null;
}

function normalizeRoute(hash = window.location.hash) {
  const cleaned = String(hash || "").replace(/^#/, "").trim().toLowerCase();
  if (cleaned === "positions") return "positions";
  return "dashboard";
}

function applyRoute(route) {
  state.currentPage = route;
  if (els.dashboardPage) els.dashboardPage.classList.toggle("active", route === "dashboard");
  if (els.positionsPage) els.positionsPage.classList.toggle("active", route === "positions");
  els.navItems.forEach((item) => {
    const target = item.dataset.route === "positions" ? "positions" : "dashboard";
    item.classList.toggle("active", target === route);
  });
}

function syncRoute() {
  applyRoute(normalizeRoute(window.location.hash));
}

function updateConnectionCard() {
  if (!els.connectionStatus) return;
  const runtimeOnline = !!state.runtime?.online;
  const tgStatus = String(els.telegramStatus?.textContent || "");
  const hasExecError = !!state.execution?.exchange_sync_error;
  const majorsFresh = state.majorsLastTickAt && (Date.now() - state.majorsLastTickAt <= 8000);
  let text = "在线";
  let css = "positive";

  if (hasExecError || !runtimeOnline || !majorsFresh) {
    text = hasExecError ? "交易所异常" : "降级";
    css = "negative";
  } else if (tgStatus.includes("只读") || tgStatus.includes("离线")) {
    text = "部分在线";
    css = "watch-text";
  }

  els.connectionStatus.className = css;
  els.connectionStatus.textContent = text;
  const ageSec = state.majorsLastTickAt ? Math.max(0, Math.floor((Date.now() - state.majorsLastTickAt) / 1000)) : -1;
  const wsText = majorsFresh ? "主流行情轮询在线" : "主流行情轮询延迟";
  const ageText = ageSec >= 0 ? `最近更新 ${ageSec}s` : "未收到行情";
  const rcText = "REST轮询";
  const errText = state.majorsLastError ? ` | ${state.majorsLastError}` : "";
  els.connectionStatus.title = `${wsText} | ${ageText} | ${rcText}${errText}`;
}

function shortScanReason(message) {
  const text = String(message || "").trim();
  if (!text) return "未知原因";
  if (text.includes("SilentNotifier")) return "通知模块异常";
  if (text.includes("timeout") || text.includes("timed out")) return "请求超时";
  if (text.includes("WebSocket") || text.includes("ws")) return "WS异常";
  if (text.includes("429") || text.includes("Too Many Requests")) return "限流";
  return text.length > 18 ? `${text.slice(0, 18)}…` : text;
}

async function loadExecutionSummary() {
  if (state.executionLoading) return;
  state.executionLoading = true;
  try {
    const searchQuery = encodeURIComponent(String(state.closedSearchQuery || "").trim());
    const payload = await fetchJsonWithTimeout(
      `${apiBase}/api/execution?ts=${Date.now()}&page=${state.closedPage}&page_size=${state.closedPageSize}&search=${searchQuery}`,
      9000,
    );
    state.execution = payload || null;
    renderExecution(state.execution);
    if (state.opportunities.length) renderSelection();
  } catch (error) {
    console.error("Execution summary failed:", error);
  } finally {
    state.executionLoading = false;
    updateConnectionCard();
  }
}

async function fetchMajorsOnce() {
  try {
    const payload = await fetchJsonWithTimeout(`${apiBase}/api/majors?force=1&ts=${Date.now()}`, 5000);
    const items = Array.isArray(payload?.items) ? payload.items : [];
    if (!items.length) return;
    state.majors = items;
    state.majorsLastTickAt = Date.now();
    state.majorsConnected = true;
    state.majorsLastError = "";
    renderMajors();
    updateConnectionCard();
  } catch (error) {
    state.majorsConnected = false;
    state.majorsLastError = shortScanReason(error?.message || error);
    updateConnectionCard();
  };
}

function renderMajors() {
  if (!els.majorTicker) return;
  const targets = ["BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT"];
  const rows = targets.map((symbol) => state.majors.find((i) => i.symbol === symbol) || {
    symbol,
    price: Number.NaN,
    price_change_24h: Number.NaN,
  });

  els.majorTicker.innerHTML = rows.map((item) => {
    const base = String(item.symbol).replace("USDT", "");
    const chg = safeNumber(item.price_change_24h, Number.NaN);
    return `
      <div class="major-card">
        <span>${escapeHtml(base)} 永续</span>
        <strong>${formatPrice(safeNumber(item.price, Number.NaN))}</strong>
        <em class="${valueClass(chg)}">24h ${signedPct(chg)}</em>
      </div>
    `;
  }).join("");
}

function renderRow(item, index) {
  const active = index === state.selectedIndex ? "active" : "";
  const base = String(item.symbol || "").replace("USDT", "");
  const decision = decisionText[item.decision] || "观察";
  const decisionCss = decisionClass[item.decision] || "watch";
  const delta = safeNumber(item.score_delta);
  const arrow = delta > 0 ? "↑" : delta < 0 ? "↓" : "";
  const deltaClass = valueClass(delta);

  return `
    <tr class="${active}" data-row data-index="${index}">
      <td class="rank">${index + 1}</td>
      <td><span class="symbol-main">${escapeHtml(base)}</span></td>
      <td>${formatPrice(safeNumber(item.price, Number.NaN))}</td>
      <td class="${valueClass(safeNumber(item.price_change_24h, 0))}">${signedPct(safeNumber(item.price_change_24h, Number.NaN))}</td>
      <td class="${valueClass(safeNumber(item.oi_change_pct, 0))}">${signedPct(safeNumber(item.oi_change_pct, Number.NaN))}</td>
      <td>
        <span class="score-badge">${formatNumber(safeNumber(item.score?.final, Number.NaN), 0)}</span>
        <small class="delta-label ${deltaClass}">${arrow}${Math.abs(delta).toFixed(1)}</small>
      </td>
      <td><span class="table-decision ${decisionCss}">${decision}</span></td>
      <td>
        <button
          type="button"
          class="chart-trigger"
          data-chart-symbol="${escapeHtml(item.symbol)}"
          aria-label="查看 ${escapeHtml(base)} 15m 图表"
        >📊</button>
      </td>
    </tr>
  `;
}

function renderEmptySelection() {
  els.selectedSymbol.textContent = "等待信号";
  els.selectedPrice.textContent = "--";
  els.selectedScore.textContent = "--";
  els.decisionPill.className = "decision-pill watch";
  els.decisionPill.textContent = "观察";
  els.analysisMode.textContent = "规则分析";
  els.logicTags.innerHTML = `<span class="badge logic-badge"><b>等待数据</b></span>`;
  els.insightText.textContent = "本轮没有满足条件的标的。";
  els.riskText.textContent = "无信号时不会推送开仓建议。";
  els.detailSubtitle.textContent = "选择一个币种查看结构。";
  els.detailScore.textContent = "--";
  els.scoreValue.textContent = "--";
  els.oiValue.textContent = "--";
  els.anomalyValue.textContent = "--";
  els.anomalyMetrics.innerHTML = `
    <div><span>换手</span><strong>--</strong></div>
    <div><span>持仓</span><strong>--</strong></div>
    <div><span>社交</span><strong>--</strong></div>
    <div><span>动能</span><strong>--</strong></div>
    <div><span>市值</span><strong>--</strong></div>
    <div><span>情绪</span><strong>--</strong></div>
  `;
  els.detailGrid.innerHTML = "";
  els.scoreChart.innerHTML = "";
  els.oiChart.innerHTML = "";
  els.anomalyChart.innerHTML = "";
}

function seriesFromHistory(item, key, fallback) {
  const history = Array.isArray(item.history) ? item.history : [];
  const values = history.map((point) => safeNumber(point[key], Number.NaN)).filter(Number.isFinite);
  if (values.length >= 2) return values;
  const current = safeNumber(fallback);
  return [current, current];
}

function renderLineChart(svg, values, tone) {
  const safeValues = values.map((v) => safeNumber(v));
  const width = 520;
  const height = 130;
  const padding = { top: 10, bottom: 20, left: 40, right: 10 };
  const plotWidth = width - padding.left - padding.right;
  const plotHeight = height - padding.top - padding.bottom;

  const min = Math.min(...safeValues);
  const max = Math.max(...safeValues);
  const range = (max - min) || 1;

  const points = safeValues.map((value, i) => ({
    x: padding.left + (i / Math.max(safeValues.length - 1, 1)) * plotWidth,
    y: padding.top + (1 - (value - min) / range) * plotHeight,
  }));
  const pointText = points.map((p) => `${p.x},${p.y}`).join(" ");
  const areaText = [
    `${padding.left},${height - padding.bottom}`,
    pointText,
    `${width - padding.right},${height - padding.bottom}`,
  ].join(" ");
  const latest = safeValues.at(-1) || 0;
  const lastPoint = points.at(-1) || { x: width - padding.right, y: height / 2 };
  const stroke = tone === "blue" ? "#50a7ff" : "#20f5cb";
  const gridRows = [0, 0.5, 1].map((row) => {
    const y = padding.top + row * plotHeight;
    return `<line class="chart-grid" x1="${padding.left}" y1="${y}" x2="${width - padding.right}" y2="${y}" />`;
  }).join("");

  svg.innerHTML = `
    ${gridRows}
    <polygon class="chart-area" points="${areaText}"></polygon>
    <polyline class="chart-line" points="${pointText}" stroke="${stroke}"></polyline>
    <circle class="chart-point" cx="${lastPoint.x}" cy="${lastPoint.y}" r="4"></circle>
    <text class="chart-label" x="${padding.left}" y="${height - 4}">${escapeHtml(String(values.length))} 次扫描</text>
    <rect class="chart-badge" x="${width - 58}" y="9" width="48" height="20" rx="4"></rect>
    <text class="chart-badge-text" x="${width - 34}" y="23" text-anchor="middle">${escapeHtml(shortLabel(latest))}</text>
  `;
}

function radarPoint(center, radius, index, total) {
  const angle = -Math.PI / 2 + index * (Math.PI * 2 / total);
  return {
    x: Math.round((center.x + Math.cos(angle) * radius) * 100) / 100,
    y: Math.round((center.y + Math.sin(angle) * radius) * 100) / 100,
  };
}

function priceMomentumScore(item) {
  if (item?.score && Number.isFinite(Number(item.score.momentum))) {
    return Math.max(0, Math.min(100, Number(item.score.momentum)));
  }
  const raw = 48
    + safeNumber(item.price_change_5m) * 4
    + safeNumber(item.price_change_15m) * 3
    + safeNumber(item.price_change_1h) * 1.5
    + safeNumber(item.range_position_1h_pct, 50) * 0.18
    - safeNumber(item.pullback_from_1h_high_pct) * 2.2;
  return Math.max(0, Math.min(100, raw));
}

function renderRadarChart(svg, item, metrics = {}) {
  const momentumValue = Number.isFinite(metrics.momentum) ? metrics.momentum : scoreMomentumValue(item);
  const marketCapValue = Number.isFinite(metrics.marketCap) ? metrics.marketCap : scoreMarketCapValue(item);
  const sentimentValue = Number.isFinite(metrics.sentiment) ? metrics.sentiment : scoreSentimentValue(item);
  const dimensions = [
    { label: "换手", value: safeNumber(item.score.turnover, safeNumber(item.score.volume)) },
    { label: "持仓", value: safeNumber(item.score.oi) },
    { label: "社交", value: safeNumber(item.score.social) },
    { label: "动能", value: momentumValue },
    { label: "市值", value: marketCapValue },
    { label: "情绪", value: sentimentValue },
  ];
  const center = { x: 180, y: 86 };
  const radius = 60;
  const rings = [0.33, 0.66, 1].map((scale) => {
    const points = dimensions.map((_, idx) => radarPoint(center, radius * scale, idx, dimensions.length));
    return `<polygon class="radar-grid" points="${points.map((p) => `${p.x},${p.y}`).join(" ")}"></polygon>`;
  }).join("");
  const axes = dimensions.map((dimension, idx) => {
    const end = radarPoint(center, radius, idx, dimensions.length);
    const label = radarPoint(center, radius + 18, idx, dimensions.length);
    return `
      <line class="radar-axis" x1="${center.x}" y1="${center.y}" x2="${end.x}" y2="${end.y}"></line>
      <text class="radar-label" x="${label.x}" y="${label.y}" text-anchor="middle">${escapeHtml(dimension.label)}</text>
    `;
  }).join("");
  const areaPoints = dimensions.map((dimension, idx) => {
    const valueRadius = radius * Math.max(0, Math.min(100, dimension.value)) / 100;
    return radarPoint(center, valueRadius, idx, dimensions.length);
  });

  svg.innerHTML = `
    ${rings}
    ${axes}
    <polygon class="radar-area" points="${areaPoints.map((p) => `${p.x},${p.y}`).join(" ")}"></polygon>
    ${areaPoints.map((p) => `<circle class="radar-point" cx="${p.x}" cy="${p.y}" r="4"></circle>`).join("")}
    <text class="radar-center" x="${center.x}" y="${center.y + 4}" text-anchor="middle">${formatNumber(safeNumber(item.score.final, 0), 0)}</text>
  `;
}

function renderSelection() {
  const item = state.opportunities[state.selectedIndex];
  if (!item) {
    renderEmptySelection();
    return;
  }

  const scoreDelta = safeNumber(item.score_delta);
  const heatDelta = safeNumber(item.heat_delta);
  const oiDelta = safeNumber(item.oi_delta);
  const turnoverScore = safeNumber(item.score.turnover, safeNumber(item.score.volume));
  const momentumScore = scoreMomentumValue(item);
  const marketCapScore = scoreMarketCapValue(item);
  const intradayScore = scoreIntradayValue(item);
  const sentimentScore = scoreSentimentValue(item);

  document.querySelectorAll("[data-row]").forEach((row) => {
    row.classList.toggle("active", Number(row.dataset.index) === state.selectedIndex);
  });

  const decision = decisionText[item.decision] || "观察";
  const decisionCss = decisionClass[item.decision] || "watch";
  els.selectedSymbol.textContent = item.symbol;
  els.selectedPrice.textContent = formatPrice(safeNumber(item.price, Number.NaN));
  els.selectedScore.textContent = `${formatNumber(safeNumber(item.score?.final, Number.NaN), 0)} ${scoreDelta > 0 ? "↑" : scoreDelta < 0 ? "↓" : ""}`;
  els.decisionPill.className = `decision-pill ${decisionCss}`;
  els.decisionPill.textContent = decision;
  els.analysisMode.textContent = item.analysis_source === "ai"
    ? `模型：${item.analysis_model || "gpt-5.4-mini"}`
    : "规则分析";
  els.detailSubtitle.textContent = `${item.symbol} 当前结构`;
  els.detailScore.textContent = `评分 ${formatNumber(safeNumber(item.score?.final, Number.NaN), 0)}`;
  els.scoreValue.textContent = formatNumber(safeNumber(item.score?.final, Number.NaN), 0);
  els.oiValue.textContent = formatNumber(safeNumber(item.large_order_net_inflow, Number.NaN), 2);
  els.anomalyValue.textContent = formatNumber(safeNumber(item.score?.final, Number.NaN), 0);

  const logicTags = (item.tags || []).map((tag) => ({ text: tag, kind: "logic-badge" }));
  const keywordTags = (item.keywords || [])
    .filter((k) => typeof k === "string" && k.trim() !== "")
    .map((k) => {
      const normalized = k.startsWith("#") ? k.toLowerCase() : `#${k.toLowerCase()}`;
      const mapped = tagDictionary[normalized];
      return mapped ? { text: mapped.text, kind: mapped.class } : { text: normalized, kind: "coin-tag" };
    });

  els.logicTags.innerHTML = [...logicTags, ...keywordTags]
    .map((tag) => `<span class="badge ${tag.kind}"><b>${escapeHtml(tag.text)}</b></span>`)
    .join("");

  els.anomalyMetrics.innerHTML = `
    <div><span>换手</span><strong>${formatNumber(turnoverScore, 0)}</strong></div>
    <div><span>持仓</span><strong>${formatNumber(safeNumber(item.score?.oi, Number.NaN), 0)}</strong></div>
    <div><span>社交</span><strong>${formatNumber(safeNumber(item.score?.social, Number.NaN), 0)}</strong></div>
    <div><span>动能</span><strong>${formatNumber(momentumScore, 0)}</strong></div>
    <div><span>市值</span><strong>${formatNumber(marketCapScore, 0)}</strong></div>
    <div><span>情绪</span><strong>${formatNumber(sentimentScore, 0)}</strong></div>
  `;

  els.insightText.textContent = item.insight || "--";
  els.riskText.textContent = item.risk_note || "--";

  const heatArrow = heatDelta > 0 ? "↑" : heatDelta < 0 ? "↓" : "";
  const oiArrow = oiDelta > 0 ? "↑" : oiDelta < 0 ? "↓" : "";

  els.detailGrid.innerHTML = `
    <div><span>价格</span><strong>${formatPrice(safeNumber(item.price, Number.NaN))}</strong></div>
    <div><span>24h</span><strong class="${valueClass(safeNumber(item.price_change_24h, 0))}">${signedPct(safeNumber(item.price_change_24h, Number.NaN))}</strong></div>
    <div><span>OI变化</span><strong class="${valueClass(safeNumber(item.oi_change_pct, 0))}">${signedPct(safeNumber(item.oi_change_pct, Number.NaN))} <small>${oiArrow}</small></strong></div>
    <div><span>社交热度</span><strong>${formatNumber(safeNumber(item.heat_score, Number.NaN), 1)} <small class="${valueClass(heatDelta)}">${heatArrow}</small></strong></div>
    <div><span>5m</span><strong class="${valueClass(safeNumber(item.price_change_5m, 0))}">${signedPct(safeNumber(item.price_change_5m, Number.NaN))}</strong></div>
    <div><span>15m</span><strong class="${valueClass(safeNumber(item.price_change_15m, 0))}">${signedPct(safeNumber(item.price_change_15m, Number.NaN))}</strong></div>
    <div><span>1h</span><strong class="${valueClass(safeNumber(item.price_change_1h, 0))}">${signedPct(safeNumber(item.price_change_1h, Number.NaN))}</strong></div>
    <div><span>1h回撤</span><strong class="negative">${formatNumber(safeNumber(item.pullback_from_1h_high_pct, 0), 1)}%</strong></div>
    <div><span>1h反弹</span><strong class="positive">${formatNumber(safeNumber(item.rebound_from_1h_low_pct, 0), 1)}%</strong></div>
    <div><span>资金费率</span><strong class="${valueClass(safeNumber(item.funding_rate, 0))}">${formatNumber(safeNumber(item.funding_rate, 0) * 100, 4)}%</strong></div>
    <div><span>换手分</span><strong>${formatNumber(turnoverScore, 0)}</strong></div>
    <div><span>动能分</span><strong>${formatNumber(momentumScore, 0)}</strong></div>
    <div><span>市值分层</span><strong>${formatNumber(marketCapScore, 0)}</strong></div>
    <div><span>日内位置</span><strong>${formatNumber(intradayScore, 0)}</strong></div>
    <div><span>情绪方向</span><strong>${formatNumber(sentimentScore, 0)}</strong></div>
  `;

  const scoreSeries = seriesFromHistory(item, "score_final", safeNumber(item.score?.final, 0));
  const oiSeries = seriesFromHistory(item, "large_order_net_inflow", safeNumber(item.large_order_net_inflow, 0));
  renderRadarChart(els.anomalyChart, item, {
    momentum: momentumScore,
    marketCap: marketCapScore,
    sentiment: sentimentScore,
  });
  renderLineChart(els.scoreChart, scoreSeries, "green");
  renderLineChart(els.oiChart, oiSeries, "blue");
  renderFeed();
}

function renderFeed() {
  if (!els.feedList) return;
  if (!state.logsExpanded) return;
  const rows = state.opportunities.slice(0, 8).map((item) => {
    const type = item.decision === "Watch" ? "观察" : "信号";
    const status = item.decision === "Watch" ? "未推送" : "待确认";
    const message = `${item.symbol}: ${decisionText[item.decision] || "观察"}，评分 ${formatNumber(safeNumber(item.score?.final, Number.NaN), 0)}`;
    return `
      <div class="log-row">
        <span>${escapeHtml(els.updatedAt?.textContent || "--")}</span>
        <span>${type}</span>
        <span>${escapeHtml(message)}</span>
        <span>${status}</span>
      </div>
    `;
  }).join("");
  els.feedList.innerHTML = rows || "<p>暂无信号。</p>";
}

function renderExecution(execution) {
  if (!execution) {
    syncPositionPricePoll([]);
    if (els.holdingMode) els.holdingMode.textContent = "实盘模式";
    if (els.executionEnabled) els.executionEnabled.textContent = "--";
    if (els.openPositions) els.openPositions.textContent = "0";
    if (els.openFloatingPnl) els.openFloatingPnl.textContent = "浮动盈亏 0.000 USDT";
    if (els.openFloatingPct) els.openFloatingPct.textContent = "0.00%";
    if (els.lastExecutionEvent) els.lastExecutionEvent.textContent = "--";
    state.openRecordCount = 0;
    state.closedRecordCount = 0;
    state.closedTotalRecords = 0;
    state.closedTotalPages = 1;
    state.closedPage = 1;
    state.closedExpandedKeys.clear();
    refreshPositionRecordCount();
    updateClosedStats([], { count: 0, wins: 0, losses: 0, total_pnl: 0, total_pct: 0 });
    renderClosedInsights([]);
    updateClosedPager({ page: 1, total_pages: 1, total_records: 0 });
    if (els.positionRows) els.positionRows.innerHTML = "<p>暂无持仓</p>";
    if (els.closedRows) els.closedRows.innerHTML = "<p>暂无平仓记录</p>";
    return;
  }

  if (els.holdingMode) els.holdingMode.textContent = "实盘模式";
  if (els.executionEnabled) {
    const restFresh = state.positionPriceRestConnected
      && (Date.now() - safeNumber(state.positionPriceUpdatedAt, 0) <= 15000);
    const priceChannel = restFresh ? "REST在线" : "REST兜底";
    const sourceMap = {
      exchange: `${priceChannel} / 交易所`,
      local_state: `${priceChannel} / \u672c\u5730`,
      cache: `${priceChannel} / \u7f13\u5b58`,
    };
    const sourceText = sourceMap[String(execution.source || "")] || "\u672a\u77e5";
    els.executionEnabled.textContent = execution.enabled ? sourceText : "关闭";
  }
  if (els.openPositions) els.openPositions.textContent = String(safeNumber(execution.open_positions, 0));

  const lastEvent = execution.last_event || {};
  if (els.lastExecutionEvent) {
    if (execution.exchange_sync_error) {
      els.lastExecutionEvent.textContent = `同步失败：${execution.exchange_sync_error}`;
    } else if (execution.exchange_sync_warning) {
      els.lastExecutionEvent.textContent = `同步警告：${execution.exchange_sync_warning}`;
    } else if (lastEvent.symbol) {
      els.lastExecutionEvent.textContent = `${lastEvent.symbol} ${lastEvent.side || "--"} ${lastEvent.reason || "--"}`;
    } else {
      els.lastExecutionEvent.textContent = "--";
    }
  }

  const positions = (Array.isArray(execution.positions) ? execution.positions : [])
    .slice()
    .sort((a, b) => {
      const ta = Date.parse(String(openedAtValue(a) || "")) || 0;
      const tb = Date.parse(String(openedAtValue(b) || "")) || 0;
      return tb - ta;
    });
  syncPositionPricePoll(positions);
  const floatingPnlAmount = positions.reduce((sum, pos) => sum + safeNumber(pnlAmountForPosition(pos), 0), 0);
  const floatingEntry = positions.reduce((sum, pos) => {
    const qty = Math.abs(safeNumber(pos?.remaining_quantity ?? pos?.quantity, 0));
    const entry = safeNumber(pos?.entry_price, 0);
    return sum + qty * entry;
  }, 0);
  const floatingPnlPct = floatingEntry > 0 ? (floatingPnlAmount / floatingEntry) * 100 : 0;
  if (els.openFloatingPnl) {
    els.openFloatingPnl.textContent = `浮动盈亏 ${floatingPnlAmount > 0 ? "+" : ""}${formatNumber(floatingPnlAmount, 3)} USDT`;
    els.openFloatingPnl.className = valueClass(floatingPnlAmount);
  }
  if (els.openFloatingPct) {
    els.openFloatingPct.textContent = signedPct(floatingPnlPct);
    els.openFloatingPct.className = valueClass(floatingPnlPct);
  }
  const closed = Array.isArray(execution.closed_records) ? execution.closed_records : [];
  const closedMeta = execution.closed_pagination || {};
  const closedGroups = buildClosedTradeGroups(closed);
  const filteredClosedGroups = filterClosedGroups(closedGroups);
  state.openRecordCount = positions.length;
  state.closedRecordCount = safeNumber(closedMeta.total_records, filteredClosedGroups.length);
  state.closedTotalRecords = safeNumber(closedMeta.total_records, closed.length);
  state.closedTotalPages = Math.max(1, safeNumber(closedMeta.total_pages, 1));
  state.closedPage = Math.max(1, safeNumber(closedMeta.page, state.closedPage));
  refreshPositionRecordCount();
  updateClosedStats(closedGroups, execution.closed_stats || null);
  renderClosedInsights(closed, execution.closed_insights || null);
  updateClosedPager({
    page: state.closedPage,
    total_pages: state.closedTotalPages,
    total_records: state.closedTotalRecords,
  });

  if (!els.positionRows || !els.closedRows) return;

  if (!positions.length) {
    els.positionRows.innerHTML = execution.exchange_sync_error
      ? `<p>账户持仓读取失败：${escapeHtml(execution.exchange_sync_error)}</p>`
      : "<p>暂无持仓</p>";
  } else {
    els.positionRows.innerHTML = positions.map((position) => {
      const decision = normalizeDecision(position.decision);
      const sideCls = decision === "Long" ? "positive" : decision === "Short" ? "negative" : "neutral";
      const pnlPct = pnlPctForPosition(position);
      const pnlAmount = pnlAmountForPosition(position);
      const quantity = safeNumber(position.remaining_quantity ?? position.quantity, Number.NaN);
      const entry = safeNumber(position.entry_price, Number.NaN);
      const mark = effectiveMarkPrice(position);
      const stopLoss = safeNumber(position.stop_loss_price, Number.NaN);
      const takeProfit = safeNumber(position.take_profit_price, Number.NaN);
      const margin = marginEstimateForPosition(position);
      const stopOrLock = Number.isFinite(stopLoss)
        ? formatPrice(stopLoss)
        : (position.trail_active ? "动态止损" : "--");
      const phaseMeta = tacticalPhaseMeta(position);
      const roi = roiProgress(position);
      const activeDetail = String(state.chartDrawerSymbol || "").toUpperCase() === String(position.symbol || "").toUpperCase();
      return `
        <div class="holding-row ${activeDetail ? "detail-active" : ""}" data-position-symbol="${escapeHtml(position.symbol || "")}">
          <span class="holding-asset">
            <b>${escapeHtml(position.symbol || "--")}</b>
            <i class="phase-badge ${phaseMeta.cls}">${escapeHtml(phaseMeta.text)}</i>
          </span>
          <span class="holding-side ${sideCls}">${escapeHtml(decisionText[decision] || "观察")}</span>
          <span class="score-col">${Number.isFinite(openScoreValue(position)) ? formatNumber(openScoreValue(position), 0) : "--"}</span>
          <span>${formatPrice(entry)}</span>
          <span>${formatNumber(quantity, 4)}</span>
          <span>${Number.isFinite(margin) ? formatNumber(margin, 2) : "--"}</span>
          <span>${stopOrLock}${Number.isFinite(takeProfit) ? ` / ${formatPrice(takeProfit)}` : ""}</span>
          <span>${formatPrice(mark)}</span>
          <span class="roi-cell">
            <b class="${valueClass(pnlPct)}">${signedPct(pnlPct)}</b>
            <small class="${valueClass(pnlAmount)}">${Number.isFinite(pnlAmount) ? `${pnlAmount > 0 ? "+" : ""}${formatNumber(pnlAmount, 3)} USDT` : "--"}</small>
            <i class="roi-track ${roi.hasTarget ? "" : "no-target"}">
              <em class="roi-loss" style="width:${roi.lossBar.toFixed(1)}%"></em>
              <em class="roi-win" style="width:${roi.winBar.toFixed(1)}%"></em>
              <em class="roi-mid"></em>
            </i>
          </span>
          <span>
            <button
              type="button"
              class="manual-close-btn"
              data-manual-close-symbol="${escapeHtml(position.symbol || "")}"
              data-manual-close-price="${Number.isFinite(mark) ? String(mark) : ""}"
            >平仓</button>
          </span>
          <span>${formatDateTime(openedAtValue(position))}</span>
          <span class="row-action">
            <button
              type="button"
              class="chart-trigger"
              data-chart-symbol="${escapeHtml(position.symbol || "")}"
              aria-label="查看 ${escapeHtml(position.symbol || "")} 15m 图表"
            >📊</button>
          </span>
        </div>
      `;
    }).join("");
  }

  renderClosedRows(filteredClosedGroups);
  bindChartTriggers();
  if (state.chartDrawerSymbol) renderChartDrawerDetails(state.chartDrawerSymbol);
  document.querySelectorAll("[data-manual-close-symbol]").forEach((button) => {
    button.onclick = () => manualClosePosition(
      button.getAttribute("data-manual-close-symbol") || "",
      safeNumber(button.getAttribute("data-manual-close-price"), Number.NaN),
      button,
    );
  });
}

async function fetchPositionPricesOnce(symbols) {
  if (!Array.isArray(symbols) || !symbols.length) {
    state.positionPriceBySymbol = {};
    state.positionPriceRestConnected = false;
    return;
  }
  try {
    const payload = await fetchJsonWithTimeout(
      `${apiBase}/api/mark-prices?symbols=${encodeURIComponent(symbols.join(","))}&force=1&ts=${Date.now()}`,
      5000,
    );
    const items = Array.isArray(payload?.items) ? payload.items : [];
    const nextMap = {};
    items.forEach((item) => {
      const symbol = String(item?.symbol || "").toUpperCase();
      const mark = safeNumber(item?.mark_price, Number.NaN);
      if (symbol && Number.isFinite(mark)) nextMap[symbol] = mark;
    });
    state.positionPriceBySymbol = nextMap;
    state.positionPriceUpdatedAt = Date.now();
    state.positionPriceRestConnected = true;
    if (!state.executionLoading && state.execution) renderExecution(state.execution);
  } catch (_error) {
    state.positionPriceRestConnected = false;
  }
}

function syncPositionPricePoll(positions) {
  const symbols = (Array.isArray(positions) ? positions : [])
    .map((p) => String(p?.symbol || "").toUpperCase())
    .filter(Boolean)
    .sort();
  const nextKey = symbols.join(",");
  const prevKey = (state.positionPriceSymbols || []).join(",");
  state.positionPriceSymbols = [...symbols];
  const nextMap = {};
  symbols.forEach((s) => {
    const cached = safeNumber(state.positionPriceBySymbol?.[s], Number.NaN);
    if (Number.isFinite(cached)) nextMap[s] = cached;
  });
  state.positionPriceBySymbol = nextMap;
  if (nextKey !== prevKey || !state.positionPriceUpdatedAt || Date.now() - state.positionPriceUpdatedAt > 3000) {
    fetchPositionPricesOnce(symbols);
  }
}

function exitReasonLabel(record) {
  const reason = String(record?.reason || "");
  const audit = String(record?.audit_tag || "");
  const labels = {
    tp1: "🎯 达到目标1(收割)",
    tp2: "🎯 达到目标2(收割)",
    momentum_trim: "⚖️ 动量转弱(减仓)",
    momentum_exit: "⚡ 动量失真(逃顶)",
    exchange_sync_close: "🔄 交易所已平仓",
    exchange_sync_partial: "🔄 交易所部分平仓",
  };
  if (reason === "exchange_sync_close") {
    if (audit === "exchange_take_profit_market") return "🎯 交易所止盈触发";
    if (audit === "exchange_algo_stop_market" || audit === "exchange_stop_market") return "🛡️ 交易所止损触发";
    if (audit === "exchange_force_close") return "⛔ 交易所强平";
    if (audit === "exchange_close_position_market") return "🔄 交易所市价平仓";
  }
  if (reason === "stop_loss") return safeNumber(record?.pnl_pct, 0) >= 0 ? "🛡️ 触发止损(保本离场)" : "🛡️ 触发止损(离场)";
  return labels[reason] || (String(record?.status || "") === "PARTIAL" ? "🧩 部分平仓" : "✅ 全部平仓");
}

function renderScan(data) {
  state.latestScan = data;
  state.runtime = data.signal_runtime || {};
  state.opportunities = Array.isArray(data.opportunities)
    ? data.opportunities.map((item) => ({
      ...item,
      detail_source: "current_scan",
      detail_generated_at: data.generated_at_text || data.generated_at || "",
    }))
    : [];

  const topHeat = average(state.opportunities.map((o) => safeNumber(o.heat_score, Number.NaN)));
  const activeSignals = state.opportunities.filter((o) => o.decision === "Long" || o.decision === "Short").length;

  if (els.updatedAt) els.updatedAt.textContent = data.generated_at_text || "--";
  if (els.insightTime) els.insightTime.textContent = `数据时间：${data.generated_at_text || "--"}`;
  if (els.marketHeat) els.marketHeat.textContent = `${formatNumber(topHeat, 0)} / 100`;
  if (els.heatFill) els.heatFill.style.width = `${Math.max(0, Math.min(100, topHeat || 0))}%`;
  if (els.alertCount) els.alertCount.textContent = `${activeSignals} 个信号`;
  if (els.telegramStatus) els.telegramStatus.textContent = state.runtime.status_text || "页面只读";
  if (els.candidateCount) els.candidateCount.textContent = data.candidate_count ?? "--";
  if (els.demonCount) els.demonCount.textContent = data.demon_count ?? "--";

  if (els.connectionText) {
    if (data.scan_error) {
      els.connectionText.textContent = `扫描回退中 · ${shortScanReason(data.scan_error)}`;
      els.connectionText.title = String(data.scan_error);
    } else if (data.scan_warning) {
      els.connectionText.textContent = `扫描降级中 · ${shortScanReason(data.scan_warning)}`;
      els.connectionText.title = String(data.scan_warning);
    } else {
      els.connectionText.textContent = state.runtime.online ? "独立扫描中" : "页面扫描中";
      els.connectionText.title = "";
    }
  }

  if (!els.tokenRows) {
    renderFeed();
    updateConnectionCard();
    return;
  }

  if (!state.opportunities.length) {
    els.tokenRows.innerHTML = `
      <tr class="empty-row">
        <td colspan="8">本轮没有通过过滤的妖币标的</td>
      </tr>
    `;
    renderEmptySelection();
  } else {
    if (state.selectedIndex >= state.opportunities.length) state.selectedIndex = 0;
    els.tokenRows.innerHTML = state.opportunities.map((item, index) => renderRow(item, index)).join("");
    document.querySelectorAll("[data-row]").forEach((row) => {
      row.onclick = () => {
        state.selectedIndex = Number(row.dataset.index);
        renderSelection();
      };
    });
    bindChartTriggers();
    renderSelection();
  }

  renderFeed();
  updateConnectionCard();
}

function bindChartTriggers() {
  document.querySelectorAll("[data-chart-symbol]").forEach((button) => {
    button.onclick = (event) => {
      event.stopPropagation();
      openChartDrawer(button.dataset.chartSymbol || "");
    };
  });
  document.querySelectorAll(".holding-row[data-position-symbol]").forEach((row) => {
    row.onclick = (event) => {
      if (event.target.closest("button")) return;
      openChartDrawer(row.dataset.positionSymbol || "");
    };
  });
  document.querySelectorAll(".holding-row .row-action, .closed-row .row-action, .closed-sub-row .row-action").forEach((cell) => {
    cell.style.gridColumn = "-1";
  });
}

async function manualClosePosition(symbol, price, triggerButton) {
  const target = String(symbol || "").trim().toUpperCase();
  if (!target) return;
  if (!window.confirm(`确认手动平仓 ${target} ?`)) return;
  if (triggerButton) triggerButton.disabled = true;
  try {
    const response = await fetch(`${apiBase}/api/execution/close`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        symbol: target,
        price: safeNumber(price, Number.NaN),
      }),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok || !payload?.ok) {
      const message = payload?.error || `HTTP ${response.status}`;
      window.alert(`手动平仓失败：${message}`);
      return;
    }
    await loadExecutionSummary();
  } catch (error) {
    window.alert(`手动平仓失败：${error?.message || error}`);
  } finally {
    if (triggerButton) triggerButton.disabled = false;
  }
}

async function loadScan(force = false) {
  if (state.loading) return;
  state.loading = true;
  if (els.refreshButton) {
    els.refreshButton.disabled = true;
    els.refreshButton.textContent = "扫描中";
  }
  try {
    const endpoint = `${apiBase}/api/scan${force ? "?force=1" : ""}`;
    const data = await fetchJsonWithTimeout(endpoint, 12000);
    if (!data || typeof data !== "object") throw new Error("invalid scan payload");
    renderScan(data);
    await loadExecutionSummary();
  } catch (error) {
    console.error("Scan failed:", error);
  } finally {
    state.loading = false;
    if (els.refreshButton) {
      els.refreshButton.disabled = false;
      els.refreshButton.textContent = "立即刷新";
    }
    updateConnectionCard();
  }
}

function toggleLogsDrawer(forceOpen) {
  if (!els.logsDrawerBody || !els.logsDrawerToggle || !els.logsDrawerLabel) {
    state.logsExpanded = true;
    renderFeed();
    return;
  }
  state.logsExpanded = forceOpen ?? !state.logsExpanded;
  els.logsDrawerBody.classList.toggle("collapsed", !state.logsExpanded);
  els.logsDrawerToggle.setAttribute("aria-expanded", String(state.logsExpanded));
  els.logsDrawerLabel.textContent = state.logsExpanded ? "收起" : "展开";
  renderFeed();
}

function setHoldingView(view) {
  const next = view === "closed" ? "closed" : "open";
  state.holdingView = next;
  if (els.holdingOpenWrap) els.holdingOpenWrap.hidden = next !== "open";
  if (els.holdingClosedWrap) els.holdingClosedWrap.hidden = next !== "closed";
  refreshPositionRecordCount();
  if (!els.holdingTabs) return;
  els.holdingTabs.querySelectorAll("[data-holding-view]").forEach((button) => {
    button.classList.toggle("active", button.dataset.holdingView === next);
  });
}

function applyViewportMode() {
  const compact = window.innerWidth < 1280 || window.innerHeight < 760;
  document.body.classList.toggle("compact-panels", compact);
  if (compact) {
    if (els.holdingTabs) els.holdingTabs.style.display = "grid";
    if (els.holdingOpenWrap) els.holdingOpenWrap.hidden = false;
    if (els.holdingClosedWrap) els.holdingClosedWrap.hidden = false;
    if (!state.logsExpanded) toggleLogsDrawer(true);
    return;
  }
  if (els.holdingTabs) els.holdingTabs.style.display = "grid";
  setHoldingView(state.holdingView);
  toggleLogsDrawer(true);
}

async function openChartDrawer(symbol) {
  if (!symbol) return;
  const item = state.opportunities.find((entry) => entry.symbol === symbol);
  els.chartDrawerBackdrop.hidden = false;
  els.chartDrawer.classList.add("open");
  els.chartDrawer.setAttribute("aria-hidden", "false");
  requestAnimationFrame(() => syncChartDrawerSize(true));
  els.chartDrawerTitle.textContent = `${String(symbol).replace("USDT", "")} 15m K线`;
  els.chartDrawerMeta.textContent = "读取中...";
  els.chartDrawerDecision.textContent = item ? (decisionText[item.decision] || "观察") : "观察";
  els.chartDrawerPrice.textContent = item ? formatPrice(safeNumber(item.price, Number.NaN)) : "--";
  els.chartDrawerChange.textContent = `-- (${state.chartDrawerInterval})`;

  try {
    const response = await fetch(`${apiBase}/api/klines?symbol=${encodeURIComponent(symbol)}&interval=15m&limit=96`, { cache: "no-store" });
    if (!response.ok) throw new Error(await response.text());
    const payload = await response.json();
    renderChartDrawer(Array.isArray(payload.items) ? payload.items : []);
    renderChartLevels(symbol);
    els.chartDrawerMeta.textContent = `${symbol} / 15m / 最近 ${Array.isArray(payload.items) ? payload.items.length : 0} 根`;
  } catch (error) {
    console.error("Chart drawer failed:", error);
    els.chartDrawerMeta.textContent = "读取失败";
    renderChartDrawer([]);
    clearChartPriceLines();
  }
}

function closeChartDrawer() {
  els.chartDrawer.classList.remove("open");
  els.chartDrawer.setAttribute("aria-hidden", "true");
  els.chartDrawerBackdrop.hidden = true;
  clearChartPriceLines();
}

const SHANGHAI_OFFSET_MS = 8 * 60 * 60 * 1000;

function formatShanghaiTimeLabel(timeValue, withSeconds = false) {
  let unixSeconds = Number.NaN;
  if (typeof timeValue === "number" && Number.isFinite(timeValue)) {
    unixSeconds = timeValue;
  } else if (timeValue && typeof timeValue === "object" && Number.isFinite(timeValue.timestamp)) {
    unixSeconds = timeValue.timestamp;
  }
  if (!Number.isFinite(unixSeconds) || unixSeconds <= 0) return "--";
  const utcMs = unixSeconds * 1000;
  const shanghai = new Date(utcMs + SHANGHAI_OFFSET_MS);
  const pad2 = (n) => String(n).padStart(2, "0");
  const yyyy = shanghai.getUTCFullYear();
  const mm = pad2(shanghai.getUTCMonth() + 1);
  const dd = pad2(shanghai.getUTCDate());
  const hh = pad2(shanghai.getUTCHours());
  const mi = pad2(shanghai.getUTCMinutes());
  const ss = pad2(shanghai.getUTCSeconds());
  return withSeconds ? `${yyyy}-${mm}-${dd} ${hh}:${mi}:${ss}` : `${hh}:${mi}`;
}

function shouldRenderShanghaiTick(timeValue) {
  let unixSeconds = Number.NaN;
  if (typeof timeValue === "number" && Number.isFinite(timeValue)) {
    unixSeconds = timeValue;
  } else if (timeValue && typeof timeValue === "object" && Number.isFinite(timeValue.timestamp)) {
    unixSeconds = timeValue.timestamp;
  }
  if (!Number.isFinite(unixSeconds) || unixSeconds <= 0) return false;
  const shanghai = new Date(unixSeconds * 1000 + SHANGHAI_OFFSET_MS);
  const hour = shanghai.getUTCHours();
  const minute = shanghai.getUTCMinutes();
  if (minute !== 0) return false;
  const interval = String(state.chartDrawerInterval || "15m").toLowerCase();
  const mod = interval === "1h" ? 2 : 3;
  return hour % mod === 0;
}

function ensureChartDrawer() {
  if (state.chartDrawerChart) return;
  const initialWidth = Math.max(
    640,
    els.chartDrawerCanvas?.parentElement?.clientWidth || 0,
    els.chartDrawerCanvas?.clientWidth || 0,
  );
  const initialHeight = Math.max(480, els.chartDrawerCanvas?.clientHeight || 0);
  const chart = window.LightweightCharts.createChart(els.chartDrawerCanvas, {
    layout: { background: { color: "#081018" }, textColor: "#96aab8" },
    grid: {
      vertLines: { color: "rgba(122, 141, 153, 0.10)" },
      horzLines: { color: "rgba(122, 141, 153, 0.10)" },
    },
    rightPriceScale: {
      visible: true,
      borderColor: "rgba(133, 154, 169, 0.20)",
      scaleMargins: { top: 0.08, bottom: 0.32 },
    },
    leftPriceScale: {
      visible: true,
      borderColor: "rgba(133, 154, 169, 0.20)",
      scaleMargins: { top: 0.08, bottom: 0.32 },
    },
    timeScale: {
      borderColor: "rgba(133, 154, 169, 0.20)",
      borderVisible: true,
      ticksVisible: true,
      timeVisible: true,
      secondsVisible: false,
      rightOffset: 8,
      barSpacing: 10,
      minBarSpacing: 4,
      tickMarkFormatter: (timeValue) => (shouldRenderShanghaiTick(timeValue) ? formatShanghaiTimeLabel(timeValue, false) : ""),
    },
    localization: {
      locale: "zh-CN",
      timeFormatter: (timeValue) => formatShanghaiTimeLabel(timeValue, true),
    },
    crosshair: {
      mode: window.LightweightCharts.CrosshairMode.Normal,
      vertLine: { color: "rgba(119, 229, 210, 0.32)", width: 1, style: 2 },
      horzLine: { color: "rgba(119, 229, 210, 0.32)", width: 1, style: 2 },
    },
    handleScroll: { mouseWheel: true, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
    handleScale: { axisPressedMouseMove: true, mouseWheel: true, pinch: true },
    width: initialWidth,
    height: initialHeight,
  });
  const series = chart.addCandlestickSeries({
    priceScaleId: "left",
    upColor: "#2ad8a7",
    downColor: "#ff5f78",
    borderVisible: false,
    wickUpColor: "#2ad8a7",
    wickDownColor: "#ff5f78",
    priceLineVisible: true,
    lastValueVisible: true,
  });
  const volumeSeries = chart.addHistogramSeries({
    priceFormat: { type: "volume" },
    priceScaleId: "volume",
    lastValueVisible: false,
    priceLineVisible: false,
    base: 0,
  });
  chart.priceScale("volume").applyOptions({
    visible: false,
    borderVisible: false,
    scaleMargins: { top: 0.76, bottom: 0.02 },
  });
  state.chartDrawerChart = chart;
  state.chartDrawerSeries = series;
  state.chartDrawerVolumeSeries = volumeSeries;
}

function clearChartPriceLines() {
  if (!state.chartDrawerSeries || !Array.isArray(state.chartDrawerPriceLines)) return;
  state.chartDrawerPriceLines.forEach((line) => {
    try {
      state.chartDrawerSeries.removePriceLine(line);
    } catch (_error) {
      // ignore detached lines
    }
  });
  state.chartDrawerPriceLines = [];
}

function addChartPriceLine(label, price, color, style = 2) {
  if (!state.chartDrawerSeries) return;
  if (!Number.isFinite(price) || price <= 0) return;
  const line = state.chartDrawerSeries.createPriceLine({
    price,
    color,
    lineWidth: 1,
    lineStyle: style,
    axisLabelVisible: true,
    title: label,
  });
  state.chartDrawerPriceLines.push(line);
}

function renderChartLevels(symbol) {
  clearChartPriceLines();
  const position = currentPosition(symbol);
  if (!position) return;

  const entry = safeNumber(position?.entry_price, Number.NaN);
  const stop = safeNumber(position?.stop_loss_price, Number.NaN);
  const tp1 = safeNumber(position?.tp1_price, Number.NaN);
  const tp2 = safeNumber(position?.tp2_price, Number.NaN);
  const fallbackTp = safeNumber(position?.take_profit_price, Number.NaN);

  addChartPriceLine("ENTRY", entry, "rgba(122, 199, 255, 0.96)", 0);
  addChartPriceLine("STOP", stop, "rgba(255, 100, 124, 0.96)", 0);
  addChartPriceLine("TP1", tp1, "rgba(255, 198, 88, 0.96)", 2);
  addChartPriceLine("TP2", tp2, "rgba(112, 245, 185, 0.96)", 2);
  if (!Number.isFinite(tp1) && !Number.isFinite(tp2)) {
    addChartPriceLine("TP", fallbackTp, "rgba(112, 245, 185, 0.86)", 2);
  }
}

function renderChartDrawer(items) {
  ensureChartDrawer();
  if (!state.chartDrawerSeries || !state.chartDrawerVolumeSeries) return;
  syncChartDrawerSize(false);
  const priceFormat = detectPriceFormatFromCandles(items);
  state.chartDrawerSeries.applyOptions({ priceFormat });
  const candles = Array.isArray(items)
    ? items.map((item) => ({
      time: safeNumber(item.time, 0),
      open: safeNumber(item.open, 0),
      high: safeNumber(item.high, 0),
      low: safeNumber(item.low, 0),
      close: safeNumber(item.close, 0),
    })).filter((x) => x.time > 0)
    : [];
  const volumes = Array.isArray(items)
    ? items.map((item) => {
      const open = safeNumber(item.open, Number.NaN);
      const close = safeNumber(item.close, Number.NaN);
      return {
        time: safeNumber(item.time, 0),
        value: safeNumber(item.volume, 0),
        color: close >= open ? "rgba(42, 216, 167, 0.82)" : "rgba(255, 95, 120, 0.82)",
      };
    }).filter((x) => x.time > 0)
    : [];
  state.chartDrawerSeries.setData(candles);
  state.chartDrawerVolumeSeries.setData(volumes);
  state.chartDrawerChart.timeScale().fitContent();
}

function detectPriceFormatFromCandles(items) {
  if (!Array.isArray(items) || !items.length) {
    return { type: "price", precision: 4, minMove: 0.0001 };
  }
  const prices = [];
  items.forEach((item) => {
    ["open", "high", "low", "close"].forEach((key) => {
      const raw = item?.[key];
      const parsed = safeNumber(raw, Number.NaN);
      if (!Number.isFinite(parsed) || parsed <= 0) return;
      prices.push({ parsed, raw });
    });
  });

  const lastClose = prices.length ? prices[prices.length - 1].parsed : Number.NaN;
  const precisionFromRaw = prices.reduce((max, entry) => {
    const d = decimalPlacesFromRaw(entry.raw);
    return Number.isFinite(d) ? Math.max(max, d) : max;
  }, 0);

  let precision = Math.max(0, precisionFromRaw);
  if (!precision) {
    if (Number.isFinite(lastClose) && lastClose < 0.1) precision = 6;
    else if (Number.isFinite(lastClose) && lastClose < 1) precision = 5;
    else if (Number.isFinite(lastClose) && lastClose < 100) precision = 4;
    else precision = 2;
  }
  precision = Math.min(8, Math.max(2, precision));
  const minMove = normalizeMinMove(10 ** (-precision));
  return { type: "price", precision, minMove };
}

function normalizeMinMove(value) {
  if (!Number.isFinite(value) || value <= 0) return 0.0001;
  const exponent = Math.floor(Math.log10(value));
  const snappedExponent = Math.max(-8, Math.min(2, exponent));
  return Number((10 ** snappedExponent).toFixed(10));
}

function decimalsForMinMove(minMove) {
  if (!Number.isFinite(minMove) || minMove <= 0) return 4;
  const raw = Math.round(Math.abs(Math.log10(minMove)));
  return Number.isFinite(raw) ? raw : 4;
}

function decimalPlacesFromRaw(value) {
  const text = String(value ?? "").trim();
  if (!text) return 0;
  const normalized = text.includes("e") || text.includes("E")
    ? safeNumber(text, Number.NaN).toString()
    : text;
  const parts = normalized.split(".");
  if (parts.length < 2) return 0;
  const fraction = parts[1].replace(/[^0-9]/g, "");
  return fraction.length;
}

function ensureChartIntervalSwitch() {
  if (Array.isArray(els.chartDrawerIntervals) && els.chartDrawerIntervals.length) return;
  const head = document.querySelector("#chartDrawer .chart-drawer-head");
  if (!head) return;
  const closeButton = els.chartDrawerClose;
  const wrap = document.createElement("div");
  wrap.className = "chart-interval-switch";
  wrap.id = "chartIntervalSwitch";
  wrap.innerHTML = `
    <button type="button" data-chart-interval="15m" class="active">15m</button>
    <button type="button" data-chart-interval="1h">1h</button>
  `;
  if (closeButton?.parentNode === head) head.insertBefore(wrap, closeButton);
  else head.appendChild(wrap);
  els.chartDrawerIntervals = Array.from(document.querySelectorAll("[data-chart-interval]"));
}

function setChartIntervalActive() {
  if (!Array.isArray(els.chartDrawerIntervals)) return;
  els.chartDrawerIntervals.forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.chartInterval === state.chartDrawerInterval);
  });
}

function intervalLatestClose(items) {
  if (!Array.isArray(items) || !items.length) return Number.NaN;
  return safeNumber(items[items.length - 1]?.close, Number.NaN);
}

function intervalPrevClose(items) {
  if (!Array.isArray(items) || items.length < 2) return Number.NaN;
  return safeNumber(items[items.length - 2]?.close, Number.NaN);
}

function updateChartDrawerChangeFromClose(close) {
  if (!Number.isFinite(close)) return;
  const base = safeNumber(state.chartDrawerBaseClose, Number.NaN);
  const priceText = formatPrice(close);
  if (priceText !== state.chartDrawerLastPriceText) {
    els.chartDrawerPrice.textContent = priceText;
    state.chartDrawerLastPriceText = priceText;
  }
  if (!Number.isFinite(base) || base <= 0) return;
  const pct = ((close - base) / base) * 100;
  const pctText = `${signedPct(pct)} (${state.chartDrawerInterval})`;
  if (pctText !== state.chartDrawerLastPctText) {
    els.chartDrawerChange.textContent = pctText;
    state.chartDrawerLastPctText = pctText;
  }
}

async function loadChartDrawerData() {
  const symbol = state.chartDrawerSymbol;
  if (!symbol) return;
  try {
    const response = await fetch(`${apiBase}/api/klines?symbol=${encodeURIComponent(symbol)}&interval=${encodeURIComponent(state.chartDrawerInterval)}&limit=96`, { cache: "no-store" });
    if (!response.ok) throw new Error(await response.text());
    const payload = await response.json();
    const list = Array.isArray(payload.items) ? payload.items : [];
    renderChartDrawer(list);
    state.chartDrawerCurrentClose = intervalLatestClose(list);
    state.chartDrawerBaseClose = intervalPrevClose(list);
    state.chartDrawerLastPriceText = "";
    state.chartDrawerLastPctText = "";
    updateChartDrawerChangeFromClose(intervalLatestClose(list));
    renderChartLevels(symbol);
    els.chartDrawerTitle.textContent = `${String(symbol).replace("USDT", "")} ${state.chartDrawerInterval} K\u7ebf`;
    els.chartDrawerMeta.textContent = `${symbol} / ${state.chartDrawerInterval} / 最近 ${list.length} 根`;
  } catch (error) {
    console.error("Chart drawer failed:", error);
    els.chartDrawerMeta.textContent = "读取失败";
    renderChartDrawer([]);
    state.chartDrawerBaseClose = Number.NaN;
    clearChartPriceLines();
  }
}

async function openChartDrawer(symbol) {
  if (!symbol) return;
  ensureChartIntervalSwitch();
  state.chartDrawerSymbol = symbol;
  const item = findOpportunityBySymbol(symbol);
  document.body.classList.add("chart-drawer-open");
  els.chartDrawerBackdrop.hidden = false;
  els.chartDrawer.classList.add("open");
  els.chartDrawer.setAttribute("aria-hidden", "false");
  els.chartDrawerTitle.textContent = `${String(symbol).replace("USDT", "")} ${state.chartDrawerInterval} K线`;
  els.chartDrawerMeta.textContent = "读取中...";
  els.chartDrawerDecision.textContent = item ? (decisionText[item.decision] || "观察") : "观察";
  els.chartDrawerPrice.textContent = item ? formatPrice(safeNumber(item.price, Number.NaN)) : "--";
  els.chartDrawerChange.textContent = item ? `24h ${signedPct(safeNumber(item.price_change_24h, Number.NaN))}` : "24h --";
  renderChartDrawerDetails(symbol);
  setChartIntervalActive();
  await loadChartDrawerDetail(symbol);
  await loadChartDrawerAnalysis(symbol);
  await loadChartDrawerData();
  renderChartDrawerDetails(symbol);
}

function closeChartDrawer() {
  document.body.classList.remove("chart-drawer-open");
  els.chartDrawer.classList.remove("open");
  els.chartDrawer.setAttribute("aria-hidden", "true");
  els.chartDrawerBackdrop.hidden = true;
  state.chartDrawerSymbol = "";
  clearChartPriceLines();
}

function ensureChartDrawer() {
  if (state.chartDrawerChart) return;
  const chart = window.LightweightCharts.createChart(els.chartDrawerCanvas, {
    layout: { background: { color: "#081018" }, textColor: "#96aab8" },
    grid: {
      vertLines: { color: "rgba(122, 141, 153, 0.10)" },
      horzLines: { color: "rgba(122, 141, 153, 0.10)" },
    },
    rightPriceScale: {
      visible: false,
      borderColor: "rgba(133, 154, 169, 0.20)",
      scaleMargins: { top: 0.08, bottom: 0.40 },
    },
    leftPriceScale: {
      visible: true,
      borderColor: "rgba(133, 154, 169, 0.20)",
      scaleMargins: { top: 0.08, bottom: 0.40 },
      textColor: "#dbe7ef",
    },
    timeScale: {
      borderColor: "rgba(133, 154, 169, 0.20)",
      timeVisible: true,
      secondsVisible: false,
      rightOffset: 4,
      barSpacing: 8,
      minBarSpacing: 4,
      tickMarkFormatter: (timeValue) => (shouldRenderShanghaiTick(timeValue) ? formatShanghaiTimeLabel(timeValue, false) : ""),
    },
    localization: {
      locale: "zh-CN",
      timeFormatter: (timeValue) => formatShanghaiTimeLabel(timeValue, true),
    },
    crosshair: {
      mode: window.LightweightCharts.CrosshairMode.Normal,
      vertLine: { color: "rgba(119, 229, 210, 0.32)", width: 1, style: 2 },
      horzLine: { color: "rgba(119, 229, 210, 0.32)", width: 1, style: 2 },
    },
    handleScroll: { mouseWheel: true, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
    handleScale: { axisPressedMouseMove: true, mouseWheel: true, pinch: true },
    width: els.chartDrawerCanvas.clientWidth || 640,
    height: 320,
  });
  const series = chart.addCandlestickSeries({
    priceScaleId: "left",
    upColor: "#2ad8a7",
    downColor: "#ff5f78",
    borderVisible: false,
    wickUpColor: "#2ad8a7",
    wickDownColor: "#ff5f78",
    priceLineVisible: true,
    lastValueVisible: true,
  });
  const volumeSeries = chart.addHistogramSeries({
    priceFormat: { type: "volume" },
    priceScaleId: "volume",
    lastValueVisible: false,
    priceLineVisible: false,
  });
  chart.priceScale("volume").applyOptions({
    visible: false,
    borderVisible: false,
    scaleMargins: { top: 0.58, bottom: 0.02 },
  });
  chart.subscribeCrosshairMove((param) => {
    const candle = param?.seriesData?.get?.(series);
    const close = safeNumber(candle?.close, Number.NaN);
    if (!Number.isFinite(close)) return;
    state.chartDrawerHoverClose = close;
  });
  state.chartDrawerChart = chart;
  state.chartDrawerSeries = series;
  state.chartDrawerVolumeSeries = volumeSeries;
  if (!state.chartDrawerResizeObserver && typeof ResizeObserver !== "undefined" && els.chartDrawerCanvas) {
    state.chartDrawerResizeObserver = new ResizeObserver(() => {
      syncChartDrawerSize(false);
    });
    state.chartDrawerResizeObserver.observe(els.chartDrawerCanvas);
  }
}

function syncChartDrawerSize(fitContent = false) {
  if (!state.chartDrawerChart || !els.chartDrawerCanvas) return;
  const nextWidth = Math.max(
    640,
    els.chartDrawerCanvas.parentElement?.clientWidth || 0,
    els.chartDrawerCanvas.clientWidth || 0,
  );
  const nextHeight = Math.max(480, els.chartDrawerCanvas.clientHeight || 0);
  state.chartDrawerChart.applyOptions({ width: nextWidth, height: nextHeight });
  if (fitContent) state.chartDrawerChart.timeScale().fitContent();
}

if (els.refreshButton) els.refreshButton.onclick = () => loadScan(true);
if (els.logsDrawerToggle) els.logsDrawerToggle.onclick = () => toggleLogsDrawer();
if (els.chartDrawerClose) els.chartDrawerClose.onclick = () => closeChartDrawer();
if (els.chartDrawerBackdrop) els.chartDrawerBackdrop.onclick = () => closeChartDrawer();
if (els.recentPnlCard) {
  const label = els.recentPnlCard.querySelector("span");
  if (label) label.textContent = "24h PnL";
}
if (els.recentPnlMeta) {
  els.recentPnlMeta.textContent = "0 trades / 0.00%";
}
if (els.symbolPnlCard) {
  const label = els.symbolPnlCard.querySelector("span");
  if (label) label.textContent = "单币对盈亏";
}
if (els.symbolPnlBest) els.symbolPnlBest.textContent = "最佳: --";
if (els.symbolPnlWorst) els.symbolPnlWorst.textContent = "最弱: --";
if (Array.isArray(els.chartDrawerIntervals)) {
  els.chartDrawerIntervals.forEach((btn) => {
    btn.onclick = async () => {
      const interval = btn.dataset.chartInterval;
      if (!interval || interval === state.chartDrawerInterval) return;
      state.chartDrawerInterval = interval;
      setChartIntervalActive();
      els.chartDrawerMeta.textContent = "读取中...";
      await loadChartDrawerData();
      renderChartDrawerDetails(state.chartDrawerSymbol);
      renderChartDrawerDetails(state.chartDrawerSymbol);
    };
  });
}
ensureChartIntervalSwitch();
if (Array.isArray(els.chartDrawerIntervals)) {
  els.chartDrawerIntervals.forEach((btn) => {
    if (btn.dataset.chartBind === "1") return;
    btn.dataset.chartBind = "1";
    btn.onclick = async () => {
      const interval = btn.dataset.chartInterval;
      if (!interval || interval === state.chartDrawerInterval) return;
      state.chartDrawerInterval = interval;
      setChartIntervalActive();
      els.chartDrawerMeta.textContent = "读取中...";
      await loadChartDrawerData();
    };
  });
}

if (els.holdingTabs) {
  els.holdingTabs.querySelectorAll("[data-holding-view]").forEach((button) => {
    button.onclick = () => setHoldingView(button.dataset.holdingView || "open");
  });
}

if (els.closedPrevPage) {
  els.closedPrevPage.onclick = async () => {
    if (state.executionLoading || state.closedPage <= 1) return;
    state.closedPage -= 1;
    await loadExecutionSummary();
  };
}

if (els.closedNextPage) {
  els.closedNextPage.onclick = async () => {
    if (state.executionLoading || state.closedPage >= state.closedTotalPages) return;
    state.closedPage += 1;
    await loadExecutionSummary();
  };
}

if (els.closedSearchInput) {
  els.closedSearchInput.oninput = async () => {
    state.closedSearchQuery = String(els.closedSearchInput.value || "").trim();
    state.closedPage = 1;
    await loadExecutionSummary();
  };
}

window.addEventListener("keydown", (event) => {
  if (event.key === "Escape") closeChartDrawer();
});

window.addEventListener("resize", () => {
  applyViewportMode();
  syncChartDrawerSize(true);
});

document.addEventListener("visibilitychange", () => {
  if (!document.hidden) loadExecutionSummary();
});

window.addEventListener("focus", () => loadExecutionSummary());
window.addEventListener("hashchange", syncRoute);

fetchMajorsOnce();
syncRoute();
toggleLogsDrawer(true);
setHoldingView("open");
applyViewportMode();
loadExecutionSummary();
window.setTimeout(() => loadScan(false), 800);
window.setInterval(() => fetchMajorsOnce(), 2000);
window.setInterval(() => {
  if (state.positionPriceSymbols.length) fetchPositionPricesOnce(state.positionPriceSymbols);
}, 3000);
window.setInterval(async () => {
  if (!state.chartDrawerSymbol) return;
  await loadChartDrawerDetail(state.chartDrawerSymbol);
  renderChartDrawerDetails(state.chartDrawerSymbol);
}, 5000);
window.setInterval(() => loadExecutionSummary(), 10000);
window.setInterval(() => loadScan(false), 60000);
