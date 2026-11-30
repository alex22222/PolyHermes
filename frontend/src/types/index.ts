/**
 * API 统一响应格式
 */
export interface ApiResponse<T> {
  code: number
  data: T | null
  msg: string
}

/**
 * Leader 扫描状态
 */
export interface LeaderScanStatus {
  isRunning: boolean
  lastScanAt?: number
  lastScanDurationMs?: number
  lastScanResult?: string
  nextScheduledScan?: string
}

/**
 * Leader 扫描结果项
 */
export interface LeaderScanResultItem {
  leaderAddress: string
  leaderName?: string
  category?: string
  totalTrades?: number
  winRate?: number
  totalPnl?: string
  totalVolume?: string
  activityScore?: number
  smartMoneyRank?: number
  source: string
}

/**
 * Leader 扫描预览响应
 */
export interface LeaderScanPreviewResponse {
  category: string
  candidates: LeaderScanResultItem[]
  marketCount: number
  analyzedWalletCount: number
}

/**
 * Leader 批量扫描响应
 */
export interface LeaderScanBatchResponse {
  success: boolean
  message?: string
  createdCount: number
  updatedCount: number
  categories: string[]
  previews?: LeaderScanPreviewResponse[]
  totalCandidateCount?: number
  totalAnalyzedWalletCount?: number
  durationMs?: number
}

/**
 * 账户信息
 */
export interface Account {
  id: number
  walletAddress: string
  proxyAddress: string  // Polymarket 代理钱包地址
  accountName?: string
  isEnabled?: boolean  // 是否启用
  readOnly?: boolean  // 是否只读（Bridge 关联账户）
  walletType?: string  // 钱包类型：magic（邮箱/OAuth登录）或 safe（MetaMask浏览器钱包）
  apiKeyConfigured: boolean
  apiSecretConfigured: boolean
  apiPassphraseConfigured: boolean
  lastBridgeSyncAt?: number
  balance?: string
  totalOrders?: number
  totalPnl?: string
  activeOrders?: number
  completedOrders?: number
  positionCount?: number
}

/**
 * 账户列表响应
 */
export interface AccountListResponse {
  list: Account[]
  total: number
}

/**
 * 账户导入请求
 */
export interface AccountImportRequest {
  privateKey: string
  walletAddress: string
  accountName?: string
  walletType?: string  // 钱包类型：magic（邮箱/OAuth登录）或 safe（MetaMask浏览器钱包）
}

/**
 * 检查代理地址选项请求
 */
export interface CheckProxyOptionsRequest {
  walletAddress: string  // EOA 地址
  privateKey?: string  // 私钥（加密，私钥导入时提供）
  mnemonic?: string  // 助记词（加密，助记词导入时提供）
}

/**
 * 代理地址选项信息
 */
export interface ProxyOption {
  walletType: string  // "magic" 或 "safe"
  proxyAddress: string  // 代理地址
  descriptionKey: string  // 说明文案的多语言 key
  availableBalance: string  // 可用余额
  positionBalance: string  // 仓位余额
  totalBalance: string  // 总余额
  positionCount: number  // 持仓数量
  hasAssets: boolean  // 是否有资产
  error?: string  // 获取失败时的错误信息
}

/**
 * 检查代理地址选项响应
 */
export interface CheckProxyOptionsResponse {
  options: ProxyOption[]  // 代理地址选项列表
}

/**
 * 账户更新请求
 */
export interface AccountUpdateRequest {
  accountId: number
  accountName?: string
}

/**
 * Leader 信息
 */
export interface Leader {
  id: number
  leaderAddress: string
  leaderName?: string
  category?: string
  remark?: string  // Leader 备注（可选）
  website?: string  // Leader 网站（可选）
  copyTradingCount: number
  backtestCount: number  // 回测数量
  totalOrders?: number
  totalPnl?: string
  totalTrades?: number  // 总交易数（扫描统计）
  winRate?: number  // 胜率（百分比 0-100）
  totalVolume?: string  // 总交易量（USDC）
  avgTradeSize?: string  // 平均交易规模（USDC）
  lastTradeAt?: number  // 最后交易时间（毫秒时间戳）
  activityScore?: number  // 活跃度评分（0-100）
  smartMoneyRank?: number  // 聪明钱排名（按类别）
  scanSource?: string  // 扫描来源：auto_scan, manual
  scannedAt?: number  // 最后扫描时间（毫秒时间戳）
  researchScore?: number  // 研究模块 copyability 评分 (0-100)
  researchTag?: string  // 研究标签: ELITE/TRADEABLE/CANDIDATE/WATCH/RISKY
  researchRiskFlags?: string  // 风险标记,逗号分隔
  convictionScore?: number  // 信念评分 (0-100)
  zombieRiskScore?: number  // 僵尸单风险评分 (0-100，越高越危险)
  categoryScore?: number  // 分领域评分 (0-100)
  executionScore?: number  // 执行链路评分 (0-100)
  researchScoredAt?: number  // 研究评分时间(毫秒时间戳)
  createdAt: number
  updatedAt: number
}

/**
 * Leader 列表响应
 */
export interface LeaderListResponse {
  list: Leader[]
  total: number
}

/**
 * 持仓信息
 */
export interface PositionDto {
  marketId: string
  title: string  // 市场名称
  side: string  // YES 或 NO
  quantity: string
  avgPrice: string
  currentValue: string
  pnl?: string
}

/**
 * 钱包余额响应（通用类，用于 Account 和 Leader）
 */
export interface WalletBalanceResponse {
  availableBalance: string  // 可用余额（RPC 查询的 USDC 余额）
  positionBalance: string  // 仓位余额（持仓总价值）
  totalBalance: string  // 总余额 = 可用余额 + 仓位余额
  positions?: PositionDto[]
}

/**
 * 账户余额响应
 */
export interface AccountBalanceResponse {
  availableBalance: string  // 可用余额（RPC 查询的 USDC 余额）
  positionBalance: string  // 仓位余额（持仓总价值）
  totalBalance: string  // 总余额 = 可用余额 + 仓位余额
  positions?: PositionDto[]
}

/**
 * Leader 余额响应
 */
export interface LeaderBalanceResponse {
  leaderId: number
  leaderAddress: string
  leaderName?: string
  availableBalance: string  // 可用余额（RPC 查询的 USDC 余额）
  positionBalance: string  // 仓位余额（持仓总价值）
  totalBalance: string  // 总余额 = 可用余额 + 仓位余额
  positions?: PositionDto[]
}


/**
 * Leader 添加请求
 */
export interface LeaderAddRequest {
  leaderAddress: string
  leaderName?: string
  category?: string
}

/**
 * Leader 更新请求
 */
export interface LeaderUpdateRequest {
  leaderId: number
  leaderName?: string
  category?: string
}

/**
 * 跟单模板
 */
export type CopyMode = 'RATIO' | 'FIXED' | 'PROPORTIONAL_RISK'

export interface CopyTradingTemplate {
  id: number
  templateName: string
  copyMode: CopyMode
  copyRatio: string
  fixedAmount?: string
  maxOrderSize?: string
  minOrderSize?: string
  maxDailyOrders: number
  priceTolerance: string
  supportSell: boolean
  // 过滤条件
  minOrderDepth?: string
  maxSpread?: string
  minPrice?: string  // 最低价格（可选），NULL表示不限制最低价
  maxPrice?: string  // 最高价格（可选），NULL表示不限制最高价
  pushFilteredOrders?: boolean  // 推送已过滤订单（默认关闭）
  createdAt: number
  updatedAt: number
}

/**
 * 模板列表响应
 */
export interface TemplateListResponse {
  list: CopyTradingTemplate[]
  total: number
}

/**
 * 模板创建请求
 */
export interface TemplateCreateRequest {
  templateName: string
  copyMode?: CopyMode
  copyRatio?: string
  fixedAmount?: string
  maxOrderSize?: string
  minOrderSize?: string
  maxDailyOrders?: number
  priceTolerance?: string
  supportSell?: boolean
}

/**
 * 模板更新请求
 */
export interface TemplateUpdateRequest {
  templateId: number
  templateName?: string
  copyMode?: CopyMode
  copyRatio?: string
  fixedAmount?: string
  maxOrderSize?: string
  minOrderSize?: string
  maxDailyOrders?: number
  priceTolerance?: string
  supportSell?: boolean
}

/**
 * 模板复制请求
 */
export interface TemplateCopyRequest {
  templateId: number
  templateName: string
  copyMode?: CopyMode
  copyRatio?: string
  fixedAmount?: string
  maxOrderSize?: string
  minOrderSize?: string
  maxDailyOrders?: number
  priceTolerance?: string
  supportSell?: boolean
}

/**
 * 跟单配置（独立配置，不再绑定模板）
 */
export interface CopyTrading {
  id: number
  accountId: number
  accountName?: string
  walletAddress: string
  leaderId: number
  leaderName?: string
  leaderAddress: string
  enabled: boolean
  // 跟单配置参数
  copyMode: CopyMode
  copyRatio: string
  fixedAmount?: string
  maxOrderSize: string
  minOrderSize: string
  maxDailyLoss: string
  maxDailyOrders: number
  priceTolerance: string
  delaySeconds: number
  pollIntervalSeconds: number
  useWebSocket: boolean
  websocketReconnectInterval: number
  websocketMaxRetries: number
  supportSell: boolean
  reverseCopy: boolean
  // 过滤条件
  minOrderDepth?: string
  maxSpread?: string
  minPrice?: string  // 最低价格（可选），NULL表示不限制最低价
  maxPrice?: string  // 最高价格（可选），NULL表示不限制最高价
  // 最大仓位配置
  maxPositionValue?: string  // 最大仓位金额（USDC），NULL表示不启用
  // 关键字过滤配置
  keywordFilterMode?: 'DISABLED' | 'WHITELIST' | 'BLACKLIST'  // 关键字过滤模式
  keywords?: string[]  // 关键字列表，当keywordFilterMode为DISABLED时为null
  // 新增配置字段
  configName?: string  // 配置名（可选，但提供时必须非空）
  pushFailedOrders: boolean  // 推送失败订单（默认关闭）
  maxMarketEndDate?: number  // 市场截止时间限制（毫秒时间戳），仅跟单截止时间小于此时间的订单，NULL表示不启用
  createdAt: number
  updatedAt: number
}

/**
 * 跟单列表响应
 */
export interface CopyTradingListResponse {
  list: CopyTrading[]
  total: number
}

export type LeaderPoolStatus = 'CANDIDATE' | 'WATCH' | 'PAPER' | 'TRIAL' | 'ACTIVE' | 'COOLDOWN' | 'RETIRED'

export interface LeaderPoolSummary {
  totalCount: number
  trialReadyCount: number
  trialCount: number
  estimatedWorstExposure: string
  pendingRiskCount: number
  defaultExperimentBudget: string
}

export interface LeaderPoolItem {
  id: number
  leaderId: number
  leaderName?: string
  leaderAddress: string
  category?: string
  profileUrl: string
  status: LeaderPoolStatus
  source: string
  sourceRank?: number
  score?: string
  reason?: string
  notes?: string
  suggestedFixedAmount: string
  suggestedMaxDailyOrders: number
  suggestedMaxDailyLoss: string
  suggestedMinPrice?: string
  suggestedMaxPrice?: string
  suggestedMaxPositionValue?: string
  copyTradingCount: number
  hasEnabledCopyTrading: boolean
  estimatedWorstExposure: string
  lastReviewedAt?: number
  lastPromotedAt?: number
  cooldownUntil?: number
  locked: boolean
  researchCandidateId?: number
  researchState?: LeaderResearchState
  researchBadge?: string
  researchSummary?: string
  researchScore?: string
  researchUpdatedAt?: number
  createdAt: number
  updatedAt: number
}

export interface LeaderPoolListResponse {
  summary: LeaderPoolSummary
  list: LeaderPoolItem[]
  total: number
}

export interface LeaderPoolListRequest {
  status?: LeaderPoolStatus
}

export interface LeaderPoolAddRequest {
  leaderId: number
  source?: string
  reason?: string
  notes?: string
}

export interface LeaderPoolUpdateStatusRequest {
  poolId: number
  status: LeaderPoolStatus
  cooldownUntil?: number
  locked?: boolean
}

export interface LeaderPoolUpdatePlanRequest {
  poolId: number
  suggestedFixedAmount?: string
  suggestedMaxDailyOrders?: number
  suggestedMaxDailyLoss?: string
  suggestedMinPrice?: string
  suggestedMaxPrice?: string
  suggestedMaxPositionValue?: string
  reason?: string
  notes?: string
}

export interface LeaderPoolCreateTrialConfigRequest {
  poolId: number
  accountId: number
  enableImmediately?: boolean
  confirm?: boolean
}

export type LeaderResearchState = 'DISCOVERED' | 'CANDIDATE' | 'PAPER' | 'TRIAL_READY' | 'COOLDOWN' | 'RETIRED'

export interface LeaderResearchRunRequest {
  dryRun?: boolean
  triggerType?: 'MANUAL' | 'SCHEDULED' | 'PREVIEW'
}

export interface LeaderResearchRun {
  id: number
  status: string
  triggerType: string
  dryRun: boolean
  startedAt: number
  finishedAt?: number
  durationMs?: number
  sourceCountsJson?: string
  candidateCountsJson?: string
  partialFailure: boolean
  skippedReason?: string
  errorClass?: string
  errorMessage?: string
}

export type LoopGoalStatus = 'ACTIVE' | 'PAUSED' | 'COMPLETED_PENDING_RESTART'
export type LoopGoalAction = 'START' | 'PAUSE' | 'COMPLETE_PENDING'

export interface LoopGoal {
  goalKey: string
  title: string
  status: LoopGoalStatus
  priority: number
  summary: string
  canStart: boolean
  canPause: boolean
  retained: boolean
  updatedAt?: number
}

export interface LoopGoalControlStatus {
  activeGoalKey?: string
  goals: LoopGoal[]
  updatedAt: number
}

export interface LeaderResearchSummary {
  discoveredCount: number
  candidateCount: number
  paperCount: number
  trialReadyCount: number
  strictReadyCount: number
  cooldownCount: number
  retiredCount: number
  activePaperSessions: number
  pendingRiskCount: number
  strategyTypeCounts: LeaderResearchCount[]
  nonCopyableStrategyBlockers: LeaderResearchCount[]
  lastRun?: LeaderResearchRun
  sourceLimitations: string[]
}

export interface LeaderResearchCount {
  key: string
  count: number
}

export interface LeaderResearchFunnelCategory {
  category: string
  totalCandidates: number
  paperCandidates: number
  cleanHighScoreCandidates: number
  topScore?: string
  topCandidateId?: number
}

export interface LeaderResearchFunnelCandidate {
  candidateId: number
  wallet: string
  category: string
  strategyType?: string
  score: string
  tradeCount: number
  filteredRatio: string
  copyablePnl: string
  maxDrawdown: string
  researchState: string
  trialReadiness: LeaderResearchTrialReadiness
}

export interface LeaderResearchTrialReadiness {
  eligible: boolean
  level: 'TRIAL_READY' | 'FAST_WATCH' | 'OBSERVE' | string
  label: string
  blockers: string[]
  fastWatchBlockers: string[]
  ageHours: number
  stableHighScoreCount: number
  requiredStableHighScoreCount: number
  requiredAgeHours?: number
  hoursUntilTrialReady?: number
  trialReadyAt?: number
}

export interface LeaderResearchAllocationHealth {
  primaryCategories: string[]
  secondaryCategories: string[]
  primaryTargetPercent: string
  secondaryTargetPercent: string
  primaryActualPercent: string
  secondaryActualPercent: string
  primaryCleanHighCount: number
  secondaryCleanHighCount: number
  primaryDeficitCount: number
  status: 'EMPTY' | 'HEALTHY' | 'WATCH' | 'DEFICIT' | string
  message: string
}

export interface LeaderResearchFunnel {
  targetTotal: number
  totalCandidates: number
  managedLeaderTotal: number
  leaderPoolTotal: number
  progressPercent: string
  cleanHighScoreTotal: number
  criteria: string
  categories: LeaderResearchFunnelCategory[]
  allocationHealth: LeaderResearchAllocationHealth
  priorityCandidates: LeaderResearchFunnelCandidate[]
  generatedAt: number
}

export interface LeaderResearchFastWatchRequest {
  categories?: string[]
  limit?: number
  includeTrialReady?: boolean
}

export interface LeaderResearchFastWatchResponse {
  total: number
  fastWatchCount: number
  trialReadyCount: number
  categories: string[]
  criteria: string
  items: LeaderResearchFunnelCandidate[]
  generatedAt: number
}

export interface LeaderResearchPaperProcessRequest {
  batchSize?: number
  candidateIds?: number[]
}

export interface LeaderResearchPaperProcessResponse {
  processed: number
  filtered: number
  failed: number
  requestedBatchSize: number
  effectiveBatchSize: number
  maxBatchSize: number
  truncated: boolean
  candidateSummaries: LeaderResearchPaperProcessCandidate[]
}

export interface LeaderResearchPaperProcessCandidate {
  candidateId: number
  wallet: string
  processed: number
  filtered: number
  failed: number
  beforeTradeCount: number
  afterTradeCount: number
  tradeCountDelta: number
  beforeFilteredCount: number
  afterFilteredCount: number
  filteredCountDelta: number
  beforeCopyablePnl: string
  afterCopyablePnl: string
  copyablePnlDelta: string
}

export interface LeaderResearchPaperScoreRequest {
  candidateIds?: number[]
  maxCandidates?: number
}

export interface LeaderResearchPaperScoreResponse {
  scoredCount: number
  states: string[]
  scoreVersion: string
  targeted: boolean
  requestedCandidateIds: number[]
  missingCandidateIds: number[]
  effectiveCandidateCount: number
  maxCandidates?: number
  truncated: boolean
}

export interface LeaderResearchTrialReadyRecheckRequest {
  dryRun?: boolean
  candidateIds?: number[]
  maxCandidates?: number
}

export interface LeaderResearchTrialReadyRecheckItem {
  candidateId: number
  wallet: string
  beforeState: string
  afterState: string
  score: string
  tradeCount: number
  filteredCount: number
  copyablePnl: string
  filteredRatio: string
  ageHours: number
  hoursUntilTrialReady: number
  eligible: boolean
  action: string
  reason: string
}

export interface LeaderResearchTrialReadyRecheckResponse {
  dryRun: boolean
  scannedCount: number
  selectedCount: number
  scoredCount: number
  advancedCount: number
  trialReadyCandidateIds: number[]
  items: LeaderResearchTrialReadyRecheckItem[]
  generatedAt: number
}

export interface LeaderResearchPoliticsSourceDiagnoseRequest {
  category?: 'politics' | 'finance' | string
  lookbackDays?: number
  minEvents?: number
  minDistinctMarkets?: number
  minBuyEvents?: number
  minSellEvents?: number
  minSafePriceRatio?: string
  maxTailPriceRatio?: string
  limit?: number
}

export interface LeaderResearchPoliticsSourceBucket {
  bucket: string
  count: number
  description: string
}

export interface LeaderResearchPoliticsSourceSample {
  wallet: string
  candidateId?: number
  action: string
  totalEvents: number
  distinctMarkets: number
  buyEvents: number
  sellEvents: number
  safePriceRatio: string
  tailPriceRatio: string
  avgAmount: string
  totalAmount: string
  currentState?: string
  currentScore?: string
  paperTradeCount?: number
  copyablePnl?: string
  riskFlags: string[]
  blockers: string[]
}

export interface LeaderResearchPoliticsSourceRecommendation {
  wallet: string
  candidateId?: number
  recommendation: string
  priority: number
  reason: string
  action: string
  currentState?: string
  currentScore?: string
  totalEvents: number
  distinctMarkets: number
  buyEvents: number
  sellEvents: number
  safePriceRatio: string
  tailPriceRatio: string
  paperTradeCount?: number
  copyablePnl?: string
  blockers: string[]
}

export interface LeaderResearchPoliticsSourceDiagnose {
  category: string
  lookbackDays: number
  scannedWallets: number
  passImportCriteria: number
  unknownWallets: number
  existingWallets: number
  paperWallets: number
  cleanHighWallets: number
  eligibleForPaperNow: number
  buckets: LeaderResearchPoliticsSourceBucket[]
  samples: LeaderResearchPoliticsSourceSample[]
  recommendations: LeaderResearchPoliticsSourceRecommendation[]
  generatedAt: number
}

export interface LeaderResearchPoliticsRecommendationExecuteRequest {
  dryRun?: boolean
  actions?: string[]
  diagnose?: LeaderResearchPoliticsSourceDiagnoseRequest
  maxImport?: number
  maxScoreRefresh?: number
  maxPaperProcess?: number
  paperProcessBatchSize?: number
  promotionMinScore?: string
}

export interface LeaderResearchPoliticsRecommendationActionPlan {
  action: string
  selectedCount: number
  candidateIds: number[]
  wallets: string[]
  executed: boolean
  skippedReason?: string
}

export interface LeaderResearchPoliticsRecommendationExecuteResponse {
  dryRun: boolean
  generatedAt: number
  recommendationCounts: Record<string, number>
  plannedActions: LeaderResearchPoliticsRecommendationActionPlan[]
  recommendations: LeaderResearchPoliticsSourceRecommendation[]
  importResult?: LeaderResearchActivitySourceImportResponse
  activityScoreResult?: LeaderResearchActivityScoreResponse
  promotionResult?: LeaderResearchPaperPromotionResponse
  paperProcessResult?: LeaderResearchPaperProcessResponse
  paperScoreResult?: LeaderResearchPaperScoreResponse
  fastWatchReviewCandidateIds: number[]
  trialReadyCandidateIds: number[]
}

export interface LeaderResearchPoliticsRecommendationExecutionSnapshot {
  id: number
  category: string
  status: string
  dryRun: boolean
  actions: string[]
  recommendationCounts: Record<string, number>
  plannedActions: LeaderResearchPoliticsRecommendationActionPlan[]
  reviewCandidates: LeaderResearchFunnelCandidate[]
  resultSummary: Record<string, any>
  errorMessage?: string
  startedAt: number
  finishedAt?: number
  durationMs?: number
}

export interface LeaderResearchActivitySourceImportRequest {
  dryRun?: boolean
  categories?: string[]
  wallets?: string[]
  limitPerCategory?: number
  lookbackDays?: number
  minEvents?: number
  minDistinctMarkets?: number
  minBuyEvents?: number
  minSellEvents?: number
  minSafePriceRatio?: string
  maxTailPriceRatio?: string
}

export interface LeaderResearchActivitySourceCategory {
  category: string
  selectedCount: number
  createdCount: number
  updatedCount: number
  skippedExistingCount: number
  skippedLockedCount: number
}

export interface LeaderResearchActivitySourcePreviewItem {
  category: string
  wallet: string
  action: string
  totalEvents: number
  distinctMarkets: number
  buyEvents: number
  sellEvents: number
  safePriceEvents: number
  tailPriceEvents: number
  avgAmount: string
  totalAmount: string
  lastEventTime?: number
  sourceEvidence: string
}

export interface LeaderResearchActivitySourceImportResponse {
  dryRun: boolean
  requestedCategories: string[]
  selectedTotal: number
  createdTotal: number
  updatedTotal: number
  skippedExistingTotal: number
  skippedLockedTotal: number
  categories: LeaderResearchActivitySourceCategory[]
  previewItems: LeaderResearchActivitySourcePreviewItem[]
}

export interface LeaderResearchActivityScoreRequest {
  states?: string[]
  force?: boolean
  candidateIds?: number[]
}

export interface LeaderResearchStrategyBackfillRequest {
  states?: string[]
  limit?: number
  force?: boolean
}

export interface LeaderResearchStrategyBackfillResponse {
  selectedCount: number
  selectedCandidateIds: number[]
  scoreResult: LeaderResearchActivityScoreResponse
}

export interface LeaderResearchUnknownStrategySampleEnrichRequest {
  categories?: string[]
  limit?: number
  batchSize?: number
  dryRun?: boolean
}

export interface LeaderResearchUnknownStrategySampleEnrichResponse {
  dryRun: boolean
  selectedCount: number
  selectedCandidateIds: number[]
  categoryCounts: Record<string, number>
  unknownStrategyReasonCounts: Record<string, number>
  activityScoreResult?: LeaderResearchActivityScoreResponse
  paperProcessResult?: LeaderResearchPaperProcessResponse
  paperScoreResult?: LeaderResearchPaperScoreResponse
}

export interface LeaderResearchActivityScoreResponse {
  scoreVersion: string
  scannedCount: number
  scoredCount: number
  skippedCount: number
  riskFlagCounts: Record<string, number>
  categoryCounts: Record<string, number>
  unknownStrategyReasonCounts: Record<string, number>
}

export interface LeaderResearchPaperPromotionRequest {
  minScore?: string
  politicsLimit?: number
  financeLimit?: number
  sportsLimit?: number
  cryptoLimit?: number
  dryRun?: boolean
  candidateIds?: number[]
}

export interface LeaderResearchPaperPromotionCategory {
  category: string
  requestedLimit: number
  selectedCount: number
  promotedCount: number
  skippedRiskCount: number
}

export interface LeaderResearchPaperPromotionItem {
  candidateId: number
  wallet: string
  category: string
  score: string
  previousState: string
  nextState: string
  riskFlags: string[]
}

export interface LeaderResearchPaperPromotionResponse {
  dryRun: boolean
  minScore: string
  selectedTotal: number
  promotedTotal: number
  skippedRiskTotal: number
  categories: LeaderResearchPaperPromotionCategory[]
  items: LeaderResearchPaperPromotionItem[]
  requestedSelectedTotal: number
  effectiveSelectedLimit: number
  truncated: boolean
}

export interface LeaderResearchMarketPeerSourceImportRequest {
  dryRun?: boolean
  categories?: string[]
  limitPerCategory?: number
  lookbackDays?: number
  hotMarketLimit?: number
  minMarketEvents?: number
  minMarketWallets?: number
  minEvents?: number
  minDistinctMarkets?: number
  minBuyEvents?: number
  minSellEvents?: number
  minSafePriceRatio?: string
  maxTailPriceRatio?: string
}

export interface LeaderResearchMarketPeerSourceCategory {
  category: string
  selectedCount: number
  createdCount: number
  updatedCount: number
  skippedExistingCount: number
  skippedLockedCount: number
}

export interface LeaderResearchMarketPeerSourcePreviewItem {
  category: string
  wallet: string
  action: string
  totalEvents: number
  distinctMarkets: number
  buyEvents: number
  sellEvents: number
  safePriceEvents: number
  tailPriceEvents: number
  avgAmount: string
  totalAmount: string
  lastEventTime?: number
  topMarkets: string[]
  sourceEvidence: string
}

export interface LeaderResearchMarketPeerSourceImportResponse {
  dryRun: boolean
  requestedCategories: string[]
  selectedTotal: number
  createdTotal: number
  updatedTotal: number
  skippedExistingTotal: number
  skippedLockedTotal: number
  categories: LeaderResearchMarketPeerSourceCategory[]
  previewItems: LeaderResearchMarketPeerSourcePreviewItem[]
}

export interface LeaderResearchExternalAnalyticsImportItem {
  wallet: string
  category: string
  sourceName?: string
  externalRank?: number
  externalScore?: string
  note?: string
}

export interface LeaderResearchExternalAnalyticsImportRequest {
  dryRun?: boolean
  items?: LeaderResearchExternalAnalyticsImportItem[]
  defaultCategory?: string
  defaultSourceName?: string
  maxItems?: number
}

export interface LeaderResearchExternalAnalyticsImportPreviewItem {
  wallet: string
  category: string
  sourceName: string
  action: string
  externalRank?: number
  externalScore?: string
  sourceEvidence: string
}

export interface LeaderResearchExternalAnalyticsImportResponse {
  dryRun: boolean
  requestedTotal: number
  selectedTotal: number
  createdTotal: number
  updatedTotal: number
  skippedInvalidTotal: number
  skippedExistingTotal: number
  skippedLockedTotal: number
  previewItems: LeaderResearchExternalAnalyticsImportPreviewItem[]
}

export interface LeaderResearchOfficialLeaderboardImportRequest {
  dryRun?: boolean
  categories?: string[]
  timePeriods?: string[]
  orderBys?: string[]
  limitPerPage?: number
  maxPagesPerQuery?: number
  maxItems?: number
}

export interface LeaderResearchOfficialLeaderboardFetch {
  category: string
  timePeriod: string
  orderBy: string
  requestedPages: number
  fetchedItems: number
  error?: string
}

export interface LeaderResearchOfficialLeaderboardImportResponse {
  dryRun: boolean
  sourceName: string
  fetchedTotal: number
  dedupedTotal: number
  fetches: LeaderResearchOfficialLeaderboardFetch[]
  importResult: LeaderResearchExternalAnalyticsImportResponse
}

export interface LeaderResearchOfficialLeaderboardRefreshRequest {
  dryRun?: boolean
  candidateIds?: number[]
  wallets?: string[]
  categories?: string[]
  timePeriods?: string[]
  orderBys?: string[]
  limitPerPage?: number
  maxPagesPerQuery?: number
  maxItems?: number
}

export interface LeaderResearchOfficialLeaderboardRefreshResponse {
  dryRun: boolean
  sourceName: string
  requestedWallets: string[]
  matchedTotal: number
  fetchedTotal: number
  fetches: LeaderResearchOfficialLeaderboardFetch[]
  importResult: LeaderResearchExternalAnalyticsImportResponse
}

export interface LeaderResearchFalconLeaderboardImportRequest {
  dryRun?: boolean
  sortBys?: string[]
  minWinRate15d?: string
  maxWinRate15d?: string
  minRoi15d?: string
  minTotalTrades15d?: string
  maxTotalTrades15d?: string
  minPnl15d?: string
  limitPerPage?: number
  maxPagesPerSort?: number
  maxItems?: number
  defaultCategory?: string
}

export interface LeaderResearchFalconLeaderboardFetch {
  sortBy: string
  requestedPages: number
  fetchedItems: number
  error?: string
}

export interface LeaderResearchFalconLeaderboardImportResponse {
  dryRun: boolean
  sourceName: string
  fetchedTotal: number
  dedupedTotal: number
  fetches: LeaderResearchFalconLeaderboardFetch[]
  importResult: LeaderResearchExternalAnalyticsImportResponse
}

export interface LeaderResearchPolyburgTelegramImportRequest {
  dryRun?: boolean
  rawText?: string
  defaultCategory?: string
  sourceUrl?: string
  maxItems?: number
}

export interface LeaderResearchPolyburgTelegramImportResponse {
  dryRun: boolean
  sourceName: string
  parsedTotal: number
  dedupedTotal: number
  importResult: LeaderResearchExternalAnalyticsImportResponse
}

export interface LeaderResearchPolymarketAnalyticsCopyTradeImportRequest {
  dryRun?: boolean
  rawText?: string
  defaultCategory?: string
  sourceUrl?: string
  maxItems?: number
}

export interface LeaderResearchPolymarketAnalyticsCopyTradeImportResponse {
  dryRun: boolean
  sourceName: string
  parsedTotal: number
  dedupedTotal: number
  importResult: LeaderResearchExternalAnalyticsImportResponse
}

export interface LeaderResearchOfficialLeaderboardDiagnoseRequest {
  sampleLimit?: number
  staleHours?: number
}

export interface LeaderResearchOfficialLeaderboardBucket {
  bucket: string
  count: number
  description: string
}

export interface LeaderResearchOfficialLeaderboardCategory {
  category: string
  total: number
  paper: number
  cleanHigh: number
  fastWatch: number
  readyForPaper: number
  noActivitySample: number
  staleActivity: number
}

export interface LeaderResearchOfficialLeaderboardSample {
  candidateId: number
  wallet: string
  category: string
  bucket: string
  researchState: string
  strategyType?: string
  score?: string
  riskFlags: string[]
  lastSourceAgeHours?: number
  paperTrades?: number
  filteredRatio?: string
  copyablePnl?: string
  sourceEvidence?: string
}

export interface LeaderResearchOfficialLeaderboardDiagnoseResponse {
  total: number
  paperTotal: number
  cleanHighTotal: number
  fastWatchTotal: number
  readyForPaperTotal: number
  disabledTrialCandidateTotal: number
  buckets: LeaderResearchOfficialLeaderboardBucket[]
  categories: LeaderResearchOfficialLeaderboardCategory[]
  riskFlagCounts: Record<string, number>
  samples: LeaderResearchOfficialLeaderboardSample[]
  generatedAt: number
}

export interface LeaderResearchCandidateListRequest {
  page?: number
  size?: number
  state?: LeaderResearchState
  query?: string
}

export interface LeaderResearchCandidateListResponse {
  list: LeaderResearchCandidate[]
  total: number
  summary: LeaderResearchSummary
}

export interface LeaderResearchCandidate {
  id: number
  normalizedWallet: string
  leaderId?: number
  leaderName?: string
  poolId?: number
  poolStatus?: string
  suggestedFixedAmount?: string
  suggestedMaxDailyLoss?: string
  suggestedMaxDailyOrders?: number
  suggestedMinPrice?: string
  suggestedMaxPrice?: string
  suggestedMaxPositionValue?: string
  researchState: LeaderResearchState
  source: string
  sourceRank?: number
  score?: string
  scoreVersion?: string
  reason?: string
  riskFlags: string[]
  strategyType?: string
  locked: boolean
  agentOwned: boolean
  provenance: string
  sourceEvidence?: string
  firstSeenAt: number
  lastSourceSeenAt?: number
  lastScoredAt?: number
  cooldownUntil?: number
  cooldownCount: number
  trialReadyAt?: number
  retiredAt?: number
  lastPaperSessionId?: number
  latestPaperSession?: LeaderPaperSession
}

export interface LeaderResearchCandidateDetail {
  candidate: LeaderResearchCandidate
  latestScore?: LeaderResearchScore
  paperSessions: LeaderPaperSession[]
  paperTrades: LeaderPaperTrade[]
  paperPositions: LeaderPaperPosition[]
  events: LeaderResearchEvent[]
}

export interface LeaderResearchScore {
  id: number
  candidateId: number
  runId?: number
  scoreVersion: string
  totalScore: string
  profitSignal: string
  repeatability: string
  liquidityFit: string
  entryPriceFit: string
  slippageRisk: string
  holdingPeriodFit: string
  marketTypeRisk: string
  drawdownRisk: string
  exitLiquidityRisk: string
  dataFreshness: string
  filterPassRate: string
  sampleTradeCount: number
  reason?: string
  createdAt: number
}

export interface LeaderPaperSession {
  id: number
  candidateId: number
  status: string
  startedAt: number
  endedAt?: number
  tradeCount: number
  filteredCount: number
  openExposure: string
  totalRealizedPnl: string
  totalUnrealizedPnl: string
  copyablePnl: string
  maxDrawdown: string
  unknownValuationExposure: string
  confirmedZeroExposure: string
  filteredRatio: string
  lastProcessedEventTime?: number
  scoreSnapshot?: string
}

export interface LeaderPaperTrade {
  id: number
  sessionId: number
  candidateId: number
  activityEventId?: number
  leaderTradeId: string
  marketId: string
  marketTitle?: string
  marketSlug?: string
  side: string
  outcome?: string
  outcomeIndex?: number
  leaderPrice?: string
  leaderSize?: string
  simulatedPrice?: string
  simulatedSize?: string
  simulatedAmount?: string
  fillAssumption: string
  quoteConfidence: string
  quoteSource?: string
  quoteTimestamp?: number
  filterResult: string
  filterReason?: string
  valuationStatus: string
  realizedPnl?: string
  eventTime: number
  createdAt: number
}

export interface LeaderPaperPosition {
  id: number
  sessionId: number
  candidateId: number
  marketId: string
  outcome?: string
  outcomeIndex?: number
  quantity: string
  cost: string
  avgPrice: string
  currentPrice?: string
  currentValue: string
  realizedPnl: string
  unrealizedPnl: string
  valuationStatus: string
  quoteConfidence: string
  quoteSource?: string
  quoteTimestamp?: number
  updatedAt: number
}

export interface LeaderResearchSourceState {
  sourceType: string
  status: string
  lastSuccessAt?: number
  lastFailureAt?: number
  lastRunAt?: number
  lastCandidateCount: number
  errorClass?: string
  errorMessage?: string
  stale: boolean
  disabledReason?: string
  lastCursor?: string
  updatedAt: number
}

export interface LeaderResearchEvent {
  id: number
  candidateId?: number
  runId?: number
  eventType: string
  reason?: string
  payloadSummary?: string
  notificationStatus: string
  notificationError?: string
  dedupeKey?: string
  createdAt: number
  notifiedAt?: number
}

export interface LeaderResearchApprovalRequest {
  candidateId: number
  accountId: number
  confirm?: boolean
}

export interface LeaderResearchApprovalPreviewAccount {
  accountId: number
  accountName?: string
  walletAddress: string
  proxyAddress: string
  enabled: boolean
  readOnly: boolean
  duplicateConfigId?: number
  duplicateConfigEnabled?: boolean
}

export interface LeaderResearchApprovalPreviewResponse {
  candidateId: number
  leaderId?: number
  poolId?: number
  category: string
  strategyType?: string
  researchState: string
  riskFlags: string[]
  locked: boolean
  canCreate: boolean
  blockerCodes: string[]
  accounts: LeaderResearchApprovalPreviewAccount[]
}

export interface LeaderResearchApprovalResponse {
  copyTrading: CopyTrading
  warning: string
}

/**
 * 跟单创建请求
 * 所有配置参数都需要手动输入，模板仅用于前端快速填充表单
 */
export interface CopyTradingCreateRequest {
  accountId: number
  leaderId: number
  enabled?: boolean
  // 跟单配置参数
  copyMode?: CopyMode
  copyRatio?: string
  fixedAmount?: string
  maxOrderSize?: string
  minOrderSize?: string
  maxDailyLoss?: string
  maxDailyOrders?: number
  priceTolerance?: string
  delaySeconds?: number
  pollIntervalSeconds?: number
  useWebSocket?: boolean
  websocketReconnectInterval?: number
  websocketMaxRetries?: number
  supportSell?: boolean
  reverseCopy?: boolean
  // 过滤条件
  minOrderDepth?: string
  maxSpread?: string
  minPrice?: string  // 最低价格（可选），NULL表示不限制最低价
  maxPrice?: string  // 最高价格（可选），NULL表示不限制最高价
  // 最大仓位配置
  maxPositionValue?: string  // 最大仓位金额（USDC），NULL表示不启用
  // 关键字过滤配置
  keywordFilterMode?: 'DISABLED' | 'WHITELIST' | 'BLACKLIST'  // 关键字过滤模式
  keywords?: string[]  // 关键字列表，当keywordFilterMode为DISABLED时为null
  // 新增配置字段
  configName?: string  // 配置名（可选，但提供时必须非空）
  pushFailedOrders?: boolean  // 推送失败订单（可选）
  pushFilteredOrders?: boolean  // 推送已过滤订单（可选）
  maxMarketEndDate?: number  // 市场截止时间限制（毫秒时间戳），仅跟单截止时间小于此时间的订单，NULL表示不启用
}

/**
 * 跟单更新请求
 */
export interface CopyTradingUpdateRequest {
  copyTradingId: number
  enabled?: boolean
  // 跟单配置参数（可选，只更新提供的字段）
  copyMode?: CopyMode
  copyRatio?: string
  fixedAmount?: string
  maxOrderSize?: string
  minOrderSize?: string
  maxDailyLoss?: string
  maxDailyOrders?: number
  priceTolerance?: string
  delaySeconds?: number
  pollIntervalSeconds?: number
  useWebSocket?: boolean
  websocketReconnectInterval?: number
  websocketMaxRetries?: number
  supportSell?: boolean
  reverseCopy?: boolean
  // 过滤条件
  minOrderDepth?: string
  maxSpread?: string
  minPrice?: string  // 最低价格（可选），NULL表示不限制最低价
  maxPrice?: string  // 最高价格（可选），NULL表示不限制最高价
  // 最大仓位配置
  maxPositionValue?: string  // 最大仓位金额（USDC），NULL表示不启用
  // 关键字过滤配置
  keywordFilterMode?: 'DISABLED' | 'WHITELIST' | 'BLACKLIST'  // 关键字过滤模式
  keywords?: string[]  // 关键字列表，当keywordFilterMode为DISABLED时为null
  // 新增配置字段
  configName?: string  // 配置名（可选，但提供时必须非空）
  pushFailedOrders?: boolean  // 推送失败订单（可选）
  pushFilteredOrders?: boolean  // 推送已过滤订单（可选）
  maxMarketEndDate?: number  // 市场截止时间限制（毫秒时间戳），仅跟单截止时间小于此时间的订单，NULL表示不启用
}

/**
 * 钱包绑定的模板信息
 */
export interface AccountTemplate {
  templateId: number
  templateName: string
  copyTradingId: number
  leaderId: number
  leaderName?: string
  leaderAddress: string
  enabled: boolean
}

/**
 * 钱包绑定的模板列表响应
 */
export interface AccountTemplatesResponse {
  list: AccountTemplate[]
  total: number
}

/**
 * 跟单订单
 */
export interface CopyOrder {
  id: number
  accountId: number
  templateId: number
  copyTradingId: number
  leaderId: number
  leaderAddress: string
  leaderName?: string
  marketId: string
  category: string
  side: 'BUY' | 'SELL'
  price: string
  size: string
  copyRatio: string
  orderId?: string
  status: string
  filledSize: string
  pnl?: string
  createdAt: number
}

/**
 * 订单列表响应
 */
export interface OrderListResponse {
  list: CopyOrder[]
  total: number
  page: number
  limit: number
}

/**
 * 统计信息
 */
export interface Statistics {
  totalOrders: number
  totalPnl: string
  historicalPnl: string
  winRate: string
  avgPnl: string
  maxProfit: string
  maxLoss: string
  openPositionCount?: number
  openPositionValue?: string
  netCashflow?: string
  availableBalance?: string
  estimatedTotalAssets?: string
  attemptedOrders?: number
  failedOrders?: number
  pendingOrders?: number
}

/**
 * 账户仓位信息
 */
export interface AccountPosition {
  accountId: number
  accountName?: string
  walletAddress: string
  proxyAddress: string
  marketId: string
  marketTitle?: string
  marketSlug?: string  // 显示用的 slug
  eventSlug?: string  // 跳转用的 slug（从 events[0].slug 获取）
  marketIcon?: string  // 市场图标 URL
  side: string  // 结果名称（如 "YES", "NO", "Pakistan" 等）
  outcomeIndex?: number  // 结果索引（0, 1, 2...），用于计算 tokenId
  quantity: string  // 显示用的数量（可能被截位）
  originalQuantity?: string  // 原始数量（保留完整精度，用于100%出售）
  avgPrice: string
  currentPrice: string
  currentValue: string
  initialValue: string
  pnl: string
  percentPnl: string
  realizedPnl?: string
  percentRealizedPnl?: string
  redeemable: boolean
  mergeable: boolean
  endDate?: string
  isCurrent: boolean  // true: 当前仓位（有持仓），false: 历史仓位（已平仓）
}

/**
 * 仓位列表响应
 */
export interface PositionListResponse {
  currentPositions: AccountPosition[]
  historyPositions: AccountPosition[]
}

export interface BridgePortfolioPosition {
  marketTitle: string
  side: string
  quantity: number
  currentValue?: number | null
  pnl?: number | null
  percentPnl?: number | null
  marketIcon?: string | null
  marketSlug?: string | null
  eventSlug?: string | null
  redeemable: boolean
}

export interface BridgePortfolioResponse {
  positions: BridgePortfolioPosition[]
  syncedAt?: number | null
  walletAddress?: string | null
  availableBalance?: number | null
  portfolioComplete: boolean
  emptyStateConfirmed: boolean
  pendingRedeemValue?: number | null
  redeemablePositionCount?: number | null
  redeemValuationStatus: string
}

/**
 * 仓位卖出请求
 */
export interface PositionSellRequest {
  accountId: number
  marketId: string
  side: string  // 结果名称（如 "YES", "NO", "Pakistan" 等）
  outcomeIndex?: number  // 结果索引（0, 1, 2...），用于计算 tokenId（推荐提供）
  orderType: 'MARKET' | 'LIMIT'
  quantity?: string  // 卖出数量（可选，手动输入时使用）
  percent?: string  // 卖出百分比（可选，BigDecimal字符串，支持小数，0-100之间，选择百分比按钮时使用）
  price?: string  // 限价订单必需
}

/**
 * 仓位卖出响应
 */
export interface PositionSellResponse {
  orderId: string
  marketId: string
  side: string
  orderType: string
  quantity: string
  price?: string
  status: string
  createdAt: number
}

/**
 * Bridge 只读账户仓位卖出请求
 */
export interface BridgePositionSellRequest {
  accountId: number
  marketId: string
  side: string
  outcomeIndex?: number
  orderType: 'MARKET' | 'LIMIT'
  quantity?: string
  percent?: string
}

/**
 * Bridge 只读账户仓位卖出响应
 */
export interface BridgePositionSellResponse {
  recordId?: number
  externalTradeId?: string
  status: string
}

export interface DailyAssetPoint {
  dayStartAt: number
  availableBalance: string
  positionsValue: string
  pendingRedeemValue: string | null
  redeemablePositionCount: number | null
  redeemValuationStatus: 'COMPLETE' | 'UNKNOWN'
  totalAssets: string | null
  unknownPositionCount: number
  valuationStatus: 'COMPLETE' | 'INCOMPLETE' | 'REDEEM_VALUE_UNKNOWN'
  snapshotType: 'DAILY_FIRST_SUCCESS' | 'MIDNIGHT'
  captureOffsetMs: number
  capturedAt: number
}

export interface PortfolioExposureBucket {
  key: string
  label: string
  value: string
  percentOfTotalAssets: string | null
  positionCount: number
  attributionSource: 'TRADE_LEDGER' | 'MARKET_METADATA' | 'TITLE_PATTERN' | 'EVENT_SLUG' | 'UNKNOWN' | 'MIXED'
  attributionQuality: 'EXACT' | 'INFERRED' | 'UNKNOWN' | 'MIXED'
  leaderId: number | null
  costBasis: string | null
  unrealizedPnl: string | null
  firstObservedAt: number | null
  positionKeys: string[]
}

export interface PortfolioExposureDimensionCoverage {
  knownValue: string
  unknownValue: string
  knownValueCoveragePercent: string | null
  minimumShadowCoveragePercent: string
  status: 'READY_FOR_SHADOW' | 'INSUFFICIENT_ATTRIBUTION' | 'VALUATION_INCOMPLETE'
  shadowEligible: boolean
}

export interface PortfolioExposureResponse {
  account: {
    accountId: number
    accountName?: string | null
    walletAddress: string
    availableBalance: string | null
    openPositionsValue: string
    pendingRedeemValue: string | null
    totalAssets: string | null
    valuationStatus: string
    positionCostBasis: string | null
    unrealizedPnl: string | null
    firstObservedAt: number | null
    positionCount: number
    asOf: number | null
  }
  leaders: PortfolioExposureBucket[]
  categories: PortfolioExposureBucket[]
  events: PortfolioExposureBucket[]
  markets: PortfolioExposureBucket[]
  coverage: {
    totalPositions: number
    unknownValuePositions: number
    unknownLeaderPositions: number
    unknownCategoryPositions: number
    unknownEventPositions: number
    unknownMarketPositions: number
    leader: PortfolioExposureDimensionCoverage
    category: PortfolioExposureDimensionCoverage
    event: PortfolioExposureDimensionCoverage
    market: PortfolioExposureDimensionCoverage
  }
}

export type PortfolioRelationType = 'DUPLICATE' | 'TRUE_HEDGE' | 'PSEUDO_HEDGE' | 'RELATED' | 'LONG_OCCUPIED' | 'UNKNOWN'

export interface PortfolioPositionRelation {
  type: PortfolioRelationType
  category: string | null
  entityKey: string | null
  positionKeys: string[]
  relatedValue: string | null
  unmatchedValue: string | null
  confidence: 'HIGH' | 'MEDIUM' | 'LOW'
  rationale: string
}

export interface PortfolioRelationResponse {
  accountId: number
  asOf: number | null
  positions: Array<{
    positionKey: string
    marketId: string | null
    eventSlug: string | null
    outcome: string
    category: string | null
    marketTitle: string
    currentValue: string | null
    quantity: string
    firstObservedAt: number
    marketEndAt: number | null
  }>
  relations: PortfolioPositionRelation[]
  countsByType: Partial<Record<PortfolioRelationType, number>>
  relatedValueByType: Partial<Record<PortfolioRelationType, string>>
  generatedAt: number
}

export interface PortfolioBuyControl {
  accountId: number
  paused: boolean
  reason: string | null
  updatedBy: string | null
  updatedAt: number | null
  changed: boolean
  audit: Array<{ action: 'PAUSE' | 'RESUME'; reason: string | null; actor: string; createdAt: number }>
}

export interface PortfolioRiskReplayMetric {
  code: string
  value: string | null
  status: 'AVAILABLE' | 'UNAVAILABLE' | 'INSUFFICIENT_DATA'
  rationale: string
}

export interface PortfolioRiskHistoricalReplay {
  accountId: number
  requestedSince: number
  generatedAt: number
  scopedBridgeRecords: number
  unscopedBridgeRecords: number
  buySuccess: number
  buyFailed: number
  sellSuccess: number
  sellFailed: number
  failureTaxonomy: Record<string, number>
  metrics: PortfolioRiskReplayMetric[]
  blockers: string[]
}

export interface PortfolioReductionDimensionImpact {
  dimension: 'LEADER' | 'CATEGORY' | 'EVENT' | 'MARKET'
  key: string
  label: string
  beforeValue: string
  afterValue: string
  beforePercent: string | null
  afterPercent: string | null
  calculationQuality: 'EXACT' | 'ESTIMATED_PRO_RATA'
}

export interface PortfolioReductionPreview {
  draftId: string
  accountId: number
  positionKey: string
  marketTitle: string
  outcome: string
  requestedQuantity: string
  availableQuantity: string
  estimatedProceeds: string
  beforeAvailableBalance: string
  afterAvailableBalance: string
  beforeOpenPositionsValue: string
  afterOpenPositionsValue: string
  beforeTotalAssets: string
  afterTotalAssets: string
  impacts: PortfolioReductionDimensionImpact[]
  status: 'DRAFT' | 'EXPIRED' | 'CONFIRMED' | 'EXECUTING' | 'SUBMITTED' | 'EXECUTED' | 'FAILED'
  executionEnabled: boolean
  createdBy: string
  confirmedBy: string | null
  confirmedAt: number | null
  executionRequestedBy: string | null
  executionRequestedAt: number | null
  executionExternalTradeId: string | null
  executionRecordId: number | null
  executionError: string | null
  executionAttempt: number
  createdAt: number
  expiresAt: number
}

/**
 * 市场价格请求
 */
export interface MarketPriceRequest {
  marketId: string
}

/**
 * 市场当前价格响应
 */
export interface MarketPriceResponse {
  marketId: string
  currentPrice: string
}

/**
 * 仓位推送消息类型
 */
export type PositionPushMessageType = 'FULL' | 'INCREMENTAL'

/**
 * 仓位推送消息
 */
export interface PositionPushMessage {
  type: PositionPushMessageType  // 消息类型：FULL（全量）或 INCREMENTAL（增量）
  timestamp: number  // 消息时间戳
  currentPositions?: AccountPosition[]  // 当前仓位列表（全量或增量）
  historyPositions?: AccountPosition[]  // 历史仓位列表（全量或增量）
  removedPositionKeys?: string[]  // 已删除的仓位键（仅增量推送时使用）
}

/**
 * 获取仓位唯一键
 */
export function getPositionKey(position: AccountPosition): string {
  return [
    String(position.accountId),
    (position.marketId || '').toLowerCase(),
    position.outcomeIndex ?? '',
    (position.side || '').toLowerCase(),
    String(position.isCurrent)
  ].join('|')
}

/**
 * Polymarket 订单消息（来自 WebSocket User Channel）
 */
export interface OrderMessage {
  asset_id: string
  associate_trades?: string[]
  event_type: string  // "order"
  id: string  // order id
  market: string  // condition ID of market
  order_owner: string  // owner of order
  original_size: string  // original order size
  outcome: string  // outcome
  owner: string  // owner of orders
  price: string  // price of order
  side: string  // BUY/SELL
  size_matched: string  // size of order that has been matched
  timestamp: string  // time of event
  type: string  // PLACEMENT/UPDATE/CANCELLATION
}

/**
 * 订单详情（通过 API 获取）
 * price 为订单限价，avgFilledPrice 为平均成交价（有成交时优先用于展示）
 */
export interface OrderDetail {
  id: string  // 订单 ID
  market: string  // 市场 ID (condition ID)
  side: string  // BUY/SELL
  price: string  // 订单限价
  size: string  // 订单大小
  filled: string  // 已成交数量
  status: string  // 订单状态
  createdAt: string  // 创建时间（ISO 8601 格式）
  marketName?: string  // 市场名称
  marketSlug?: string  // 市场 slug
  marketIcon?: string  // 市场图标
  avgFilledPrice?: string  // 平均成交价（有成交时优先展示）
}

/**
 * 订单推送消息
 */
export interface OrderPushMessage {
  accountId: number
  accountName: string
  order: OrderMessage  // 订单信息（来自 WebSocket）
  orderDetail?: OrderDetail  // 订单详情（通过 API 获取）
  timestamp?: number  // 推送时间戳
  // 跟单相关字段（可选，仅在跟单触发的订单时提供）
  leaderName?: string  // Leader 名称（备注）
  configName?: string  // 跟单配置名
}

/**
 * 账户赎回仓位项（包含账户ID）
 */
export interface AccountRedeemPositionItem {
  accountId: number
  marketId: string
  outcomeIndex: number
  side?: string
}

/**
 * 仓位赎回请求（支持多账户）
 */
export interface PositionRedeemRequest {
  positions: AccountRedeemPositionItem[]
}

/**
 * 赎回的仓位信息
 */
export interface RedeemedPositionInfo {
  marketId: string
  side: string
  outcomeIndex: number
  quantity: string
  value: string
}

/**
 * 账户赎回交易信息
 */
export interface AccountRedeemTransaction {
  accountId: number
  accountName?: string
  transactionHash: string
  positions: RedeemedPositionInfo[]
}

/**
 * 仓位赎回响应
 */
export interface PositionRedeemResponse {
  transactions: AccountRedeemTransaction[]
  totalRedeemedValue: string
  createdAt: number
}

/**
 * 可赎回仓位信息
 */
export interface RedeemablePositionInfo {
  accountId: number
  accountName?: string
  marketId: string
  marketTitle?: string
  side: string
  outcomeIndex: number
  quantity: string
  value: string
}

/**
 * 可赎回仓位统计响应
 */
export interface RedeemablePositionsSummary {
  totalCount: number
  totalValue: string
  positions: RedeemablePositionInfo[]
}

/**
 * 跟单关系统计信息
 */
export interface CopyTradingStatistics {
  copyTradingId: number
  accountId: number
  accountName: string | null
  leaderId: number
  leaderName: string | null
  enabled: boolean
  
  // 买入统计
  totalBuyQuantity: string
  totalBuyOrders: number
  totalBuyAmount: string
  avgBuyPrice: string
  
  // 卖出统计
  totalSellQuantity: string
  totalSellOrders: number
  totalSellAmount: string
  
  // 持仓统计
  currentPositionQuantity: string
  currentPositionCost: string
  currentPositionValue: string  // 按当前价格估算的持仓市值
  zeroValuePositionCost?: string
  confirmedZeroValuePositionCost?: string
  quoteOverallStatus?: 'AVAILABLE' | 'NO_MATCH' | 'UNAVAILABLE'
  quoteAvailableCount?: number
  quoteNoMatchCount?: number
  quoteUnavailableCount?: number
  quoteIncomplete?: boolean
  riskDiagnosis?: CopyTradingRiskDiagnosis | null
  
  // 盈亏统计
  totalRealizedPnl: string
  totalUnrealizedPnl: string
  totalPnl: string
  totalPnlPercent: string
}

export interface CopyTradingRiskDiagnosis {
  copyTradingId: number
  totalRealizedPnl: string
  totalUnrealizedPnl: string
  totalPnl: string
  currentPositionCost: string
  currentPositionValue: string
  zeroValuePositionCost: string
  confirmedZeroValuePositionCost: string
  zeroSellLoss: string
  openPositionQuantity: string
  totalBuyOrders: number
  totalSellRecords: number
  totalMatchDetails: number
  filteredOrderCount: number
  sampleSize: number
  lowConfidence: boolean
  confidenceReason: string
  quoteOverallStatus: 'AVAILABLE' | 'NO_MATCH' | 'UNAVAILABLE'
  quoteAvailableCount: number
  quoteNoMatchCount: number
  quoteUnavailableCount: number
  dataIncomplete: boolean
  missingSources: string[]
  topLosingMarkets: Array<{
    marketId: string
    realizedPnl: string
    matchedOrders: number
  }>
  riskWarnings: Array<{
    field: string
    currentValue: string | null
    suggestedValue: string
    severity: 'LOW' | 'MEDIUM' | 'HIGH'
    reason: string
  }>
  generatedAt: number
}

/**
 * 买入订单信息
 */
export interface BuyOrderInfo {
  orderId: string
  leaderTradeId: string
  marketId: string
  marketTitle?: string  // 市场名称
  marketSlug?: string  // 市场 slug（用于显示）
  eventSlug?: string  // 跳转用的 slug（从 events[0].slug 获取）
  marketCategory?: string  // 市场分类（sports, crypto 等）
  side: string
  quantity: string
  price: string
  amount: string
  matchedQuantity: string
  remainingQuantity: string
  status: 'filled' | 'partially_matched' | 'fully_matched'
  createdAt: number
}

/**
 * 卖出订单信息
 */
export interface SellOrderInfo {
  orderId: string
  leaderTradeId: string
  marketId: string
  marketTitle?: string  // 市场名称
  marketSlug?: string  // 市场 slug（用于显示）
  eventSlug?: string  // 跳转用的 slug（从 events[0].slug 获取）
  marketCategory?: string  // 市场分类（sports, crypto 等）
  side: string
  quantity: string
  price: string
  amount: string
  realizedPnl: string
  status?: string  // 卖出状态（filled, partially_matched, fully_matched）
  createdAt: number
}

/**
 * 匹配订单信息
 */
export interface MatchedOrderInfo {
  sellOrderId: string
  buyOrderId: string
  marketId?: string  // 市场ID
  marketTitle?: string  // 市场名称
  marketSlug?: string  // 市场 slug（用于显示）
  eventSlug?: string  // 跳转用的 slug（从 events[0].slug 获取）
  marketCategory?: string  // 市场分类（sports, crypto 等）
  matchedQuantity: string
  buyPrice: string
  sellPrice: string
  realizedPnl: string
  matchedAt: number
}

/**
 * 订单跟踪列表响应
 */
export interface OrderTrackingListResponse {
  list: BuyOrderInfo[] | SellOrderInfo[] | MatchedOrderInfo[]
  total: number
  page: number
  limit: number
}

/**
 * 订单跟踪查询请求
 */
export interface OrderTrackingRequest {
  copyTradingId: number
  type: 'buy' | 'sell' | 'matched'
  page?: number
  limit?: number
  marketId?: string
  marketTitle?: string
  status?: string
  sellOrderId?: string
  buyOrderId?: string
}

/**
 * 账户历史订单查询请求
 */
export interface AccountOrderTrackingRequest {
  accountId: number
  type: 'buy' | 'sell' | 'matched'
  page?: number
  limit?: number
  marketId?: string
  marketTitle?: string
  status?: string
  sellOrderId?: string
  buyOrderId?: string
}

/**
 * 按市场分组的订单查询请求
 */
export interface MarketGroupedOrdersRequest {
  copyTradingId: number
  type: 'buy' | 'sell'
  page?: number
  limit?: number
  marketId?: string
  marketTitle?: string
}

/**
 * 单个市场的订单统计信息
 */
export interface MarketOrderStats {
  count: number
  totalAmount: string  // 总金额
  totalPnl?: string  // 总盈亏（买入订单未实现盈亏，此字段为空）
  fullyMatched: boolean  // 是否全部成交
  fullyMatchedCount: number  // 完全成交的订单数
  partiallyMatchedCount: number  // 部分成交的订单数
  filledCount: number  // 未成交的订单数
}

/**
 * 单个市场分组的响应数据
 */
export interface MarketOrderGroup {
  marketId: string
  marketTitle?: string
  marketSlug?: string  // 显示用的 slug
  eventSlug?: string  // 跳转用的 slug（从 events[0].slug 获取）
  marketCategory?: string
  stats: MarketOrderStats
  orders: BuyOrderInfo[] | SellOrderInfo[]  // 订单列表
}

/**
 * 按市场分组的订单列表响应
 */
export interface MarketGroupedOrdersResponse {
  list: MarketOrderGroup[]
  total: number  // 市场总数
  page: number
  limit: number
}

/**
 * 被过滤订单信息
 */
export interface FilteredOrder {
  id: number
  copyTradingId: number
  accountId: number
  accountName?: string
  leaderId: number
  leaderName?: string
  leaderTradeId: string
  marketId: string
  marketTitle?: string
  marketSlug?: string
  side: 'BUY' | 'SELL'
  outcomeIndex?: number
  outcome?: string
  price: string
  size: string
  calculatedQuantity?: string
  filterReason: string
  filterType: string
  createdAt: number
}

/**
 * 被过滤订单列表请求
 */
export interface FilteredOrderListRequest {
  copyTradingId: number
  filterType?: string
  page?: number
  limit?: number
  startTime?: number
  endTime?: number
}

/**
 * 被过滤订单列表响应
 */
export interface FilteredOrderListResponse {
  list: FilteredOrder[]
  total: number
  page: number
  limit: number
}

/**
 * 消息推送配置
 */
export interface NotificationConfig {
  id?: number
  type: string  // telegram、discord、slack 等
  name: string  // 配置名称
  enabled: boolean  // 是否启用
  config: {
    botToken?: string  // Telegram Bot Token
    chatIds?: string[]  // Telegram Chat IDs
    [key: string]: any  // 其他配置字段
  }
  createdAt?: number
  updatedAt?: number
}

/**
 * 通知配置请求
 */
export interface NotificationConfigRequest {
  type: string
  name: string
  enabled?: boolean
  config: {
    botToken?: string
    chatIds?: string[] | string  // 支持数组或逗号分隔的字符串
    [key: string]: any
  }
}

/**
 * 通知配置更新请求
 */
/**
 * 系统配置响应
 */
export interface SystemConfig {
  builderApiKeyConfigured: boolean
  builderSecretConfigured: boolean
  builderPassphraseConfigured: boolean
  builderApiKeyDisplay?: string  // Builder API Key 显示值（完整）
  builderSecretDisplay?: string  // Builder Secret 显示值（完整）
  builderPassphraseDisplay?: string  // Builder Passphrase 显示值（完整）
  autoRedeemEnabled: boolean  // 自动赎回（系统级别配置，默认开启）
}

/**
 * Builder API Key 更新请求
 */
export interface BuilderApiKeyUpdateRequest {
  builderApiKey?: string
  builderSecret?: string
  builderPassphrase?: string
}

export interface NotificationConfigUpdateRequest {
  id: number
  type: string
  name: string
  enabled?: boolean
  config: {
    botToken?: string
    chatIds?: string[] | string
    [key: string]: any
  }
}


/**
 * RPC 节点配置类型
 */
export interface RpcNodeConfig {
  id: number
  providerType: 'ALCHEMY' | 'INFURA' | 'QUICKNODE' | 'CHAINSTACK' | 'GETBLOCK' | 'CUSTOM' | 'PUBLIC'
  name: string
  httpUrl: string
  wsUrl?: string
  apiKeyMasked?: string  // 脱敏后的 API Key
  enabled: boolean
  priority: number
  lastCheckTime?: number
  lastCheckStatus?: 'HEALTHY' | 'UNHEALTHY' | 'UNKNOWN'
  responseTimeMs?: number
  createdAt: number
  updatedAt: number
}

/**
 * 添加 RPC 节点请求
 */
export interface RpcNodeAddRequest {
  providerType: string
  name: string
  apiKey?: string  // 主流服务商需要
  httpUrl?: string  // CUSTOM 需要
  wsUrl?: string
}

/**
 * 更新 RPC 节点请求
 */
export interface RpcNodeUpdateRequest {
  id: number
  name?: string
  enabled?: boolean
  priority?: number
}

/**
 * 节点健康检查结果
 */
export interface NodeCheckResult {
  status: 'HEALTHY' | 'UNHEALTHY' | 'UNKNOWN'
  message: string
  checkTime: number
  responseTimeMs?: number
  blockNumber?: string
}

/**
 * 回测任务 DTO
 */
export interface BacktestTaskDto {
  id: number
  taskName: string
  leaderId: number
  leaderName?: string
  leaderAddress?: string
  initialBalance: string
  finalBalance?: string
  profitAmount?: string
  profitRate?: string
  backtestDays: number
  startTime: number
  endTime?: number
  status: string  // PENDING/RUNNING/COMPLETED/STOPPED/FAILED
  progress: number
  totalTrades: number
  createdAt: number
  executionStartedAt?: number
  executionFinishedAt?: number
}

/**
 * 加密价差策略
 */
export interface CryptoTailStrategyDto {
  id: number
  accountId: number
  name?: string
  marketSlugPrefix: string
  marketTitle?: string
  intervalSeconds: number
  windowStartSeconds: number
  windowEndSeconds: number
  minPrice: string
  maxPrice: string
  amountMode: string
  amountValue: string
  /** 价差模式: NONE, FIXED, AUTO */
  spreadMode?: string
  /** 价差数值 */
  spreadValue?: string | null
  /** 价差方向: MIN=最小价差（价差>=配置值触发）, MAX=最大价差（价差<=配置值触发） */
  spreadDirection?: string
  enabled: boolean
  lastTriggerAt?: number
  /** 已实现总收益 USDC */
  totalRealizedPnl?: string
  settledCount?: number
  winCount?: number
  /** 胜率 0~1 */
  winRate?: string
  createdAt: number
  updatedAt: number
}

/** 自动最小价差计算响应 */
export interface CryptoTailAutoMinSpreadResponse {
  minSpreadUp: string
  minSpreadDown: string
}

/**
 * 加密价差策略触发记录
 */
export interface CryptoTailStrategyTriggerDto {
  id: number
  strategyId: number
  periodStartUnix: number
  marketTitle?: string
  outcomeIndex: number
  triggerPrice: string
  amountUsdc: string
  orderId?: string
  status: string
  failReason?: string
  resolved?: boolean
  /** 已实现盈亏 USDC（结算后有值） */
  realizedPnl?: string
  winnerOutcomeIndex?: number
  settledAt?: number
  createdAt: number
}

/** 收益曲线请求 */
export interface CryptoTailPnlCurveRequest {
  strategyId: number
  startDate?: number
  endDate?: number
}

/** 收益曲线单点 */
export interface CryptoTailPnlCurvePoint {
  timestamp: number
  cumulativePnl: string
  pointPnl: string
  settledCount: number
}

/** 收益曲线响应 */
export interface CryptoTailPnlCurveResponse {
  strategyId: number
  strategyName: string
  totalRealizedPnl: string
  settledCount: number
  winCount: number
  winRate: string | null
  maxDrawdown: string | null
  curveData: CryptoTailPnlCurvePoint[]
}

/**
 * 加密价差策略市场选项
 */
export interface CryptoTailMarketOptionDto {
  slug: string
  title: string
  intervalSeconds: number
  periodStartUnix: number
  endDate?: string
}

/**
 * 加密价差策略监控初始化响应
 */
export interface CryptoTailMonitorInitResponse {
  /** 策略ID */
  strategyId: number
  /** 策略名称 */
  name: string
  /** 账户ID */
  accountId: number
  /** 账户名称 */
  accountName: string
  /** 市场 slug 前缀 */
  marketSlugPrefix: string
  /** 市场标题 */
  marketTitle: string
  /** 周期秒数 (300=5m, 900=15m) */
  intervalSeconds: number
  /** 当前周期开始时间 (Unix 秒) */
  periodStartUnix: number
  /** 时间窗口开始秒数 */
  windowStartSeconds: number
  /** 时间窗口结束秒数 */
  windowEndSeconds: number
  /** 最低价格 */
  minPrice: string
  /** 最高价格 */
  maxPrice: string
  /** 最小价差模式: NONE, FIXED, AUTO */
  minSpreadMode: string
  /** 价差方向: MIN（显示周期内最小价差）, MAX（显示周期内最大价差） */
  spreadDirection?: string
  /** 最小价差数值 (FIXED 时有值) */
  minSpreadValue?: string
  /** 自动计算的最小价差 (Up方向) */
  autoMinSpreadUp?: string
  /** 自动计算的最小价差 (Down方向) */
  autoMinSpreadDown?: string
  /** BTC 开盘价 USDC（来自币安 K 线） */
  openPriceBtc?: string
  /** Up tokenId */
  tokenIdUp?: string
  /** Down tokenId */
  tokenIdDown?: string
  /** 当前时间 (毫秒时间戳) */
  currentTimestamp: number
  /** 是否启用 */
  enabled: boolean
  /** 投入金额模式: FIXED or RATIO */
  amountMode?: string
  /** 投入金额数值 */
  amountValue?: string
}

/**
 * 加密价差策略监控实时推送数据
 */
export interface CryptoTailMonitorPushData {
  /** 策略ID */
  strategyId: number
  /** 推送时间 (毫秒时间戳) */
  timestamp: number
  /** 当前周期开始时间 (Unix 秒) */
  periodStartUnix: number
  /** 当前周期市场标题（周期切换时更新） */
  marketTitle?: string
  /** 当前价格 (Up方向，来自订单簿) */
  currentPriceUp?: string
  /** 当前价格 (Down方向，来自订单簿) */
  currentPriceDown?: string
  /** 当前价差 (Up方向: 1 - currentPriceUp) */
  spreadUp?: string
  /** 当前价差 (Down方向: currentPriceUp) */
  spreadDown?: string
  /** 最小价差线 (Up方向，USDC) */
  minSpreadLineUp?: string
  /** 最小价差线 (Down方向，USDC) */
  minSpreadLineDown?: string
  /** BTC 开盘价 USDC */
  openPriceBtc?: string
  /** BTC 最新价 USDC */
  currentPriceBtc?: string
  /** BTC 价差 USDC（currentPriceBtc - openPriceBtc） */
  spreadBtc?: string
  /** 周期剩余秒数 */
  remainingSeconds: number
  /** 是否在时间窗口内 */
  inTimeWindow: boolean
  /** 是否在价格区间内 (Up方向) */
  inPriceRangeUp: boolean
  /** 是否在价格区间内 (Down方向) */
  inPriceRangeDown: boolean
  /** 是否已触发 */
  triggered: boolean
  /** 触发方向: UP, DOWN, null */
  triggerDirection?: string
  /** 周期是否已结束 */
  periodEnded: boolean
}

export interface CryptoTailManualOrderResponse {
  /** 是否成功 */
  success: boolean
  /** 订单ID */
  orderId?: string
  /** 提示消息 */
  message: string
  /** 下单详情 */
  orderDetails?: ManualOrderDetails
}

export interface ManualOrderDetails {
  /** 策略ID */
  strategyId: number
  /** 方向 */
  direction: string
  /** 下单价格 */
  price: string
  /** 下单数量 */
  size: string
  /** 总金额 */
  totalAmount: string
}

// ==================== 消息模板相关类型 ====================

/**
 * 消息模板
 */
export interface NotificationTemplate {
  id?: number
  templateType: string  // 模板类型
  templateContent: string  // 模板内容
  isDefault: boolean  // 是否使用默认模板
  createdAt?: number
  updatedAt?: number
}

/**
 * 模板类型信息
 */
export interface TemplateTypeInfo {
  type: string  // 模板类型
  name: string  // 类型名称
  description: string  // 类型描述
}

/**
 * 模板变量
 */
export interface TemplateVariable {
  key: string  // 变量名
  category: string  // 分类
  sortOrder: number  // 排序顺序
}

/**
 * 模板变量分类
 */
export interface TemplateVariableCategory {
  key: string  // 分类 key
  sortOrder: number  // 排序顺序
}

/**
 * 模板变量列表响应
 */
export interface TemplateVariablesResponse {
  templateType: string  // 模板类型
  categories: TemplateVariableCategory[]  // 分类列表
  variables: TemplateVariable[]  // 变量列表
}

/**
 * 桥接交易记录（由 Polymtrade Bridge 等外部执行器写入）
 */
export interface BridgeTradeRecord {
  id: number
  bridgeId: string
  externalTradeId?: string
  marketId: string
  marketTitle?: string
  side: string
  outcome?: string
  outcomeIndex?: number
  quantity: string
  price: string
  amount: string
  fee: string
  status: string
  errorMessage?: string
  rawPayload?: string
  ledgerNetQuantity?: string
  snapshotQuantity?: string
  snapshotSyncedAt?: number
  positionMismatch?: boolean
  positionMismatchReason?: string
  executedAt?: number
  createdAt: number
  updatedAt: number
}

/**
 * 桥接交易记录列表响应
 */
export interface BridgeTradeRecordListResponse {
  list: BridgeTradeRecord[]
  total: number
  page: number
  size: number
}

/**
 * 桥接交易记录列表请求
 */
export interface BridgeTradeRecordListRequest {
  bridgeId?: string
  status?: string
  side?: string
  marketKeyword?: string
  page?: number
  size?: number
}

/**
 * 桥接交易记录详情请求
 */
export interface BridgeTradeRecordDetailRequest {
  id: number
}

/**
 * 桥接交易统计请求
 */
export interface BridgeTradeStatisticsRequest {
  bridgeId?: string
  startTime?: number
  endTime?: number
}

/**
 * 桥接交易统计响应
 */
export interface BridgeTradeStatistics {
  bridgeId?: string
  totalTrades: number
  successTrades: number
  failedTrades: number
  pendingTrades: number
  skippedTrades: number
  retryableFailureTrades: number
  unverifiedSubmissionTrades: number
  buyTrades: number
  sellTrades: number
  successBuyTrades: number
  successSellTrades: number
  successBuyAmount: string
  successSellAmount: string
  totalFees: string
  netCashflow: string
  totalRealizedPnl: string
  availableBalance?: string
  estimatedTotalAssets?: string
  totalPnl: string
  successRate: string
  avgSuccessTradeAmount: string
  openPositionCount: number
  openPositionQuantity: string
  openPositionValue: string
  openPositionPnl: string
  maxPositionProfit: string
  maxPositionLoss: string
  statisticsSource: string
  latestTradeAt?: number
  latestBuyAt?: number
  latestSellAt?: number
  latestSnapshotSyncedAt?: number
}

/**
 * Bridge 执行链路审计请求
 */
export interface BridgeAuditRequest {
  sinceMs?: number
  limit?: number
  failureLimit?: number
  portfolioTimeout?: number
}

/**
 * Bridge 执行链路审计响应
 */
export interface BridgeAuditResponse {
  bridgeId?: string
  syncedAt?: number
  metrics?: BridgeAuditMetrics
  monitorStatus?: BridgeAuditMonitorStatus
  runtimeStatus?: BridgeRuntimeStatus
  reconciliationSuggestions?: BridgeAuditReconciliationSuggestion[]
  nextActionCandidates?: BridgeAuditBucket[]
}

export interface BridgeAuditMetrics {
  recordsChecked?: number
  rawRecordsChecked?: number
  sinceMs?: number
  latestRawRecordTimeMs?: number
  latestRecordTimeMs?: number
  latestFailureTimeMs?: number
  portfolioPositionCount?: number
  pendingTimeoutCount?: number
  recentFailureCount?: number
  successPositionMismatchCount?: number
  activeSuccessPositionMismatchCount?: number
  freshSuccessPositionMismatchCount?: number
  staleSuccessPositionMismatchCount?: number
  reconciledSuccessPositionMismatchCount?: number
  unresolvedSuccessPositionMismatchCount?: number
  reconciliationSuggestionCount?: number
  failureBucketCount?: number
  actionableFailureBucketCount?: number
}

export interface BridgeAuditMonitorStatus {
  status?: 'clear' | 'actionable' | 'no_recent_records' | 'runtime_blocked' | string
  message?: string
  actionableFailureBucketCount?: number
  actionableIssueCount?: number
  pendingTimeoutCount?: number
  recentFailureCount?: number
  activeSuccessPositionMismatchCount?: number
  latestRawRecordTimeMs?: number
  latestRecordTimeMs?: number
  latestFailureTimeMs?: number
  sinceMs?: number
  runtimeBlockReasons?: string[]
  nextActionBuckets?: BridgeAuditBucket[]
}

export interface BridgeAuditBucket {
  bucket?: string
  count?: number
  coveredCount?: number
  uncoveredCount?: number
  priority?: number
  actionability?: string
  nextAction?: string
  sampleRecordIds?: number[]
  uncoveredSampleRecordIds?: number[]
  sampleMarkets?: string[]
  coverageIds?: string[]
  latestCreatedAt?: number
}

export interface BridgeAuditReconciliationSuggestion {
  key?: string
  status?: string
  confidence?: string
  reason?: string
  marketId?: string
  marketTitle?: string
  outcome?: string
  outcomeIndex?: number
  expectedQuantity?: string
  actualQuantity?: string
  latestRecordId?: number
  latestRecordUpdatedAt?: number
  ageMs?: number
  contributingRecordIds?: number[]
  annotationPayload?: BridgeAuditReconciliationPayload
}

export interface BridgeAuditReconciliationPayload {
  status?: string
  note?: string
  actor?: string
  marketId?: string
  marketTitle?: string
  outcome?: string
  outcomeIndex?: number
}

export interface BridgeAuditReconciliationRequest {
  status: string
  note?: string
  actor: string
  marketId: string
  marketTitle?: string
  outcome: string
  outcomeIndex?: number
}

export interface BridgeAuditReconciliationAnnotation {
  status?: string
  note?: string
  actor?: string
  marketId?: string
  marketTitle?: string
  outcome?: string
  outcomeIndex?: number
  reconciledAt?: number
  updatedAt?: number
}

export interface BridgeAuditReconciliationListResponse {
  file?: string
  count?: number
  annotations?: Record<string, BridgeAuditReconciliationAnnotation>
}

export interface BridgeAuditReconciliationSaveResponse {
  status?: string
  key?: string
  file?: string
  annotation?: BridgeAuditReconciliationAnnotation
}

/**
 * Bridge runtime 状态响应
 */
export interface BridgeRuntimeStatus {
  ready?: boolean
  loggedIn?: boolean
  lastError?: string | null
  copyTradingAccountId?: number | null
  copyTradingConfigCount?: number
}

export type FutureBtc5mOrderStatus = 'PENDING' | 'SKIPPED' | 'FAILED' | 'SUBMITTED_UNVERIFIED' | 'FILLED'

export interface FutureBtc5mWalletSnapshot {
  walletAddress: string
  cashUsd: number | null
  observedAt: number
  receivedAt: number
  marketUrl: string
  source: 'FUTURE_PAGE'
  fresh: boolean
}

export interface FutureBtc5mAssetPosition {
  asset: string
  slug: string
  title: string
  side: 'Up' | 'Down'
  quantity: number
  avgPrice: number | null
  currentPrice: number | null
  currentValueUsd: number | null
  cashPnlUsd: number | null
  redeemable: boolean
}

export interface FutureBtc5mAssetBuy {
  id: string
  asset: string
  slug: string
  title: string
  side: 'Up' | 'Down'
  quantity: number
  price: number | null
  amountUsd: number | null
  boughtAt: number
  transactionHash: string | null
  result: 'WIN' | 'LOSS' | 'PENDING' | 'UNKNOWN'
  winningSide: 'Up' | 'Down' | null
}

export interface FutureBtc5mAssets {
  wallet: FutureBtc5mWalletSnapshot | null
  dataStatus: 'READY' | 'PARTIAL' | 'WAITING_WALLET' | 'STALE_WALLET'
  positions: FutureBtc5mAssetPosition[] | null
  recentBuys: FutureBtc5mAssetBuy[] | null
  buyHistoryComplete: boolean
  positionsValueUsd: number | null
  marketDataObservedAt: number | null
  reasons: string[]
  performance?: FutureBtcStrategyPerformance[] | null
}

export interface FutureBtcStrategyPerformance {
  series: '5m' | '15m' | '4h'
  historyComplete: boolean
  settledCount: number
  wins: number
  losses: number
  excludedCount: number
  winRatePercent: number | null
  buyCostUsd: number | null
  payoutUsd: number | null
  netPnlUsd: number | null
  returnPercent: number | null
  firstBoughtAt: number | null
  curve: { at: number, netPnlUsd: number }[]
}

// Paper shadow of the regime filters: every 15m PREPARE decision mirrored as a $1 paper trade,
// resolved from Binance 15m klines (an estimate of the platform's Chainlink settlement).
// G1 keeps only |trend60Bp| >= 15; G2 skips just the 5-15bp chop band.
export interface FutureBtc5mPaperRegimeStats {
  trades: number
  settled: number
  wins: number
  winRate: number | null
  roiPerDollar: number | null
  totalUsd: number
}

export interface FutureBtc5mPaperRegimeTrade {
  periodStart: number
  side: 'Up' | 'Down'
  priceCents: number
  trend60Bp: number
  g1Eligible: boolean
  g2Eligible?: boolean | null
  win: boolean | null
  roi: number | null
}

export interface FutureBtc5mPaperRegime {
  rule: string
  minTrend60Bp: number
  resolutionSource: string
  ruleG2?: string | null
  baseline: FutureBtc5mPaperRegimeStats
  filtered: FutureBtc5mPaperRegimeStats
  filteredG2?: FutureBtc5mPaperRegimeStats | null
  recent: FutureBtc5mPaperRegimeTrade[]
  updatedAt: number
}

export interface FutureBtc5mPreflight {
  mode: 'READ_ONLY'
  noSubmission: true
  browserConnected: boolean
  checkedAt: number | null
  receivedAt: number | null
  marketUrl: string | null
  pagePeriodStart: number | null
  navigation: 'UNKNOWN' | 'CURRENT' | 'ENDED' | 'MISMATCH'
  ticketStatus: 'UNKNOWN' | 'PASS' | 'FAIL'
  amountUsd: number | null
  selectedSide: 'Up' | 'Down' | null
  buyButtonEnabled: boolean
  signalFresh: boolean
  signalSide: 'Up' | 'Down' | null
  sideMatches: boolean
  upQuoteCents: number | null
  downQuoteCents: number | null
  preferredSide: 'Up' | 'Down' | null
  selectionSource: 'HIGHER_BUTTON_PRICE' | null
  result: 'WAITING_BROWSER' | 'BLOCKED' | 'READ_ONLY_READY'
  reasons: string[]
  lastPassed: {
    periodStart: number
    checkedAt: number
    marketUrl: string
    signalSide: 'Up' | 'Down' | null
    amountUsd: 1
    noSubmission: true
    schemaVersion?: 2 | null
    selectionSource?: 'HIGHER_BUTTON_PRICE' | null
    upQuoteCents?: number | null
    downQuoteCents?: number | null
    preferredSide?: 'Up' | 'Down' | null
  } | null
}

export type FutureBtc5mStrategy = 'btc15m_counter_1h' | 'btc15m_plus_4h' | 'btc4h_high_confidence' | 'btc5m_favorite'

// The weekend 4h leg of the combined strategy: this round's decision and latest checkpoint evaluation.
export interface FutureBtc5mFourHour {
  periodStart: number
  weekend: boolean
  decision: { checkpointAt: number, side: 'Up' | 'Down' } | null
  lastEvaluation: {
    checkpointAt: number
    minute: number
    side: 'Up' | 'Down' | null
    pUp: number
    upAskCents: number | null
    downAskCents: number | null
    decision: 'PREPARE' | 'SKIP'
    reason: string | null
  } | null
}

export interface FutureBtc5mBridgeStatus {
  bridgeId: 'future-btc5m'
  online: boolean
  requestedEnabled: boolean
  effectiveEnabled: false
  amountUsd: 1
  series: '5m' | '15m' | '4h'
  strategy?: FutureBtc5mStrategy
  strategySeries?: Array<'5m' | '15m' | '4h'>
  fourHour?: FutureBtc5mFourHour | null
  mode: 'DISABLED' | 'BLOCKED'
  serverTime: number
  periodStart: number | null
  feedStatus: string
  reason: string | null
  blockReasons: string[]
  executorReady: false
  preflight?: FutureBtc5mPreflight | null
  preparation: FutureBtc5mPreparation
  paperRegime?: FutureBtc5mPaperRegime | null
  signal: {
    slug: string
    side: 'Up' | 'Down' | null
    period_start: number
    period_end: number
    price_observed_at: number
    price_source: string
    open_price_source: string
    twap_lookback_seconds: number
    open_price: number
    current_price: number
  } | null
  orderCounts: {
    total: number
    pending: number
    submitted: number
    filled: number
    failed: number
    skipped: number
  }
}

export type FutureBtc5mPreparationState = 'DISABLED' | 'WAITING_SIGNAL' | 'WAITING_BROWSER' | 'PENDING' | 'CLAIMED' |
  'READY' | 'FAILED' | 'EXPIRED' | 'REVOKED' | 'RECEIPT_UNKNOWN' | 'BLOCKED'

interface FutureBtc5mPreparationBase {
  id: string
  slug: string
  periodStart: number
  periodEnd: number
  side: 'Up' | 'Down'
  amountUsd: 1
  createdAt: number
  expiresAt: number
  priceObservedAt: number
  openPrice: number
  currentPrice: number
  priceSource: 'binance_spot'
  openPriceSource: 'polymarket_crypto_price_fiveminute_twap60_openPrice'
  twapLookbackSeconds: 60
  mode: 'PREPARE_ONLY'
  noSubmission: true
  operatorAuthorized: true
  authorizationSource: 'USER_REQUEST'
  claimToken: string | null
}

export type FutureBtc5mPreparationIntent = FutureBtc5mPreparationBase & (
  { schemaVersion: 1; upQuoteCents?: null; downQuoteCents?: null; quoteObservedAt?: null; selectionSource?: null } |
  { schemaVersion: 2; upQuoteCents: number; downQuoteCents: number; quoteObservedAt: number; selectionSource: 'HIGHER_BUTTON_PRICE' }
)

export type FutureBtc5mPreparationRecord = FutureBtc5mPreparationIntent & {
  state: 'PENDING' | 'CLAIMED' | 'READY' | 'FAILED' | 'EXPIRED' | 'REVOKED'
  updatedAt: number
  claimedAt: number | null
  reason: string | null
  receipt: {
    checkedAt: number
    marketUrl: string
    amountUsd: number | null
    selectedSide: 'Up' | 'Down' | null
  } | null
}

export interface FutureBtc5mPreparation {
  mode: 'PREPARE_ONLY'
  noSubmission: true
  operatorAuthorized: true
  authorizationSource: 'USER_REQUEST'
  enabled: boolean
  state: FutureBtc5mPreparationState
  intent: FutureBtc5mPreparationIntent | null
  lastAttempt: FutureBtc5mPreparationRecord | null
  reasons: string[]
  strategy?: FutureBtc5mStrategy
  series?: '5m' | '15m' | '4h'
}

export interface FutureBtc5mOrder {
  id: string
  bridgeId: string
  slug: string
  periodStart: number
  periodEnd: number
  side: 'Up' | 'Down'
  amountUsd: 1
  status: FutureBtc5mOrderStatus
  reason: string | null
  createdAt: number
  updatedAt: number
  submittedAt: number | null
  filledAt: number | null
  platformOrderId: string | null
  filledQuantity: number | null
  avgFilledPrice: number | null
  feeUsd: number | null
  events: Array<{ stage: string; at: number; reason: string | null }>
}

export interface FutureBtc5mOrderListRequest {
  page: number
  size: number
  status?: FutureBtc5mOrderStatus
}

export interface FutureBtc5mOrderListResponse {
  list: FutureBtc5mOrder[]
  total: number
  page: number
  size: number
}

// Full paginated ledger rows of the paper regime shadow (see FutureBtc5mPaperRegime).
export interface FutureBtc5mPaperListRequest {
  page: number
  size: number
}

export interface FutureBtc5mPaperListEntry {
  schemaVersion: number
  rule: string
  periodStart: number
  side: 'Up' | 'Down'
  priceCents: number
  trend60Bp: number
  volatilityBp: number
  g1Eligible: boolean
  g2Eligible?: boolean | null
  state: 'PENDING' | 'RESOLVED'
  createdAt: number
  outcome: 'Up' | 'Down' | 'Flat' | null
  win: boolean | null
  roi: number | null
  binanceOpen: number | null
  binanceClose: number | null
  resolvedAt: number | null
}

export interface FutureBtc5mPaperListResponse {
  list: FutureBtc5mPaperListEntry[]
  total: number
  page: number
  size: number
}
