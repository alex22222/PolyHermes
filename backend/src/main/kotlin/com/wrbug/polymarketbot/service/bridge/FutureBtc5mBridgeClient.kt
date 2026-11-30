package com.wrbug.polymarketbot.service.bridge

import com.google.gson.Gson
import com.google.gson.JsonArray
import com.google.gson.JsonElement
import com.google.gson.JsonObject
import com.google.gson.JsonParser
import com.wrbug.polymarketbot.dto.FutureBtc5mBridgeStatus
import com.wrbug.polymarketbot.dto.FutureBtc5mOrder
import com.wrbug.polymarketbot.dto.FutureBtc5mOrderListRequest
import com.wrbug.polymarketbot.dto.FutureBtc5mOrderListResponse
import com.wrbug.polymarketbot.dto.FutureBtc5mPaperListRequest
import com.wrbug.polymarketbot.dto.FutureBtc5mPaperListResponse
import com.wrbug.polymarketbot.dto.FutureBtc5mWalletEnvelope
import com.wrbug.polymarketbot.dto.FutureBtc5mWalletSnapshot
import org.springframework.beans.factory.annotation.Value
import org.springframework.stereotype.Component
import java.net.URI
import java.net.ConnectException
import java.net.URLEncoder
import java.net.http.HttpClient
import java.net.http.HttpRequest
import java.net.http.HttpResponse
import java.net.http.HttpTimeoutException
import java.nio.charset.StandardCharsets
import java.time.Duration

class FutureBtc5mConnectionException(reason: String, cause: Throwable? = null) : IllegalStateException("Future Bridge connection unavailable", cause) {
    val reason = reason.takeIf { it in HINTS } ?: "UNKNOWN"
    val userMessage: String
        get() = HINTS[reason]?.let { "$it。当前状态或操作结果未确认，恢复后自动刷新。" }
            ?: "Future Bridge 未连接或操作未获确认，请检查同机桥服务"

    companion object {
        private val HINTS = mapOf(
            "RELAY_UNAVAILABLE" to "VPS 转发服务未连接，请检查 relay 服务",
            "REQUEST_TIMEOUT" to "Future 连接请求超时，请检查转发服务与网络",
            "TUNNEL_SOCKET_MISSING" to "SSH 隧道尚未建立，请检查 Mac 隧道服务",
            "TUNNEL_SOCKET_REFUSED" to "SSH 隧道已失效，请检查 Mac 隧道服务的恢复日志",
            "TUNNEL_ACCESS_DENIED" to "私有隧道权限异常，请检查转发服务与 socket 权限",
            "UPSTREAM_TIMEOUT" to "等待本机助手响应超时，请检查助手与 SSH 网络连接",
            "UPSTREAM_DISCONNECTED" to "上游连接中断，请检查本机助手是否运行以及 SSH 转发是否正常",
            "UPSTREAM_INVALID_RESPONSE" to "上游响应不完整或无效，请检查本机助手与转发连接",
            "TUNNEL_CONNECTION_FAILED" to "私有连接失败，请检查助手与 SSH 隧道"
        )

        fun fromRelayResponse(body: String): FutureBtc5mConnectionException {
            val reason = runCatching {
                val payload = JsonParser.parseString(body).asJsonObject
                if (payload.keySet() != setOf("error", "reason") ||
                    !payload.get("error").isJsonPrimitive || !payload.get("error").asJsonPrimitive.isString ||
                    payload.get("error").asString != "FUTURE_TUNNEL_UNAVAILABLE" ||
                    !payload.get("reason").isJsonPrimitive || !payload.get("reason").asJsonPrimitive.isString) "UNKNOWN"
                else payload.get("reason").asString
            }.getOrDefault("UNKNOWN")
            return FutureBtc5mConnectionException(reason)
        }
    }
}

/** Connect only to the configured Future bridge; never forward browser tokens or caller URLs. */
@Component
class FutureBtc5mBridgeClient(
    @Value("\${future.bridge.url:http://127.0.0.1:8766}") private val bridgeUrl: String
) {
    private val gson = Gson()
    private val httpClient = HttpClient.newBuilder()
        .version(HttpClient.Version.HTTP_1_1)
        .connectTimeout(Duration.ofSeconds(2))
        .followRedirects(HttpClient.Redirect.NEVER)
        .build()

    fun status(): FutureBtc5mBridgeStatus = request("/bridge/status", FutureBtc5mBridgeStatus::class.java) {
        validateStatus(it)
    }

    fun wallet(): FutureBtc5mWalletSnapshot? = request("/bridge/status", FutureBtc5mWalletEnvelope::class.java) { status ->
        check(string(status, "bridgeId") == "future-btc5m") { "Future 钱包来源无效" }
        if (status.has("wallet") && !status.get("wallet").isJsonNull) {
            val value = objectValue(status.get("wallet"))
            check(Regex("0x[0-9a-f]{40}").matches(string(value, "walletAddress")) &&
                string(value, "source") == "FUTURE_PAGE" && marketUrlStart(string(value, "marketUrl")) != null) {
                "Future 钱包来源或地址无效"
            }
            val now = number(status, "serverTime")
            val observed = number(value, "observedAt")
            val received = number(value, "receivedAt")
            check(observed >= 0 && received >= 0 && observed <= received + 3 && received <= now && observed <= now + 3 &&
                (!boolean(value, "fresh") || now - observed in 0.0..15.0 && now - received in 0.0..15.0)) {
                "Future 钱包快照时间无效"
            }
            if (!field(value, "cashUsd").isJsonNull) check(boolean(value, "fresh") && number(value, "cashUsd") >= 0) {
                "Future 钱包现金无效或已过期"
            }
        }
    }.wallet

    fun control(enabled: Boolean): FutureBtc5mBridgeStatus = request(
        "/bridge/control", FutureBtc5mBridgeStatus::class.java, gson.toJson(mapOf("enabled" to enabled))
    ) {
        validateStatus(it)
        check(boolean(it, "requestedEnabled") == enabled) { "Future Bridge 未确认请求的开关状态" }
    }

    fun strategy(strategy: String): FutureBtc5mBridgeStatus {
        require(strategy in STRATEGIES) { "未知的 Future 策略" }
        return request("/bridge/control", FutureBtc5mBridgeStatus::class.java, gson.toJson(mapOf("strategy" to strategy))) {
            validateStatus(it)
            check(string(it, "strategy") == strategy) { "Future Bridge 未确认请求的策略" }
        }
    }

    fun orders(request: FutureBtc5mOrderListRequest): FutureBtc5mOrderListResponse {
        require(request.page >= 1 && request.size in 1..100) { "page 必须大于0，size 必须在1-100之间" }
        require(request.status == null || request.status in ORDER_STATUSES) { "订单状态无效" }
        val filter = request.status?.let { "&status=${encode(it)}" } ?: ""
        return request("/bridge/orders?page=${request.page}&size=${request.size}$filter", FutureBtc5mOrderListResponse::class.java) {
            check(integer(it, "page") == request.page.toLong() && integer(it, "size") == request.size.toLong()) {
                "Future Bridge 返回的分页不匹配"
            }
            val total = integer(it, "total")
            check(total in 0..Int.MAX_VALUE.toLong()) { "Future Bridge 返回的订单总数无效" }
            val list = array(it, "list")
            val offset = (request.page.toLong() - 1) * request.size
            check(list.size() == (total - offset).coerceIn(0, request.size.toLong()).toInt()) {
                "Future Bridge 返回的订单数量不匹配"
            }
            val ids = mutableSetOf<String>()
            list.forEach { element ->
                val order = objectValue(element)
                validateOrder(order)
                check(ids.add(string(order, "id"))) { "Future Bridge 返回重复订单" }
                check(request.status == null || string(order, "status") == request.status) { "Future Bridge 返回的订单状态不匹配" }
            }
        }
    }

    fun detail(id: String): FutureBtc5mOrder {
        require(Regex("future-btc5m:[0-9]{1,15}").matches(id)) { "订单ID无效" }
        return request("/bridge/orders/${encode(id)}", FutureBtc5mOrder::class.java) {
            validateOrder(it)
            check(string(it, "id") == id) { "Future Bridge 返回的订单ID不匹配" }
        }
    }

    fun paper(request: FutureBtc5mPaperListRequest): FutureBtc5mPaperListResponse {
        require(request.page >= 1 && request.size in 1..100) { "page 必须大于0，size 必须在1-100之间" }
        return request("/bridge/paper?page=${request.page}&size=${request.size}", FutureBtc5mPaperListResponse::class.java) {
            check(integer(it, "page") == request.page.toLong() && integer(it, "size") == request.size.toLong()) {
                "Future Bridge 返回的分页不匹配"
            }
            val total = integer(it, "total")
            check(total in 0..Int.MAX_VALUE.toLong()) { "Future Bridge 返回的纸上记录总数无效" }
            val list = array(it, "list")
            val offset = (request.page.toLong() - 1) * request.size
            check(list.size() == (total - offset).coerceIn(0, request.size.toLong()).toInt()) {
                "Future Bridge 返回的纸上记录数量不匹配"
            }
            var previous = Long.MAX_VALUE
            list.forEach { element ->
                val trade = objectValue(element)
                validatePaperEntry(trade)
                val start = integer(trade, "periodStart")
                check(start < previous) { "Future Bridge 返回重复或乱序的纸上记录" }
                previous = start
            }
        }
    }

    private fun <T> request(path: String, responseType: Class<T>, body: String? = null, validate: (JsonObject) -> Unit): T {
        val base = try {
            URI.create(bridgeUrl)
        } catch (error: IllegalArgumentException) {
            throw IllegalStateException("Future Bridge 地址配置无效", error)
        }
        check(base.scheme in setOf("http", "https") && !base.host.isNullOrBlank() &&
            base.userInfo == null && base.query == null && base.fragment == null &&
            base.path in listOf("", "/") && (base.port == -1 || base.port in 1..65535)) { "future.bridge.url 必须是独立桥的基础地址" }
        val builder = HttpRequest.newBuilder(URI.create(bridgeUrl.trimEnd('/') + path))
            .header("Accept", "application/json")
            .timeout(Duration.ofSeconds(4))
        if (body == null) builder.GET() else builder
            .header("Content-Type", "application/json")
            .header("X-PolyHermes-Future-Control", "1")
            .POST(HttpRequest.BodyPublishers.ofString(body))
        val response = try {
            httpClient.send(builder.build(), HttpResponse.BodyHandlers.ofString())
        } catch (error: InterruptedException) {
            Thread.currentThread().interrupt()
            throw IllegalStateException("Future Bridge 请求被中断，未确认操作成功", error)
        } catch (error: HttpTimeoutException) {
            throw FutureBtc5mConnectionException("REQUEST_TIMEOUT", error)
        } catch (error: ConnectException) {
            throw FutureBtc5mConnectionException("RELAY_UNAVAILABLE", error)
        } catch (error: Exception) {
            throw IllegalStateException("Future Bridge 请求失败，未确认操作成功", error)
        }
        if (response.statusCode() == 404) throw NoSuchElementException("Future 订单不存在或控制接口尚未加载")
        if (response.statusCode() == 503) throw FutureBtc5mConnectionException.fromRelayResponse(response.body())
        check(response.statusCode() in 200..299) { "Future Bridge 返回 ${response.statusCode()}，未确认操作成功" }
        val payload = try {
            objectValue(JsonParser.parseString(response.body()))
        } catch (error: Exception) {
            throw IllegalStateException("Future Bridge 返回无效响应，未确认操作成功", error)
        }
        validate(payload)
        return try {
            gson.fromJson(payload, responseType)
                ?: throw IllegalStateException("Future Bridge 返回空响应，未确认操作成功")
        } catch (error: Exception) {
            throw IllegalStateException("Future Bridge 返回无效响应，未确认操作成功", error)
        }
    }

    private fun validateStatus(status: JsonObject) {
        check(string(status, "bridgeId") == "future-btc5m" && string(status, "series") in SERIES && integer(status, "amountUsd") == 1L) {
            "Future Bridge 身份或固定金额无效"
        }
        val series = activeSeries(status)
        if (status.has("strategy")) check(STRATEGIES[string(status, "strategy")]?.contains(string(status, "series")) == true) {
            "Future Bridge 策略与轮次周期不一致"
        }
        if (status.has("fourHour") && !status.get("fourHour").isJsonNull) check(status.get("fourHour").isJsonObject) {
            "Future Bridge 4 小时策略状态无效"
        }
        val requested = boolean(status, "requestedEnabled")
        check(boolean(status, "online") && !boolean(status, "effectiveEnabled") && !boolean(status, "executorReady")) {
            "当前 Future Bridge 没有交易执行器，不能返回交易就绪状态"
        }
        check(string(status, "mode") == if (requested) "BLOCKED" else "DISABLED") { "Future Bridge 开关和模式不一致" }
        val serverTime = number(status, "serverTime")
        check(serverTime >= 0) { "Future Bridge 服务器时间无效" }
        val period = field(status, "periodStart")
        val start = if (period.isJsonNull) null else integer(status, "periodStart")
        check(start == null || start >= 0 && start % series.period == 0L) { "Future Bridge 轮次无效" }
        string(status, "feedStatus")
        nullableString(status, "reason")
        val reasons = array(status, "blockReasons")
        reasons.forEach { check(it.isJsonPrimitive && it.asJsonPrimitive.isString && it.asString.isNotBlank()) { "Future Bridge 拦截原因无效" } }
        check(reasons.any { it.asString == "EXECUTOR_NOT_CONNECTED" }) { "Future Bridge 缺少执行器阻断事实" }
        val counts = objectValue(field(status, "orderCounts"))
        val values = listOf("total", "pending", "submitted", "filled", "failed", "skipped").associateWith { key ->
            integer(counts, key).also { check(it in 0..Int.MAX_VALUE.toLong()) { "Future Bridge 订单统计无效" } }
        }
        check(values["total"] == values["skipped"] && listOf("pending", "submitted", "filled", "failed").all { values[it] == 0L }) {
            "当前 Future Bridge 只能返回已跳过的订单事实"
        }
        val signalValue = field(status, "signal")
        if (!signalValue.isJsonNull) {
            val signal = objectValue(signalValue)
            val signalStart = integer(signal, "period_start")
            check(start == signalStart && string(signal, "slug") == series.slug + signalStart) { "Future Bridge 信号轮次不匹配" }
            val observed = number(signal, "price_observed_at")
            val opening = number(signal, "open_price")
            val current = number(signal, "current_price")
            check(observed >= 0 && observed <= serverTime && opening > 0 && current > 0) { "Future Bridge 信号价格或时间无效" }
            val side = nullableString(signal, "side")
            val expected = if (current > opening) "Up" else if (current < opening) "Down" else null
            check(side == expected) { "Future Bridge 信号方向和价格不一致" }
            if (signal.has("period_end")) check(integer(signal, "period_end") == signalStart + series.period) { "Future Bridge 信号结束时间无效" }
            if (signal.has("price_source")) check(string(signal, "price_source") in PRICE_SOURCES) { "Future Bridge 信号来源无效" }
            if (signal.has("open_price_source")) check(string(signal, "open_price_source") == series.openPriceSource) { "Future Bridge 开盘价来源无效" }
            if (signal.has("twap_lookback_seconds")) check(integer(signal, "twap_lookback_seconds") == 60L) { "Future Bridge TWAP时长无效" }
        }
        if (status.has("preflight") && !status.get("preflight").isJsonNull) validatePreflight(objectValue(status.get("preflight")), status)
        validatePreparation(objectValue(field(status, "preparation")), status)
        if (status.has("paperRegime") && !status.get("paperRegime").isJsonNull) {
            validatePaperRegime(objectValue(status.get("paperRegime")))
        }
    }

    private fun validatePaperRegime(paper: JsonObject) {
        check(string(paper, "rule") == PAPER_REGIME_RULE && number(paper, "minTrend60Bp") == 15.0 &&
            string(paper, "resolutionSource") == "binance_15m_estimate") { "Future Bridge 纸上 regime 规则无效" }
        fun stats(key: String): Triple<Long, Long, Long> {
            val value = objectValue(field(paper, key))
            val trades = integer(value, "trades")
            val settled = integer(value, "settled")
            val wins = integer(value, "wins")
            check(trades in 0..1000000 && settled in 0..trades && wins in 0..settled &&
                number(value, "totalUsd").let { it >= -1e6 && it <= 1e6 }) { "Future Bridge 纸上 regime 统计无效" }
            val winRate = field(value, "winRate")
            if (!winRate.isJsonNull) check(number(value, "winRate") in 0.0..1.0) { "Future Bridge 纸上 regime 胜率无效" }
            val roi = field(value, "roiPerDollar")
            if (!roi.isJsonNull) check(number(value, "roiPerDollar").let { it >= -1.0 && it <= 100.0 }) {
                "Future Bridge 纸上 regime 收益率无效"
            }
            return Triple(trades, settled, wins)
        }
        val (baseTrades, baseSettled, _) = stats("baseline")
        val (filteredTrades, _, _) = stats("filtered")
        check(filteredTrades <= baseTrades) { "Future Bridge 纸上 regime 过滤统计超出基线" }
        if (paper.has("ruleG2") && !paper.get("ruleG2").isJsonNull) {
            check(string(paper, "ruleG2") == PAPER_REGIME_RULE_G2) { "Future Bridge 纸上 regime G2 规则无效" }
            val (filteredG2Trades, _, _) = stats("filteredG2")
            check(filteredG2Trades <= baseTrades) { "Future Bridge 纸上 regime G2 过滤统计超出基线" }
        } else {
            check(!paper.has("filteredG2") || paper.get("filteredG2").isJsonNull) { "Future Bridge 纸上 regime G2 统计缺规则" }
        }
        val recent = array(paper, "recent")
        check(recent.size() <= 10) { "Future Bridge 纸上 regime 最近记录过多" }
        var previous = Long.MAX_VALUE
        var settledSeen = 0L
        recent.forEach { element ->
            val trade = objectValue(element)
            val start = integer(trade, "periodStart")
            check(start >= 0 && start % 900 == 0L && start <= previous) { "Future Bridge 纸上 regime 轮次无效" }
            previous = start
            check(string(trade, "side") in setOf("Up", "Down")) { "Future Bridge 纸上 regime 方向无效" }
            check(number(trade, "priceCents") in 1.0..99.0) { "Future Bridge 纸上 regime 价格无效" }
            boolean(trade, "g1Eligible")
            if (trade.has("g2Eligible") && !trade.get("g2Eligible").isJsonNull) {
                val trend = number(trade, "trend60Bp")
                check(boolean(trade, "g2Eligible") == (kotlin.math.abs(trend) < 5.0 || kotlin.math.abs(trend) >= 15.0)) {
                    "Future Bridge 纸上 regime G2 判定无效"
                }
            }
            val win = field(trade, "win")
            if (!win.isJsonNull) {
                settledSeen++
                val won = win.asBoolean
                check(number(trade, "roi") == (if (won) (100 - number(trade, "priceCents")) / number(trade, "priceCents") else -1.0)) {
                    "Future Bridge 纸上 regime 盈亏不一致"
                }
            }
        }
        check(settledSeen <= baseSettled) { "Future Bridge 纸上 regime 最近记录与统计不一致" }
    }

    // One ledger row of scripts/future_btc5m_paper_regime.py: schemaVersion 1, PENDING rows carry
    // no resolution fields; RESOLVED rows resolve win/roi from the Binance 15m kline estimate.
    private fun validatePaperEntry(trade: JsonObject) {
        check(integer(trade, "schemaVersion") == 1L && string(trade, "rule") == PAPER_REGIME_RULE) {
            "Future Bridge 纸上记录版本或规则无效"
        }
        val start = integer(trade, "periodStart")
        check(start >= 0 && start % 900 == 0L) { "Future Bridge 纸上记录轮次无效" }
        val side = string(trade, "side")
        check(side in setOf("Up", "Down")) { "Future Bridge 纸上记录方向无效" }
        val price = number(trade, "priceCents")
        check(price in 1.0..99.0) { "Future Bridge 纸上记录价格无效" }
        val trend = number(trade, "trend60Bp")
        check(number(trade, "volatilityBp") >= 0) { "Future Bridge 纸上记录波动率无效" }
        check(boolean(trade, "g1Eligible") == (kotlin.math.abs(trend) >= 15.0)) { "Future Bridge 纸上记录 G1 判定无效" }
        if (trade.has("g2Eligible") && !trade.get("g2Eligible").isJsonNull) {
            check(boolean(trade, "g2Eligible") == (kotlin.math.abs(trend) < 5.0 || kotlin.math.abs(trend) >= 15.0)) {
                "Future Bridge 纸上记录 G2 判定无效"
            }
        }
        check(number(trade, "createdAt") >= 0) { "Future Bridge 纸上记录创建时间无效" }
        val outcome = nullableString(trade, "outcome")
        val win = field(trade, "win")
        val roi = field(trade, "roi")
        val binanceOpen = field(trade, "binanceOpen")
        val binanceClose = field(trade, "binanceClose")
        val resolvedAt = field(trade, "resolvedAt")
        when (string(trade, "state")) {
            "PENDING" -> check(outcome == null && win.isJsonNull && roi.isJsonNull &&
                binanceOpen.isJsonNull && binanceClose.isJsonNull && resolvedAt.isJsonNull) {
                "Future Bridge 未结算纸上记录不能携带结算字段"
            }
            "RESOLVED" -> {
                check(outcome in setOf("Up", "Down", "Flat") && number(trade, "binanceOpen") > 0 &&
                    number(trade, "binanceClose") > 0 && number(trade, "resolvedAt") >= number(trade, "createdAt")) {
                    "Future Bridge 已结算纸上记录缺少结算事实"
                }
                val expectedWin = if (outcome == "Flat") null else outcome == side
                check((if (expectedWin == null) win.isJsonNull else !win.isJsonNull && win.asBoolean == expectedWin)) {
                    "Future Bridge 纸上记录胜负与结果不一致"
                }
                val expectedRoi = if (expectedWin == null) 0.0 else if (expectedWin) (100 - price) / price else -1.0
                check(!roi.isJsonNull && number(trade, "roi") == expectedRoi) { "Future Bridge 纸上记录盈亏不一致" }
            }
            else -> throw IllegalStateException("Future Bridge 纸上记录状态无效")
        }
    }

    private fun validatePreparation(preparation: JsonObject, status: JsonObject) {
        validatePreparationScope(preparation)
        val enabled = boolean(preparation, "enabled")
        check(enabled == boolean(status, "requestedEnabled")) { "Future 票据准备开关未获确认" }
        val state = string(preparation, "state")
        check(state in PREPARATION_STATES && (enabled || state in setOf("DISABLED", "BLOCKED")) && (state != "DISABLED" || !enabled)) {
            "Future 票据准备状态和开关不一致"
        }
        array(preparation, "reasons").forEach {
            check(it.isJsonPrimitive && it.asJsonPrimitive.isString && it.asString in PREPARATION_REASONS) { "Future 票据准备原因无效" }
        }
        if (state in setOf("PENDING", "CLAIMED", "READY")) check(array(preparation, "reasons").isEmpty) {
            "Future 活动准备状态仍存在阻断原因"
        }
        val serverTime = number(status, "serverTime")
        val intentValue = field(preparation, "intent")
        val historyValue = field(preparation, "lastAttempt")
        val record = if (historyValue.isJsonNull) null else objectValue(historyValue).also { validatePreparationRecord(it, serverTime) }
        if (state in setOf("PENDING", "CLAIMED")) {
            val intent = objectValue(intentValue)
            validatePreparationIntent(intent, serverTime)
            check(integer(intent, "schemaVersion") == 2L && intent.keySet() == PREPARATION_V2_INTENT_FIELDS && record != null && string(record, "state") == state &&
                PREPARATION_V2_INTENT_FIELDS.all { intent.get(it) == record.get(it) } &&
                integer(intent, "periodStart") == integer(status, "periodStart") && string(status, "feedStatus") == "CURRENT" &&
                serverTime < number(intent, "expiresAt") && serverTime - number(intent, "priceObservedAt") in 0.0..5.0) {
                "Future 当前准备意图缺少新鲜的本轮信号或对应记录"
            }
            validateCurrentPreparation(record, status)
        } else check(intentValue.isJsonNull) { "Future 当前状态不允许暴露可写票据意图" }
        when (state) {
            "READY" -> {
                check(record != null && string(record, "state") == "READY") { "Future 准备成功缺少对应操作报告" }
                validateCurrentPreparation(record, status)
            }
            "FAILED", "REVOKED" -> check(record != null && string(record, "state") == state) { "Future 准备结果缺少对应操作报告" }
            "EXPIRED" -> check(record != null && serverTime >= number(record, "expiresAt") &&
                string(record, "state") in setOf("PENDING", "READY", "EXPIRED") &&
                (string(record, "state") != "EXPIRED" || nullableString(record, "reason") == "INTENT_EXPIRED")) {
                "Future 过期视图缺少已到期的准备记录"
            }
            "RECEIPT_UNKNOWN" -> check(record != null && serverTime >= number(record, "expiresAt") &&
                (string(record, "state") == "CLAIMED" || string(record, "state") == "EXPIRED" &&
                    nullableString(record, "reason") == "PREPARATION_RECEIPT_UNKNOWN")) { "Future 未知结果缺少已到期的领取事实" }
        }
    }

    private fun validateCurrentPreparation(record: JsonObject, status: JsonObject) {
        val now = number(status, "serverTime")
        val start = integer(record, "periodStart")
        val signal = objectValue(field(status, "signal"))
        val series = activeSeries(status)
        val window = series.window(start, number(record, "createdAt"))
        check(preparationSeries(record) == series && integer(status, "periodStart") == start && string(status, "feedStatus") == "CURRENT" &&
            integer(record, "schemaVersion") == 2L && window != null && now >= window.first && now < number(record, "expiresAt") &&
            preparationSamplesFresh(record, now) &&
            integer(signal, "period_start") == start && integer(signal, "period_end") == start + series.period &&
            now - number(signal, "price_observed_at") in 0.0..5.0 &&
            string(signal, "price_source") in PRICE_SOURCES && string(signal, "open_price_source") == series.openPriceSource &&
            integer(signal, "twap_lookback_seconds") == 60L) { "Future 当前准备状态与新鲜的原信号不一致" }
        val preflight = objectValue(field(status, "preflight"))
        check(boolean(preflight, "browserConnected") && string(preflight, "navigation") == "CURRENT" &&
            string(preflight, "ticketStatus") == "PASS" && integer(preflight, "pagePeriodStart") == start &&
            now - number(preflight, "receivedAt") in 0.0..5.0 && kotlin.math.abs(now - number(preflight, "checkedAt")) <= 5 &&
            string(preflight, "selectionSource") == "HIGHER_BUTTON_PRICE" &&
            higherButtonSide(preflight) == string(record, "side") && nullableString(preflight, "preferredSide") == string(record, "side") &&
            array(preflight, "reasons").none { it.asString.startsWith("PREFLIGHT_LEDGER_") }) {
            "Future 当前准备状态缺少同轮新鲜的浏览器报告"
        }
        if (string(record, "state") == "READY") check(string(preflight, "result") == "READ_ONLY_READY" &&
            number(preflight, "receivedAt") >= number(record, "claimedAt") &&
            number(preflight, "amountUsd") == 1.0 &&
            nullableString(preflight, "selectedSide") == string(record, "side") && boolean(preflight, "buyButtonEnabled")) {
            "Future 当前票据已改变，不能声明准备就绪"
        }
    }

    private fun validatePreparationScope(value: JsonObject) {
        check(string(value, "mode") == "PREPARE_ONLY" && boolean(value, "noSubmission") &&
            boolean(value, "operatorAuthorized") && string(value, "authorizationSource") == "USER_REQUEST") {
            "Future 票据准备只能采用用户授权的准备模式，不能提交买入"
        }
    }

    private fun validatePreparationIntent(intent: JsonObject, serverTime: Double) {
        validatePreparationScope(intent)
        val start = integer(intent, "periodStart")
        val version = integer(intent, "schemaVersion")
        // The intent's own id names its series; a historical 5m record may follow a switch to 15m.
        val series = preparationSeries(intent)
        check(version in 1L..2L && (version == 2L || series == SERIES.getValue("5m")) && start >= 0 && start % series.period == 0L &&
            integer(intent, "periodEnd") == start + series.period &&
            string(intent, "slug") == series.slug + start && integer(intent, "amountUsd") == 1L) {
            "Future 准备意图的市场或固定金额无效"
        }
        val created = number(intent, "createdAt")
        val observed = number(intent, "priceObservedAt")
        val window = series.window(start, created)
        check(window != null && created >= window.first && created < window.second && created <= serverTime &&
            number(intent, "expiresAt") == window.second && observed >= 0 && created - observed in 0.0..5.0) {
            "Future 准备意图的信号采样或入场窗口无效"
        }
        val opening = number(intent, "openPrice")
        val current = number(intent, "currentPrice")
        check(opening > 0 && current > 0) { "Future 准备参考价格无效" }
        if (version == 1L) check(current != opening &&
            string(intent, "side") == if (current > opening) "Up" else "Down") { "Future 历史准备方向和采样价格不一致" }
        else check(string(intent, "selectionSource") == "HIGHER_BUTTON_PRICE" && higherButtonSide(intent) != null &&
            string(intent, "side") == higherButtonSide(intent) && number(intent, "quoteObservedAt") >= 0 &&
            preparationSamplesFresh(intent, created)) { "Future 准备方向或原按钮报价快照无效" }
        check(string(intent, "priceSource") in PRICE_SOURCES && string(intent, "openPriceSource") == series.openPriceSource &&
            integer(intent, "twapLookbackSeconds") == 60L) { "Future 准备意图的价格来源无效" }
        val token = nullableString(intent, "claimToken")
        check(token == null || Regex("[0-9a-f]{32}").matches(token)) { "Future 准备意图的领取凭证无效" }
    }

    private fun validatePreparationRecord(record: JsonObject, serverTime: Double) {
        validatePreparationIntent(record, serverTime)
        check(record.keySet() == (if (integer(record, "schemaVersion") == 2L) PREPARATION_V2_INTENT_FIELDS else PREPARATION_INTENT_FIELDS) + setOf("state", "updatedAt", "claimedAt", "reason", "receipt")) {
            "Future 准备报告包含未知执行字段"
        }
        val state = string(record, "state")
        check(state in setOf("PENDING", "CLAIMED", "READY", "FAILED", "EXPIRED", "REVOKED")) { "Future 准备操作报告状态无效" }
        val created = number(record, "createdAt")
        val expires = number(record, "expiresAt")
        val updated = number(record, "updatedAt")
        val claimed = if (field(record, "claimedAt").isJsonNull) null else number(record, "claimedAt")
        val token = nullableString(record, "claimToken")
        val reason = nullableString(record, "reason")
        val receiptValue = field(record, "receipt")
        check(updated >= created && updated <= serverTime && (claimed == null) == (token == null) &&
            (claimed == null || claimed >= created && claimed < expires && updated >= claimed &&
                preparationSamplesFresh(record, claimed))) { "Future 准备报告时间或领取凭证不一致" }
        when (state) {
            "PENDING" -> check(claimed == null && receiptValue.isJsonNull && reason == null && updated == created)
            "CLAIMED" -> check(claimed != null && receiptValue.isJsonNull && reason == null && updated == claimed)
            "READY" -> check(claimed != null && !receiptValue.isJsonNull && reason == null && updated < expires &&
                preparationSamplesFresh(record, updated))
            "FAILED" -> check(claimed != null && !receiptValue.isJsonNull && reason in PREPARATION_FAILURE_REASONS)
            "EXPIRED" -> check(reason in setOf("INTENT_EXPIRED", "PREPARATION_RECEIPT_UNKNOWN") && updated >= expires &&
                (claimed != null || receiptValue.isJsonNull))
            "REVOKED" -> check(receiptValue.isJsonNull && reason in setOf("PREPARATION_REVOKED", "PROCESS_RESTARTED"))
        }
        if (!receiptValue.isJsonNull) {
            check(claimed != null) { "Future 准备报告缺少领取事实" }
            val receipt = objectValue(receiptValue)
            check(receipt.keySet() == setOf("checkedAt", "marketUrl", "amountUsd", "selectedSide")) { "Future 准备回执字段无效" }
            val checked = number(receipt, "checkedAt")
            check(checked >= 0 && kotlin.math.abs(checked - updated) <= 3 && checked >= claimed - 3 &&
                marketUrlRound(string(receipt, "marketUrl"))?.let { SERIES[it.first] to it.second } ==
                    preparationSeries(record) to integer(record, "periodStart")) { "Future 准备回执的市场或浏览器时间无效" }
            val amount = if (field(receipt, "amountUsd").isJsonNull) null else number(receipt, "amountUsd")
            val side = nullableString(receipt, "selectedSide")
            check((amount == null || amount >= 0) && side in setOf(null, "Up", "Down")) { "Future 准备回执金额或方向无效" }
            if (state == "READY") check(amount == 1.0 && side == string(record, "side") &&
                checked >= (preparationSeries(record).window(integer(record, "periodStart"), created)?.first ?: Double.MAX_VALUE) &&
                checked < expires) {
                "Future 票据准备成功缺少实际金额和方向核对"
            }
        }
    }

    private fun validatePreflight(preflight: JsonObject, status: JsonObject) {
        check(string(preflight, "mode") == "READ_ONLY" && boolean(preflight, "noSubmission")) { "Future 预检只能报告只读事实" }
        val serverTime = number(status, "serverTime")
        val connected = boolean(preflight, "browserConnected")
        val fresh = boolean(preflight, "signalFresh")
        val matching = boolean(preflight, "sideMatches")
        val enabled = boolean(preflight, "buyButtonEnabled")
        val checked = if (field(preflight, "checkedAt").isJsonNull) null else number(preflight, "checkedAt")
        val received = if (field(preflight, "receivedAt").isJsonNull) null else number(preflight, "receivedAt")
        val start = if (field(preflight, "pagePeriodStart").isJsonNull) null else integer(preflight, "pagePeriodStart")
        val url = nullableString(preflight, "marketUrl")
        val amount = if (field(preflight, "amountUsd").isJsonNull) null else number(preflight, "amountUsd")
        check(amount == null || amount >= 0) { "Future 预检金额无效" }
        val side = nullableString(preflight, "selectedSide")
        val signalSide = nullableString(preflight, "signalSide")
        val selectionSource = nullableString(preflight, "selectionSource")
        val preferredSide = nullableString(preflight, "preferredSide")
        val quoteSide = higherButtonSide(preflight)
        check(selectionSource in setOf(null, "HIGHER_BUTTON_PRICE") && preferredSide == quoteSide &&
            (selectionSource != null || field(preflight, "upQuoteCents").isJsonNull && field(preflight, "downQuoteCents").isJsonNull)) {
            "Future 预检按钮报价来源或方向无效"
        }
        check(side in setOf(null, "Up", "Down") && signalSide in setOf(null, "Up", "Down")) { "Future 预检方向无效" }
        val navigation = string(preflight, "navigation")
        val ticket = string(preflight, "ticketStatus")
        check(navigation in setOf("UNKNOWN", "CURRENT", "ENDED", "MISMATCH") && ticket in setOf("UNKNOWN", "PASS", "FAIL")) { "Future 预检页面状态无效" }
        if (start == null) {
            check(url == null && checked == null && received == null && !connected && navigation == "UNKNOWN" && ticket == "UNKNOWN") { "Future 预检浏览器事实缺失" }
        } else {
            check(url != null && marketUrlStart(url) == start && checked != null && received != null &&
                checked >= 0 && received >= 0 && received <= serverTime && kotlin.math.abs(checked - received) <= 3) { "Future 预检市场或时间无效" }
        }
        if (connected) check(checked != null && received != null && serverTime - received in 0.0..5.0 &&
            kotlin.math.abs(serverTime - checked) <= 5) { "Future 预检浏览器报告已过期" }
        check(!matching || connected && side != null && side == preferredSide) { "Future 预检方向匹配事实无效" }
        val result = string(preflight, "result")
        check(result in setOf("WAITING_BROWSER", "BLOCKED", "READ_ONLY_READY")) { "Future 预检结果无效" }
        val reasons = array(preflight, "reasons")
        reasons.forEach { check(it.isJsonPrimitive && it.asJsonPrimitive.isString && it.asString.isNotBlank()) { "Future 预检原因无效" } }
        if (result == "WAITING_BROWSER") check(!connected) { "Future 预检等待浏览器状态无效" }
        if (result == "READ_ONLY_READY") {
            check(connected && fresh && matching && selectionSource == "HIGHER_BUTTON_PRICE" && preferredSide != null && enabled && navigation == "CURRENT" && ticket == "PASS" && amount == 1.0 && reasons.isEmpty) { "Future 预检通过所需条件缺失" }
            val signal = objectValue(field(status, "signal"))
            val period = integer(signal, "period_start")
            val series = activeSeries(status)
            val window = series.window(period, serverTime)
            check(start == period && marketUrlRound(url!!)?.first == string(status, "series") &&
                integer(status, "periodStart") == period && string(status, "feedStatus") == "CURRENT" && window != null &&
                serverTime >= window.first && serverTime < window.second && checked != null &&
                checked >= window.first && checked < window.second &&
                serverTime - number(signal, "price_observed_at") in 0.0..5.0 && nullableString(signal, "side") == signalSide &&
                integer(signal, "period_end") == period + series.period && string(signal, "price_source") in PRICE_SOURCES &&
                string(signal, "open_price_source") == series.openPriceSource && integer(signal, "twap_lookback_seconds") == 60L) { "Future 预检通过与实时信号不一致" }
        } else check(reasons.size() > 0) { "Future 预检阻断原因缺失" }
        val history = field(preflight, "lastPassed")
        if (!history.isJsonNull) {
            val passed = objectValue(history)
            val period = integer(passed, "periodStart")
            val at = number(passed, "checkedAt")
            val passedWindow = marketUrlRound(string(passed, "marketUrl"))?.first?.let { SERIES[it] }?.window(period, at)
            check(passedWindow != null && marketUrlStart(string(passed, "marketUrl")) == period &&
                at >= passedWindow.first && at < passedWindow.second && at <= serverTime + 3 &&
                integer(passed, "amountUsd") == 1L && boolean(passed, "noSubmission")) { "Future 历史预检记录无效" }
            val legacyFields = setOf("periodStart", "checkedAt", "marketUrl", "signalSide", "amountUsd", "noSubmission")
            if (passed.keySet() == legacyFields) check(string(passed, "signalSide") in setOf("Up", "Down"))
            else check(passed.keySet() == legacyFields + setOf("schemaVersion", "selectionSource", "upQuoteCents", "downQuoteCents", "preferredSide") &&
                integer(passed, "schemaVersion") == 2L && string(passed, "selectionSource") == "HIGHER_BUTTON_PRICE" &&
                nullableString(passed, "signalSide") in setOf(null, "Up", "Down") && higherButtonSide(passed) != null &&
                string(passed, "preferredSide") == higherButtonSide(passed)) { "Future 历史按钮报价预检记录无效" }
        }
    }

    private fun higherButtonSide(value: JsonObject): String? {
        val quotes = listOf("upQuoteCents", "downQuoteCents").map { key ->
            if (field(value, key).isJsonNull) null else number(value, key).also {
                check(it in 0.0..100.0 && field(value, key).asBigDecimal.stripTrailingZeros().scale() <= 2) { "Future 按钮报价必须在0到100美分之间且最多两位小数" }
            }
        }
        val (up, down) = quotes
        return if (up == null || down == null || up == down) null else if (up > down) "Up" else "Down"
    }

    private fun preparationSamplesFresh(value: JsonObject, at: Double): Boolean =
        at - number(value, "priceObservedAt") in 0.0..5.0 &&
            (integer(value, "schemaVersion") == 1L || at - number(value, "quoteObservedAt") in 0.0..5.0)

    // (series, start) of a canonical Future BTC round page, else null.
    private fun marketUrlRound(url: String): Pair<String, Long>? {
        val match = Regex("https://future\\.news/(?:zh/)?event/btc-updown-(5m|15m|4h)-([0-9]{1,15})/?").matchEntire(url) ?: return null
        val (name, digits) = match.destructured
        val start = digits.toLongOrNull() ?: return null
        return (name to start).takeIf { start >= 0 && start % SERIES.getValue(name).period == 0L && start.toString() == digits }
    }

    private fun marketUrlStart(url: String): Long? = marketUrlRound(url)?.second

    private fun activeSeries(status: JsonObject): RoundSeries =
        SERIES[string(status, "series")] ?: throw IllegalStateException("Future Bridge 轮次周期无效")

    private fun preparationSeries(value: JsonObject): RoundSeries {
        val id = string(value, "id")
        val start = integer(value, "periodStart")
        return SERIES.values.firstOrNull { id == it.preparationId + start }
            ?: throw IllegalStateException("Future 准备意图的市场或固定金额无效")
    }

    private fun validateOrder(order: JsonObject) {
        val start = integer(order, "periodStart")
        check(start >= 0 && start % 300 == 0L && integer(order, "periodEnd") == start + 300 &&
            string(order, "id") == "future-btc5m:$start" && string(order, "slug") == "btc-updown-5m-$start" &&
            string(order, "bridgeId") == "future-btc5m" && string(order, "side") in setOf("Up", "Down") && integer(order, "amountUsd") == 1L) {
            "Future Bridge 订单身份或金额无效"
        }
        check(string(order, "status") == "SKIPPED" && nullableString(order, "reason") == "EXECUTOR_NOT_CONNECTED") {
            "当前 Future Bridge 不能返回已执行或已成交订单"
        }
        val created = number(order, "createdAt")
        check(created >= start + 60 && created < start + 80 && number(order, "updatedAt") == created) { "Future Bridge 订单记录时间无效" }
        listOf("submittedAt", "filledAt", "platformOrderId", "filledQuantity", "avgFilledPrice", "feeUsd").forEach {
            check(field(order, it).isJsonNull) { "Future Bridge 缺少平台回执，执行和成交字段必须明确为空" }
        }
        val events = array(order, "events")
        check(events.size() == 2) { "Future Bridge 执行步骤缺失" }
        val accepted = objectValue(events[0])
        val blocked = objectValue(events[1])
        check(string(accepted, "stage") == "SIGNAL_ACCEPTED" && nullableString(accepted, "reason") == null &&
            string(blocked, "stage") == "EXECUTION_BLOCKED" && nullableString(blocked, "reason") == "EXECUTOR_NOT_CONNECTED" &&
            number(accepted, "at") == created && number(blocked, "at") == created) { "Future Bridge 执行步骤不匹配" }
    }

    private fun field(value: JsonObject, key: String): JsonElement = value.get(key)
        ?: throw IllegalStateException("Future Bridge 响应缺少 $key")

    private fun objectValue(value: JsonElement): JsonObject {
        check(value.isJsonObject) { "Future Bridge 响应必须是对象" }
        return value.asJsonObject
    }

    private fun array(value: JsonObject, key: String): JsonArray {
        val element = field(value, key)
        check(element.isJsonArray) { "Future Bridge 的 $key 必须是数组" }
        return element.asJsonArray
    }

    private fun string(value: JsonObject, key: String): String {
        val element = field(value, key)
        check(element.isJsonPrimitive && element.asJsonPrimitive.isString && element.asString.isNotBlank()) { "Future Bridge 的 $key 必须是非空字符串" }
        return element.asString
    }

    private fun nullableString(value: JsonObject, key: String): String? = if (field(value, key).isJsonNull) null else string(value, key)

    private fun boolean(value: JsonObject, key: String): Boolean {
        val element = field(value, key)
        check(element.isJsonPrimitive && element.asJsonPrimitive.isBoolean) { "Future Bridge 的 $key 必须是布尔值" }
        return element.asBoolean
    }

    private fun number(value: JsonObject, key: String): Double {
        val element = field(value, key)
        check(element.isJsonPrimitive && element.asJsonPrimitive.isNumber) { "Future Bridge 的 $key 必须是数字" }
        val number = element.asDouble
        check(number.isFinite()) { "Future Bridge 的 $key 必须是有限数字" }
        return number
    }

    private fun integer(value: JsonObject, key: String): Long {
        number(value, key)
        return try {
            field(value, key).asBigDecimal.longValueExact()
        } catch (error: Exception) {
            throw IllegalStateException("Future Bridge 的 $key 必须是有效整数", error)
        }
    }

    private fun encode(value: String): String = URLEncoder.encode(value, StandardCharsets.UTF_8)

    companion object {
        private const val OPEN_PRICE_SOURCE = "polymarket_crypto_price_fiveminute_twap60_openPrice"
        // Live signals report binance_spot since the 2026-11-30 RTDS retirement; historical ledger
        // records still carry chainlink, so both stay valid everywhere.
        private val PRICE_SOURCES = setOf("chainlink", "binance_spot")
        private const val PAPER_REGIME_RULE = "G1 |trend60|>=15bp"
        private const val PAPER_REGIME_RULE_G2 = "G2 |trend60|<5bp or >=15bp"

        // Round series of the strategies (same table as scripts/future_btc5m_series.py).
        private data class RoundSeries(val period: Long, val entryStart: Long?, val entryEnd: Long?, val slug: String,
                                       val preparationId: String, val openPriceSource: String) {
            // Absolute entry window containing `at`. A 4h window is the 2-minute window of a decision
            // checkpoint at minute 5 or 10 of a quarter hour (future_btc5m_series.checkpoint_window).
            fun window(start: Long, at: Double): Pair<Double, Double>? {
                if (entryStart != null && entryEnd != null) return (start + entryStart).toDouble() to (start + entryEnd).toDouble()
                val offset = at - start
                if (!offset.isFinite()) return null
                val minute = kotlin.math.floor(offset / 300).toLong() * 5
                if (minute < 5 || minute > 235 || minute % 15 == 0L || offset - minute * 60 >= 120) return null
                return (start + minute * 60).toDouble() to (start + minute * 60 + 120).toDouble()
            }
        }
        private val SERIES = mapOf(
            "5m" to RoundSeries(300, 60, 80, "btc-updown-5m-", "future-btc5m-prepare:", OPEN_PRICE_SOURCE),
            "15m" to RoundSeries(900, 150, 170, "btc-updown-15m-", "future-btc15m-prepare:",
                "polymarket_crypto_price_fifteen_twap60_openPrice"),
            "4h" to RoundSeries(14400, null, null, "btc-updown-4h-", "future-btc4h-prepare:",
                "polymarket_crypto_price_fourhour_twap60_openPrice"),
        )
        // Each strategy's series; the combined one is on 15m except inside a decided 4h window.
        val STRATEGIES = mapOf("btc5m_favorite" to setOf("5m"), "btc15m_counter_1h" to setOf("15m"),
            "btc15m_plus_4h" to setOf("15m", "4h"))
        private val PREPARATION_INTENT_FIELDS = setOf("schemaVersion", "id", "slug", "periodStart", "periodEnd", "side", "amountUsd",
            "createdAt", "expiresAt", "priceObservedAt", "openPrice", "currentPrice", "priceSource", "openPriceSource", "twapLookbackSeconds",
            "mode", "noSubmission", "operatorAuthorized", "authorizationSource", "claimToken")
        private val PREPARATION_V2_INTENT_FIELDS = PREPARATION_INTENT_FIELDS + setOf("upQuoteCents", "downQuoteCents", "quoteObservedAt", "selectionSource")
        private val PREPARATION_STATES = setOf("DISABLED", "WAITING_SIGNAL", "WAITING_BROWSER", "PENDING", "CLAIMED", "READY", "FAILED",
            "EXPIRED", "REVOKED", "RECEIPT_UNKNOWN", "BLOCKED")
        private val PREPARATION_FAILURE_REASONS = setOf("PREPARATION_FAILED", "MARKET_MISMATCH", "TICKET_CHANGED", "UNSAFE_DIRECTION_CONTROL",
            "AMOUNT_WRITE_FAILED", "DIRECTION_WRITE_FAILED", "POSTCHECK_FAILED", "PREPARATION_REVOKED", "BUTTON_QUOTES_UNAVAILABLE",
            "BUTTON_QUOTES_TIED", "BUTTON_QUOTES_NOT_FRESH", "HIGHER_BUTTON_SIDE_CHANGED")
        private val PREPARATION_REASONS = PREPARATION_FAILURE_REASONS + setOf("AUTO_PREPARATION_DISABLED", "WAITING_CURRENT_SIGNAL",
            "BROWSER_NOT_CONNECTED", "MARKET_NOT_CURRENT", "TICKET_CHECK_FAILED", "PREPARED_TICKET_CHANGED", "INTENT_EXPIRED",
            "PREPARATION_RECEIPT_UNKNOWN", "PREPARATION_REVOKED", "PROCESS_RESTARTED", "PREPARATION_LEDGER_INVALID",
            "PREPARATION_LEDGER_WRITE_FAILED", "ORDER_LEDGER_INVALID", "ORDER_LEDGER_WRITE_FAILED", "CONTROL_STATE_WRITE_FAILED",
            "SIGNAL_SOURCE_UNAVAILABLE", "SIGNAL_SOURCE_INVALID", "STOP_FILE_PRESENT", "PREFLIGHT_LEDGER_INVALID", "PREFLIGHT_LEDGER_WRITE_FAILED", "BUTTON_QUOTES_UNAVAILABLE",
            "BUTTON_QUOTES_TIED", "BUTTON_QUOTES_NOT_FRESH", "HIGHER_BUTTON_SIDE_CHANGED",
            "SAME_AS_1H_FAVORITE", "HOUR_QUOTE_UNAVAILABLE", "DECISION_LEDGER_INVALID", "DECISION_LEDGER_WRITE_FAILED",
            "FOUR_HOUR_SIDE_MISMATCH", "HIGH_VOLATILITY", "BTC_VOLATILITY_UNAVAILABLE", "MID_TREND60")
        val ORDER_STATUSES = setOf("PENDING", "SKIPPED", "FAILED", "SUBMITTED_UNVERIFIED", "FILLED")
    }
}
