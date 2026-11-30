"""Local Future BTC5m control and order facts; no execution adapter is installed."""

import copy
import json
import math
import os
import re
import secrets
import threading
import time
from pathlib import Path

from future_btc5m_conditions import SOURCE as CONDITIONS_SOURCE, VOLATILITY_MAX_BP
from future_btc5m_fourhour import SOURCE as FOUR_HOUR_SOURCE, evaluate as evaluate_four_hour
from future_btc5m_paper_regime import (G2_BLOCK_LO_BP, MIN_TREND60_BP, record as record_paper,
                                       summary as paper_summary, listing as paper_listing)
from future_btc5m_series import (CHECKPOINT_WINDOW, DEFAULT_STRATEGY, HOUR, SERIES, STRATEGIES, STRATEGY_SERIES,
                                 checkpoint_window, entry_bounds, is_et_weekend, market_url_round,
                                 preparation_id, round_start_of, series_of_preparation_id, slug_for)


BRIDGE_ID = "future-btc5m"
OPEN_PRICE_SOURCE = "polymarket_crypto_price_fiveminute_twap60_openPrice"
# A 15m round skipped by its once-per-round decision, and the reason shown for it.
SKIP_REASONS = {"SKIP_SAME_AS_1H": "SAME_AS_1H_FAVORITE", "SKIP_HIGH_VOLATILITY": "HIGH_VOLATILITY",
                "SKIP_MID_TREND60": "MID_TREND60"}
FILL_FIELDS = ("submittedAt", "filledAt", "platformOrderId", "filledQuantity", "avgFilledPrice", "feeUsd")
PREFLIGHT_FIELDS = {"schemaVersion", "marketUrl", "pagePeriodStart", "checkedAt", "navigation",
                    "ticketStatus", "amountUsd", "selectedSide", "buyButtonEnabled"}
PREFLIGHT_V2_FIELDS = PREFLIGHT_FIELDS | {"upQuoteCents", "downQuoteCents"}
PREFLIGHT_V3_FIELDS = PREFLIGHT_V2_FIELDS | {"walletAddress", "cashUsd"}
PREPARATION_INTENT_FIELDS = {"schemaVersion", "id", "slug", "periodStart", "periodEnd", "side", "amountUsd",
    "createdAt", "expiresAt", "priceObservedAt", "openPrice", "currentPrice", "priceSource", "openPriceSource",
    "twapLookbackSeconds", "mode", "noSubmission", "operatorAuthorized", "authorizationSource", "claimToken"}
PREPARATION_RECORD_FIELDS = PREPARATION_INTENT_FIELDS | {"state", "updatedAt", "claimedAt", "reason", "receipt"}
PREPARATION_V2_INTENT_FIELDS = PREPARATION_INTENT_FIELDS | {"upQuoteCents", "downQuoteCents", "quoteObservedAt", "selectionSource"}
PREPARATION_V2_RECORD_FIELDS = PREPARATION_V2_INTENT_FIELDS | {"state", "updatedAt", "claimedAt", "reason", "receipt"}
PREFLIGHT_PASS_FIELDS = {"periodStart", "checkedAt", "marketUrl", "signalSide", "amountUsd", "noSubmission"}
PREFLIGHT_V2_PASS_FIELDS = PREFLIGHT_PASS_FIELDS | {"schemaVersion", "selectionSource", "upQuoteCents", "downQuoteCents", "preferredSide"}
PREPARATION_REPORT_FIELDS = {"schemaVersion", "id", "claimToken", "checkedAt", "status", "marketUrl",
                             "amountUsd", "selectedSide", "reason", "noSubmission"}
PREPARATION_FAILURES = {"PREPARATION_FAILED", "MARKET_MISMATCH", "TICKET_CHANGED", "UNSAFE_DIRECTION_CONTROL",
                        "AMOUNT_WRITE_FAILED", "DIRECTION_WRITE_FAILED", "POSTCHECK_FAILED", "PREPARATION_REVOKED",
                        "BUTTON_QUOTES_UNAVAILABLE", "BUTTON_QUOTES_TIED", "BUTTON_QUOTES_NOT_FRESH", "HIGHER_BUTTON_SIDE_CHANGED"}
# One extension Buy attempt (or refusal) bound to a READY preparation. A click attempt is
# not an order or fill fact; platform fills are reconciled separately.
BUY_AUDIT_FIELDS = {"schemaVersion", "auditId", "id", "claimToken", "periodStart", "side", "amountUsd", "state",
                    "reason", "armedAt", "attemptedAt", "marketUrl", "upQuoteCents", "downQuoteCents",
                    "selectedSide", "ticketAmountUsd", "extensionVersion"}
# Schema 2 adds the independent Polymarket CLOB asks the price gates compared, or nulls when none was read.
BUY_AUDIT_V2_FIELDS = BUY_AUDIT_FIELDS | {"marketUpAskCents", "marketDownAskCents", "marketQuoteObservedAt"}
BUY_AUDIT_REASONS = {"CLICK_ATTEMPTED": {"PLATFORM_RESULT_UNKNOWN", "CLICK_THROWN_RESULT_UNKNOWN"},
                     "BLOCKED": {"TICKET_CHANGED", "BUY_BUTTON_UNSAFE", "READY_CHANGED", "STORAGE_FAILED",
                                 "FINAL_CHECK_FAILED", "ALREADY_CONSUMED", "PRICE_BELOW_MIN",
                                 "MARKET_QUOTE_UNAVAILABLE", "MARKET_QUOTE_MISMATCH", "PRICE_ABOVE_MAX"}}


class PreparationConflict(ValueError):
    pass


def finite_number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def valid_button_quote(value):
    return finite_number(value) and 0 <= value <= 100 and value == round(value, 2)


def higher_button_side(up, down):
    if not valid_button_quote(up) or not valid_button_quote(down) or up == down:
        return None
    return "Up" if up > down else "Down"


def strict_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("DUPLICATE_JSON_FIELD")
        result[key] = value
    return result


class FutureBridge:
    def __init__(self, state_dir, status_fn, now_fn=time.time):
        self.state_dir = Path(state_dir)
        self.status_fn = status_fn
        self.now_fn = now_fn
        self.lock = threading.RLock()
        self.requested_enabled = False
        self.enabled_at = None
        # The chosen strategy survives restarts (the trading switch does not).
        self.strategy = DEFAULT_STRATEGY
        try:
            saved = json.loads((Path(state_dir) / "control.json").read_text(encoding="utf-8")).get("strategy")
            if saved in STRATEGIES:
                self.strategy = saved
        except (OSError, ValueError, AttributeError):
            pass
        # 15m rounds decided against (or for) the concurrent 1h favorite; one decision per round.
        self.decisions = {}
        # Blocking reasons seen while a 15m entry window is open without a recorded decision;
        # flushed to decision_misses.jsonl once the window closes undecided.
        self.window_reasons = {}
        # 4h rounds with a PREPARE decision: start -> (checkpoint, side). At most one per round;
        # the 4h page takes over only during that checkpoint's 2-minute window.
        self.four_hour = {}
        self.four_hour_last = None
        self.records = []
        self.seen = set()
        self.storage_error = None
        self.browser_report = None
        self.browser_received_at = None
        self.wallet_report = None
        self.preflight_error = None
        self.preflight_seen = set()
        self.last_preflight_pass = None
        self.preparations = {}
        self.last_preparation = None
        self.preparation_error = None
        self.buy_audits = {}
        self.buy_audit_error = None
        self.state_dir.mkdir(parents=True, exist_ok=True)
        ledger = self.state_dir / "orders.jsonl"
        if ledger.exists():
            try:
                with ledger.open(encoding="utf-8") as stream:
                    for line in stream:
                        record = json.loads(line)
                        if not line.endswith("\n") or not self._valid_record(record) or record["id"] in self.seen:
                            raise ValueError("Invalid order ledger")
                        self.records.append(record)
                        self.seen.add(record["id"])
            except (OSError, ValueError, TypeError):
                self.storage_error = "ORDER_LEDGER_INVALID"
        preflight_ledger = self.state_dir / "preflight.jsonl"
        if preflight_ledger.exists():
            try:
                with preflight_ledger.open(encoding="utf-8") as stream:
                    for line in stream:
                        record = json.loads(line, object_pairs_hook=strict_json_object)
                        key = (market_url_round(record.get("marketUrl")) or (None,))[0], record.get("periodStart")
                        if (not line.endswith("\n") or not self._valid_preflight_record(record)
                                or key in self.preflight_seen):
                            raise ValueError("Invalid preflight ledger")
                        self.preflight_seen.add(key)
                        if self.last_preflight_pass is None or record["periodStart"] > self.last_preflight_pass["periodStart"]:
                            self.last_preflight_pass = record
            except (OSError, ValueError, TypeError):
                self.preflight_error = "PREFLIGHT_LEDGER_INVALID"
                self.last_preflight_pass = None
        preparation_ledger = self.state_dir / "preparations.jsonl"
        if preparation_ledger.exists():
            try:
                with preparation_ledger.open(encoding="utf-8") as stream:
                    for line in stream:
                        record = json.loads(line, object_pairs_hook=strict_json_object)
                        previous = self.preparations.get(record.get("id")) if isinstance(record, dict) else None
                        if not line.endswith("\n") or not self._valid_preparation_record(record, previous):
                            raise ValueError("Invalid preparation ledger")
                        self.preparations[record["id"]] = record
                        if self.last_preparation is None or record["periodStart"] >= self.last_preparation["periodStart"]:
                            self.last_preparation = record
            except (OSError, ValueError, TypeError):
                self.preparation_error = "PREPARATION_LEDGER_INVALID"
                self.last_preparation = None
        decision_ledger = self.state_dir / "strategy_decisions.jsonl"
        if decision_ledger.exists():
            try:
                with decision_ledger.open(encoding="utf-8") as stream:
                    for line in stream:
                        record = json.loads(line)
                        self.decisions[(record["series"], record["periodStart"])] = record["decision"]
                        if record["series"] == "4h" and record["decision"] == "PREPARE":
                            self.four_hour[record["periodStart"]] = (record["checkpointAt"], record["side"])
            except (OSError, ValueError, TypeError, KeyError):
                self.preparation_error = self.preparation_error or "DECISION_LEDGER_INVALID"
        buy_audit_ledger = self.state_dir / "buy_attempts.jsonl"
        if buy_audit_ledger.exists():
            try:
                with buy_audit_ledger.open(encoding="utf-8") as stream:
                    for line in stream:
                        record = json.loads(line, object_pairs_hook=strict_json_object)
                        fields = self._buy_audit_fields(record)
                        if (not line.endswith("\n") or fields is None or set(record) != fields | {"receivedAt"}
                                or not self._valid_buy_audit(record) or not finite_number(record["receivedAt"])
                                or record["auditId"] in self.buy_audits):
                            raise ValueError("Invalid buy audit ledger")
                        self.buy_audits[record["auditId"]] = record
            except (OSError, ValueError, TypeError):
                self.buy_audit_error = "BUY_AUDIT_LEDGER_INVALID"
        # A process restart never resumes a persisted request to trade.
        try:
            self._save_control(self.now_fn())
        except OSError:
            self.storage_error = self.storage_error or "CONTROL_STATE_WRITE_FAILED"
        self._revoke_preparation(self.now_fn(), "PROCESS_RESTARTED")

    def _series_at(self, now):
        """The series whose page and tickets are current: the strategy's first series, except
        inside the window of a decided 4h checkpoint."""
        legs = STRATEGY_SERIES[self.strategy]
        if "4h" in legs:
            decided = self.four_hour.get(round_start_of(now, "4h"))
            if decided and decided[0] <= now < decided[0] + CHECKPOINT_WINDOW:
                return "4h"
        return legs[0]

    @property
    def series(self):
        return self._series_at(self.now_fn())

    def _start(self, now):
        return round_start_of(now, self._series_at(now))

    @classmethod
    def _valid_preparation_record(cls, record, previous=None):
        if type(record) is not dict or type(record.get("schemaVersion")) is not int or record["schemaVersion"] not in (1, 2):
            return False
        version = record["schemaVersion"]
        intent_fields = PREPARATION_V2_INTENT_FIELDS if version == 2 else PREPARATION_INTENT_FIELDS
        if set(record) != (PREPARATION_V2_RECORD_FIELDS if version == 2 else PREPARATION_RECORD_FIELDS):
            return False
        start, created, updated = record["periodStart"], record["createdAt"], record["updatedAt"]
        round_id = series_of_preparation_id(record["id"])
        series = round_id[0] if round_id else None
        window = entry_bounds(start, series, created) if round_id and type(start) is int and finite_number(created) else None
        if (window is None or type(start) is not int or start < 0 or round_id != (series, start) or version == 1 and series != "5m"
                or record["slug"] != slug_for(start, series) or record["periodEnd"] != start + SERIES[series]["period"]
                or record["mode"] != "PREPARE_ONLY" or record["noSubmission"] is not True
                or record["operatorAuthorized"] is not True or record["authorizationSource"] != "USER_REQUEST"
                or not finite_number(record["amountUsd"]) or record["amountUsd"] != 1
                or not window[0] <= created < window[1]
                or record["expiresAt"] != window[1] or not finite_number(updated) or updated < created
                or record["priceSource"] not in ("chainlink", "binance_spot") or record["openPriceSource"] != SERIES[series]["open_source"]
                or record["twapLookbackSeconds"] != 60 or not finite_number(record["priceObservedAt"])
                or not 0 <= created - record["priceObservedAt"] <= 5
                or not finite_number(record["openPrice"]) or record["openPrice"] <= 0
                or not finite_number(record["currentPrice"]) or record["currentPrice"] <= 0
                or record["side"] not in ("Up", "Down")):
            return False
        if version == 1:
            if record["side"] != ("Up" if record["currentPrice"] > record["openPrice"] else
                                   "Down" if record["currentPrice"] < record["openPrice"] else None):
                return False
        elif (record["selectionSource"] != "HIGHER_BUTTON_PRICE"
              or record["side"] != higher_button_side(record["upQuoteCents"], record["downQuoteCents"])
              or not finite_number(record["quoteObservedAt"]) or not 0 <= created - record["quoteObservedAt"] <= 5):
            return False
        token, claimed, receipt = record["claimToken"], record["claimedAt"], record["receipt"]
        if token is None:
            if claimed is not None:
                return False
        elif (not isinstance(token, str) or re.fullmatch(r"[0-9a-f]{32}", token) is None
              or not finite_number(claimed) or not created <= claimed < record["expiresAt"] or updated < claimed):
            return False
        if receipt is not None:
            if (type(receipt) is not dict or set(receipt) != {"checkedAt", "marketUrl", "amountUsd", "selectedSide"}
                    or token is None or market_url_round(receipt["marketUrl"]) != (series, start)
                    or not finite_number(receipt["checkedAt"]) or abs(updated - receipt["checkedAt"]) > 3
                    or receipt["checkedAt"] < claimed - 3
                    or receipt["amountUsd"] is not None and (not finite_number(receipt["amountUsd"]) or receipt["amountUsd"] < 0)
                    or receipt["selectedSide"] not in (None, "Up", "Down")):
                return False
        state, reason = record["state"], record["reason"]
        if state == "PENDING":
            valid = token is None and receipt is None and reason is None and updated == created
        elif state == "CLAIMED":
            valid = (token is not None and receipt is None and reason is None and updated == claimed
                     and 0 <= claimed - record["priceObservedAt"] <= 5
                     and (version == 1 or 0 <= claimed - record["quoteObservedAt"] <= 5))
        elif state == "READY":
            valid = (token is not None and reason is None and receipt is not None
                     and receipt["amountUsd"] == 1 and receipt["selectedSide"] == record["side"]
                     and window[0] <= receipt["checkedAt"] < record["expiresAt"]
                     and updated < record["expiresAt"]
                     and 0 <= updated - record["priceObservedAt"] <= 5
                     and (version == 1 or 0 <= updated - record["quoteObservedAt"] <= 5))
        elif state == "FAILED":
            valid = token is not None and receipt is not None and reason in PREPARATION_FAILURES
        elif state == "EXPIRED":
            valid = (updated >= record["expiresAt"] and (reason == "INTENT_EXPIRED"
                     or reason == "PREPARATION_RECEIPT_UNKNOWN" and token is not None and receipt is None))
        elif state == "REVOKED":
            valid = reason in ("PREPARATION_REVOKED", "PROCESS_RESTARTED") and receipt is None
        else:
            return False
        if not valid:
            return False
        if previous is None:
            return state == "PENDING"
        transitions = {"PENDING": {"CLAIMED", "EXPIRED", "REVOKED"}, "CLAIMED": {"READY", "FAILED", "EXPIRED", "REVOKED"}}
        return (state in transitions.get(previous["state"], set()) and updated >= previous["updatedAt"]
                and previous["schemaVersion"] == version
                and all(record[field] == previous[field] for field in intent_fields - {"claimToken"})
                and (previous["state"] == "PENDING" and state == "CLAIMED"
                     or token == previous["claimToken"] and claimed == previous["claimedAt"]))

    def _save_preparation(self, record):
        if self.preparation_error:
            raise OSError(self.preparation_error)
        previous = self.preparations.get(record["id"])
        if not self._valid_preparation_record(record, previous):
            raise ValueError("INVALID_PREPARATION_EVENT")
        try:
            ledger_path = self.state_dir / "preparations.jsonl"
            first_write = not ledger_path.exists()
            with ledger_path.open("a", encoding="utf-8") as ledger:
                ledger.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
                ledger.flush()
                os.fsync(ledger.fileno())
            if first_write:
                descriptor = os.open(self.state_dir, os.O_RDONLY)
                try:
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
        except OSError:
            self.preparation_error = "PREPARATION_LEDGER_WRITE_FAILED"
            raise
        self.preparations[record["id"]] = record
        self.last_preparation = record

    def _revoke_preparation(self, now, reason="PREPARATION_REVOKED"):
        record = self.last_preparation
        if not self.preparation_error and record and record["state"] in ("PENDING", "CLAIMED"):
            try:
                self._save_preparation({**record, "state": "REVOKED", "updatedAt": max(now, record["updatedAt"]), "reason": reason})
            except OSError:
                pass

    def _expire_preparation(self, now):
        record = self.last_preparation
        if not self.preparation_error and record and record["state"] in ("PENDING", "CLAIMED") and now >= record["expiresAt"]:
            reason = "INTENT_EXPIRED" if record["state"] == "PENDING" else "PREPARATION_RECEIPT_UNKNOWN"
            self._save_preparation({**record, "state": "EXPIRED", "updatedAt": now, "reason": reason})

    def _preparation_reasons(self, source, error, now, ignore_disabled=False):
        if self.preparation_error:
            return [self.preparation_error]
        if self.storage_error:
            return [self.storage_error]
        if self.preflight_error:
            return [self.preflight_error]
        if self._stopped(source):
            return ["STOP_FILE_PRESENT"]
        if error:
            return [error]
        if not ignore_disabled and not self.requested_enabled:
            return ["AUTO_PREPARATION_DISABLED"]
        series = self._series_at(now)
        # This round's persisted refusal remains the cause after its source sample expires.
        if series == "15m" and self.decisions.get(("15m", self._start(now))) in SKIP_REASONS:
            return [SKIP_REASONS[self.decisions[("15m", self._start(now))]]]
        if not self._current_signal(source, now, require_enabled=not ignore_disabled, allow_flat=True):
            return ["WAITING_CURRENT_SIGNAL"]
        report = self.browser_report
        if (not report or self.browser_received_at is None or not 0 <= now - self.browser_received_at <= 5
                or abs(now - report["checkedAt"]) > 5):
            return ["BROWSER_NOT_CONNECTED"]
        if report["navigation"] != "CURRENT" or market_url_round(report["marketUrl"]) != (series, self._start(now)):
            return ["MARKET_NOT_CURRENT"]
        if report["ticketStatus"] != "PASS":
            return ["TICKET_CHECK_FAILED"]
        if (report["schemaVersion"] not in (2, 3) or report["upQuoteCents"] is None or report["downQuoteCents"] is None):
            return ["BUTTON_QUOTES_UNAVAILABLE"]
        if report["upQuoteCents"] == report["downQuoteCents"]:
            return ["BUTTON_QUOTES_TIED"]
        if series == "15m":
            decision = self.decisions.get(("15m", self._start(now)))
            if decision is None and self._hour_side(source, now) is None:
                return ["HOUR_QUOTE_UNAVAILABLE"]
            if decision is None and self._conditions(source, now) is None:
                return ["BTC_VOLATILITY_UNAVAILABLE"]
        if series == "4h" and higher_button_side(report["upQuoteCents"], report["downQuoteCents"]) != \
                self.four_hour[self._start(now)][1]:
            return ["FOUR_HOUR_SIDE_MISMATCH"]
        return []

    def _hour_side(self, source, now):
        """The concurrent ET-hour favorite (strictly higher $1-fill ask) from a fresh CLOB book."""
        quote = source.get("hour_quote")
        if (not isinstance(quote, dict) or quote.get("source") != "polymarket_clob_book"
                or quote.get("periodStart") != int(now // HOUR) * HOUR
                or not finite_number(quote.get("observedAt")) or not -0.5 <= now - quote["observedAt"] <= 5):
            return None
        up, down = quote.get("upAskCents"), quote.get("downAskCents")
        if not valid_button_quote(up) or not valid_button_quote(down) or up == down:
            return None
        return "Up" if up > down else "Down"

    def _conditions(self, source, now):
        """The current 15m round's BTC conditions from the assistant (Binance 1m klines)."""
        value = source.get("round_conditions")
        if (not isinstance(value, dict) or value.get("source") != CONDITIONS_SOURCE
                or value.get("periodStart") != self._start(now) or not finite_number(value.get("volatilityBp"))
                or value["volatilityBp"] < 0):
            return None
        return value

    def _track_decision_window(self, now, reasons):
        """While a 15m entry window is open without a recorded decision, collect the blocking
        reasons; if the window closes still undecided, append one decision_misses.jsonl record.
        Only rounds observed live are tracked, so a restart never back-fills false misses."""
        if "15m" not in STRATEGY_SERIES[self.strategy]:
            return
        start = round_start_of(now, "15m")
        if ("15m", start) in self.decisions:
            self.window_reasons.pop(start, None)
            return
        first, last = entry_bounds(start, "15m")
        if first <= now < last:
            self.window_reasons.setdefault(start, set()).update(reasons or ["SIGNAL_NOT_READY"])
        for key in [key for key in self.window_reasons if key < start or key == start and now >= last]:
            if ("15m", key) in self.decisions:
                self.window_reasons.pop(key, None)
                continue
            collected = sorted(self.window_reasons.pop(key))
            record = {"strategy": self.strategy, "series": "15m", "periodStart": key,
                      "windowClosedAt": now, "reasons": collected}
            try:
                with (self.state_dir / "decision_misses.jsonl").open("a", encoding="utf-8") as ledger:
                    ledger.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
                    ledger.flush()
                    os.fsync(ledger.fileno())
            except OSError:
                pass  # diagnostics only; never blocks the trading loop

    def _record_decision(self, start, now, side, source):
        quote = source["hour_quote"]
        hour_side = self._hour_side(source, now)
        conditions = self._conditions(source, now)
        # Rule R1: a high-volatility round is skipped even when it is opposite the 1h favorite.
        # Rule G2 (live since 2026-11-26; shadowed since 2026-11-10): the 5-15bp trend60 chop
        # band is skipped — only very flat (<5bp) or trending (>=15bp) rounds are prepared.
        decision = ("SKIP_SAME_AS_1H" if hour_side == side
                    else "SKIP_HIGH_VOLATILITY" if conditions["volatilityBp"] > VOLATILITY_MAX_BP
                    else "SKIP_MID_TREND60" if G2_BLOCK_LO_BP <= abs(conditions["trend60Bp"]) < MIN_TREND60_BP
                    else "PREPARE")
        record = {"strategy": self.strategy, "series": "15m", "periodStart": start, "decidedAt": now,
                  "buttonSide": side, "upQuoteCents": self.browser_report["upQuoteCents"],
                  "downQuoteCents": self.browser_report["downQuoteCents"], "hourStart": quote["periodStart"],
                  "hourUpAskCents": quote["upAskCents"], "hourDownAskCents": quote["downAskCents"],
                  "hourObservedAt": quote["observedAt"], "hourSide": hour_side,
                  "conditions": {key: conditions[key] for key in ("volatilityBp", "volatilityMaxBp", "trend15Bp",
                                                                   "trend60Bp", "takerFlow", "observedAt")},
                  "decision": decision}
        ledger_path = self.state_dir / "strategy_decisions.jsonl"
        with ledger_path.open("a", encoding="utf-8") as ledger:
            ledger.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
            ledger.flush()
            os.fsync(ledger.fileno())
        self.decisions[("15m", start)] = decision
        if decision == "PREPARE":
            try:
                record_paper(self.state_dir, period_start=start, side=side,
                             price_cents=max(self.browser_report["upQuoteCents"],
                                             self.browser_report["downQuoteCents"]),
                             trend60_bp=conditions["trend60Bp"], volatility_bp=conditions["volatilityBp"], now=now)
            except OSError:
                pass  # the paper shadow is best-effort; it never blocks a real decision
        return decision

    def _four_hour_inputs(self, source, start, checkpoint, now):
        """The assistant's model state for this checkpoint and a fresh 4h CLOB book, else (None, None)."""
        model, quote = source.get("four_hour"), source.get("four_hour_quote")
        if (not isinstance(model, dict) or model.get("source") != FOUR_HOUR_SOURCE
                or model.get("periodStart") != start or model.get("checkpointAt") != checkpoint
                or not finite_number(model.get("pUp")) or not 0 <= model["pUp"] <= 1
                or not finite_number(model.get("observedAt")) or not checkpoint <= model["observedAt"] <= now
                or not finite_number(model.get("openPrice")) or model["openPrice"] <= 0
                or not finite_number(model.get("price")) or model["price"] <= 0):
            return None, None
        if (not isinstance(quote, dict) or quote.get("source") != "polymarket_clob_book"
                or quote.get("periodStart") != start or not finite_number(quote.get("observedAt"))
                or not -0.5 <= now - quote["observedAt"] <= 5
                or any(quote.get(field) is not None and not valid_button_quote(quote.get(field))
                       for field in ("upAskCents", "downAskCents"))):
            return None, None
        return model, quote

    def _decide_four_hour(self, source, error, now):
        """Evaluate the 4h rule once per weekend checkpoint (within 30 s of it); a PREPARE decision
        is durable and hands the next 2 minutes to the 4h page. One PREPARE per round."""
        if ("4h" not in STRATEGY_SERIES[self.strategy] or not self.requested_enabled or error
                or self._stopped(source) or self.preparation_error or self.storage_error):
            return
        start = round_start_of(now, "4h")
        window = checkpoint_window(start, now)
        if (not window or not is_et_weekend(start) or start in self.four_hour or now >= window[0] + 30
                or self.four_hour_last and self.four_hour_last["checkpointAt"] == window[0]):
            return
        model, quote = self._four_hour_inputs(source, start, window[0], now)
        if model is None:
            return
        decision, side, reason = evaluate_four_hour(start, model, quote)
        record = {"strategy": self.strategy, "series": "4h", "periodStart": start, "decidedAt": now,
                  "checkpointAt": window[0], "minute": model["minute"], "side": side, "pUp": model["pUp"],
                  "z": model["z"], "sigma": model["sigma"], "openPrice": model["openPrice"], "price": model["price"],
                  "modelObservedAt": model["observedAt"], "upAskCents": quote["upAskCents"],
                  "downAskCents": quote["downAskCents"], "quoteObservedAt": quote["observedAt"],
                  "decision": decision, "reason": reason}
        for name in (("four_hour_evaluations.jsonl", "strategy_decisions.jsonl") if decision == "PREPARE"
                     else ("four_hour_evaluations.jsonl",)):
            with (self.state_dir / name).open("a", encoding="utf-8") as ledger:
                ledger.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
                ledger.flush()
                os.fsync(ledger.fileno())
        self.four_hour_last = record
        if decision == "PREPARE":
            self.decisions[("4h", start)] = decision
            self.four_hour[start] = (window[0], side)

    def _four_hour_view(self, now):
        if "4h" not in STRATEGY_SERIES[self.strategy]:
            return None
        start = round_start_of(now, "4h")
        decided = self.four_hour.get(start)
        last = self.four_hour_last if self.four_hour_last and self.four_hour_last["periodStart"] == start else None
        return {"periodStart": start, "weekend": is_et_weekend(start),
                "decision": {"checkpointAt": decided[0], "side": decided[1]} if decided else None,
                "lastEvaluation": copy.deepcopy(last)}

    def _preparation_intent_reasons(self, record, now):
        if record["schemaVersion"] != 2:
            return ["BUTTON_QUOTES_UNAVAILABLE"]
        if not 0 <= now - record["quoteObservedAt"] <= 5:
            return ["BUTTON_QUOTES_NOT_FRESH"]
        if not 0 <= now - record["priceObservedAt"] <= 5:
            return ["WAITING_CURRENT_SIGNAL"]
        if higher_button_side(self.browser_report.get("upQuoteCents"), self.browser_report.get("downQuoteCents")) != record["side"]:
            return ["HIGHER_BUTTON_SIDE_CHANGED"]
        return []

    def _preparation_view(self, source, error, now):
        reasons = self._preparation_reasons(source, error, now)
        record = self.last_preparation
        series = self._series_at(now)
        current = bool(record and series_of_preparation_id(record["id"]) == (series, self._start(now)))
        if (not reasons and current and record["state"] in ("PENDING", "CLAIMED", "READY")):
            reasons = self._preparation_intent_reasons(record, now)
        intent = None
        if self.preparation_error or self.storage_error or self.preflight_error or error or self._stopped(source):
            state = "BLOCKED"
        elif not self.requested_enabled:
            state = "DISABLED"
        elif current:
            state = record["state"]
            if state in ("PENDING", "CLAIMED") and now >= record["expiresAt"]:
                state = "EXPIRED" if state == "PENDING" else "RECEIPT_UNKNOWN"
                reasons = ["INTENT_EXPIRED" if state == "EXPIRED" else "PREPARATION_RECEIPT_UNKNOWN"]
            elif state == "EXPIRED" and record["reason"] == "PREPARATION_RECEIPT_UNKNOWN":
                state, reasons = "RECEIPT_UNKNOWN", [record["reason"]]
            elif state in ("FAILED", "EXPIRED", "REVOKED"):
                reasons = [record["reason"]]
            elif state == "READY":
                if now >= record["expiresAt"]:
                    state, reasons = "EXPIRED", ["INTENT_EXPIRED"]
                elif reasons:
                    state = "WAITING_SIGNAL" if reasons == ["WAITING_CURRENT_SIGNAL"] else "WAITING_BROWSER"
                elif (self.browser_report["amountUsd"] != 1 or self.browser_report["selectedSide"] != record["side"]
                      or not self.browser_report["buyButtonEnabled"]):
                    state, reasons = "BLOCKED", ["PREPARED_TICKET_CHANGED"]
            elif reasons:
                state = "WAITING_SIGNAL" if reasons == ["WAITING_CURRENT_SIGNAL"] else "WAITING_BROWSER"
            else:
                intent = {field: copy.deepcopy(record[field]) for field in PREPARATION_V2_INTENT_FIELDS}
        else:
            state = "WAITING_SIGNAL" if reasons == ["WAITING_CURRENT_SIGNAL"] or not reasons else "WAITING_BROWSER"
        return {"mode": "PREPARE_ONLY", "noSubmission": True, "operatorAuthorized": True,
                "authorizationSource": "USER_REQUEST", "enabled": self.requested_enabled, "state": state,
                "intent": intent, "lastAttempt": copy.deepcopy(record), "reasons": reasons,
                "strategy": self.strategy, "series": series}

    def preparation(self):
        with self.lock:
            source, error = self._read_source()
            now = self.now_fn()
            self._disable_for_stop(source, now)
            return {"bridgeId": BRIDGE_ID, "serverTime": now, "preparation": self._preparation_view(source, error, now)}

    def claim_preparation(self, payload):
        if (type(payload) is not dict or set(payload) != {"schemaVersion", "id"}
                or type(payload["schemaVersion"]) is not int or payload["schemaVersion"] != 1
                or not isinstance(payload["id"], str)):
            raise ValueError("INVALID_PREPARATION_CLAIM")
        with self.lock:
            source, error = self._read_source()
            now = self.now_fn()
            self._disable_for_stop(source, now)
            self._expire_preparation(now)
            record = self.last_preparation
            if (self._preparation_reasons(source, error, now) or not record or record["id"] != payload["id"]
                    or record["state"] != "PENDING"
                    or series_of_preparation_id(record["id"]) != (self._series_at(now), self._start(now))
                    or self._preparation_intent_reasons(record, now)):
                raise PreparationConflict("PREPARATION_NOT_CLAIMABLE")
            self._save_preparation({**record, "state": "CLAIMED", "updatedAt": now,
                                    "claimedAt": now, "claimToken": secrets.token_hex(16)})
            return self.preparation()

    def report_preparation(self, payload):
        if (type(payload) is not dict or set(payload) != PREPARATION_REPORT_FIELDS
                or type(payload["schemaVersion"]) is not int or payload["schemaVersion"] != 1
                or not isinstance(payload["id"], str) or not isinstance(payload["claimToken"], str)
                or re.fullmatch(r"[0-9a-f]{32}", payload["claimToken"]) is None
                or payload["noSubmission"] is not True or not finite_number(payload["checkedAt"])
                or market_url_round(payload["marketUrl"]) is None
                or payload["amountUsd"] is not None and (not finite_number(payload["amountUsd"]) or payload["amountUsd"] < 0)
                or payload["selectedSide"] not in (None, "Up", "Down")
                or payload["status"] not in ("READY", "FAILED", "EXPIRED")
                or payload["reason"] is not None and not isinstance(payload["reason"], str)
                or payload["status"] == "READY" and payload["reason"] is not None
                or payload["status"] == "FAILED" and payload["reason"] not in PREPARATION_FAILURES
                or payload["status"] == "EXPIRED" and payload["reason"] != "INTENT_EXPIRED"):
            raise ValueError("INVALID_PREPARATION_REPORT")
        with self.lock:
            now = self.now_fn()
            source, error = self._read_source()
            self._disable_for_stop(source, now)
            self._expire_preparation(now)
            record = self.last_preparation
            if (not self.requested_enabled or self.preparation_error or self._stopped(source) or not record
                    or record["state"] != "CLAIMED" or record["id"] != payload["id"]
                    or record["schemaVersion"] != 2
                    or record["claimToken"] != payload["claimToken"]):
                raise PreparationConflict("PREPARATION_REPORT_NOT_CURRENT")
            if (abs(now - payload["checkedAt"]) > 3 or payload["checkedAt"] < record["claimedAt"] - 3
                    or market_url_round(payload["marketUrl"]) != series_of_preparation_id(record["id"])):
                raise ValueError("INVALID_PREPARATION_REPORT_TIME_OR_MARKET")
            if payload["status"] == "EXPIRED" and now < record["expiresAt"]:
                raise ValueError("PREPARATION_NOT_EXPIRED")
            if payload["status"] == "READY":
                report = self.browser_report
                if (self._preparation_reasons(source, error, now) or payload["amountUsd"] != 1
                        or self._preparation_intent_reasons(record, now)
                        or self._preflight(source, error, now)["result"] != "READ_ONLY_READY"
                        or self.browser_received_at < record["claimedAt"]
                        or payload["selectedSide"] != record["side"]
                        or not entry_bounds(record["periodStart"], series_of_preparation_id(record["id"])[0],
                                            record["createdAt"])[0] <= payload["checkedAt"] < record["expiresAt"]
                        or report["amountUsd"] != 1 or report["selectedSide"] != record["side"]
                        or not report["buyButtonEnabled"]):
                    raise ValueError("PREPARATION_READY_NOT_CONFIRMED")
            receipt = {field: copy.deepcopy(payload[field]) for field in ("checkedAt", "marketUrl", "amountUsd", "selectedSide")}
            self._save_preparation({**record, "state": payload["status"], "updatedAt": now,
                                    "reason": payload["reason"], "receipt": receipt})
            return self.preparation()

    @staticmethod
    def _buy_audit_fields(value):
        # The exact key set for the audit's own schema version, or None for anything else.
        version = value.get("schemaVersion") if type(value) is dict else None
        return {1: BUY_AUDIT_FIELDS, 2: BUY_AUDIT_V2_FIELDS}.get(version) if type(version) is int else None

    @classmethod
    def _valid_buy_audit(cls, value):
        start = value.get("periodStart")
        quote_ok = lambda quote: quote is None or valid_button_quote(quote)
        return (type(value["schemaVersion"]) is int and value["schemaVersion"] in (1, 2)
                and type(start) is int and start >= 0
                and series_of_preparation_id(value["id"]) is not None
                and series_of_preparation_id(value["id"])[1] == start
                and isinstance(value["claimToken"], str) and re.fullmatch(r"[0-9a-f]{32}", value["claimToken"]) is not None
                and value["side"] in ("Up", "Down") and finite_number(value["amountUsd"]) and value["amountUsd"] == 1
                and value["state"] in BUY_AUDIT_REASONS and value["reason"] in BUY_AUDIT_REASONS[value["state"]]
                and finite_number(value["armedAt"]) and finite_number(value["attemptedAt"])
                and value["armedAt"] <= value["attemptedAt"]
                and value["auditId"] == f"{value['id']}:{math.floor(value['attemptedAt'] * 1000)}"
                and market_url_round(value["marketUrl"]) == series_of_preparation_id(value["id"])
                and quote_ok(value["upQuoteCents"]) and quote_ok(value["downQuoteCents"])
                and value["selectedSide"] in (None, "Up", "Down")
                and (value["ticketAmountUsd"] is None or finite_number(value["ticketAmountUsd"]) and value["ticketAmountUsd"] >= 0)
                and isinstance(value["extensionVersion"], str)
                and re.fullmatch(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}", value["extensionVersion"]) is not None
                and (value["schemaVersion"] == 1
                     or quote_ok(value["marketUpAskCents"]) and quote_ok(value["marketDownAskCents"])
                     and (value["marketQuoteObservedAt"] is None or finite_number(value["marketQuoteObservedAt"]))))

    def report_buy_attempt(self, payload):
        fields = self._buy_audit_fields(payload)
        if fields is None or set(payload) != fields or not self._valid_buy_audit(payload):
            raise ValueError("INVALID_BUY_AUDIT")
        with self.lock:
            if self.buy_audit_error:
                raise OSError(self.buy_audit_error)
            previous = self.buy_audits.get(payload["auditId"])
            if previous is not None:
                # The extension outbox resends until acknowledged; an identical resend is a no-op.
                # A resend under another schema version has another field set and is a reuse.
                if {field: value for field, value in previous.items() if field != "receivedAt"} != payload:
                    raise PreparationConflict("BUY_AUDIT_ID_REUSED")
                return {"bridgeId": BRIDGE_ID, "auditId": payload["auditId"], "stored": True, "duplicate": True}
            record = self.preparations.get(payload["id"])
            # Audits stay accepted after the switch is turned off or the round ends; they
            # only have to describe a READY preparation the bridge actually issued.
            if (not record or record["state"] != "READY" or record["claimToken"] != payload["claimToken"]
                    or record["periodStart"] != payload["periodStart"] or record["side"] != payload["side"]
                    or not record["createdAt"] - 3 <= payload["attemptedAt"] <= record["expiresAt"] + 5):
                raise PreparationConflict("BUY_AUDIT_NOT_BOUND_TO_READY")
            stored = {**copy.deepcopy(payload), "receivedAt": self.now_fn()}
            try:
                ledger_path = self.state_dir / "buy_attempts.jsonl"
                first_write = not ledger_path.exists()
                with ledger_path.open("a", encoding="utf-8") as ledger:
                    ledger.write(json.dumps(stored, ensure_ascii=False, allow_nan=False) + "\n")
                    ledger.flush()
                    os.fsync(ledger.fileno())
                if first_write:
                    descriptor = os.open(self.state_dir, os.O_RDONLY)
                    try:
                        os.fsync(descriptor)
                    finally:
                        os.close(descriptor)
            except OSError:
                self.buy_audit_error = "BUY_AUDIT_LEDGER_WRITE_FAILED"
                raise
            self.buy_audits[payload["auditId"]] = stored
            return {"bridgeId": BRIDGE_ID, "auditId": payload["auditId"], "stored": True, "duplicate": False}

    @staticmethod
    def _valid_record(record):
        if not isinstance(record, dict):
            return False
        start = record.get("periodStart")
        at = record.get("createdAt")
        return (
            type(start) is int and start >= 0 and start % 300 == 0
            and record.get("id") == f"{BRIDGE_ID}:{start}" and record.get("bridgeId") == BRIDGE_ID
            and record.get("slug") == f"btc-updown-5m-{start}" and record.get("periodEnd") == start + 300
            and record.get("side") in ("Up", "Down")
            and finite_number(record.get("amountUsd")) and record["amountUsd"] == 1
            and record.get("status") == "SKIPPED" and record.get("reason") == "EXECUTOR_NOT_CONNECTED"
            and finite_number(at) and start + 60 <= at < start + 80 and record.get("updatedAt") == at
            and all(field in record and record[field] is None for field in FILL_FIELDS)
            and record.get("events") == [
                {"stage": "SIGNAL_ACCEPTED", "at": at, "reason": None},
                {"stage": "EXECUTION_BLOCKED", "at": at, "reason": "EXECUTOR_NOT_CONNECTED"},
            ]
        )

    @staticmethod
    def _market_url_start(url):
        if not isinstance(url, str):
            return None
        round_ = market_url_round(url)
        return round_[1] if round_ else None

    @classmethod
    def _valid_preflight_record(cls, record):
        if type(record) is not dict:
            return False
        legacy = set(record) == PREFLIGHT_PASS_FIELDS
        if not legacy and (set(record) != PREFLIGHT_V2_PASS_FIELDS or type(record["schemaVersion"]) is not int
                           or record["schemaVersion"] != 2 or record["selectionSource"] != "HIGHER_BUTTON_PRICE"
                           or record["preferredSide"] not in ("Up", "Down")
                           or record["preferredSide"] != higher_button_side(record["upQuoteCents"], record["downQuoteCents"])):
            return False
        start = record["periodStart"]
        round_ = market_url_round(record["marketUrl"])
        window = (entry_bounds(start, round_[0], record["checkedAt"])
                  if round_ is not None and type(start) is int and finite_number(record["checkedAt"]) else None)
        return (type(start) is int and start >= 0 and round_ is not None and round_[1] == start
                and (legacy is False or round_[0] == "5m")
                and window is not None and window[0] <= record["checkedAt"] < window[1]
                and record["signalSide"] in (("Up", "Down") if legacy else ("Up", "Down", None))
                and finite_number(record["amountUsd"]) and record["amountUsd"] == 1
                and record["noSubmission"] is True)

    def report_preflight(self, payload):
        with self.lock:
            now = self.now_fn()
            if (type(payload) is not dict or type(payload.get("schemaVersion")) is not int
                    or payload["schemaVersion"] not in (1, 2, 3)
                    or set(payload) != {1: PREFLIGHT_FIELDS, 2: PREFLIGHT_V2_FIELDS, 3: PREFLIGHT_V3_FIELDS}[payload["schemaVersion"]]
                    or type(payload["pagePeriodStart"]) is not int
                    or self._market_url_start(payload["marketUrl"]) != payload["pagePeriodStart"]
                    or not finite_number(payload["checkedAt"]) or abs(now - payload["checkedAt"]) > 3
                    or payload["navigation"] not in ("CURRENT", "ENDED", "MISMATCH")
                    or payload["ticketStatus"] not in ("PASS", "FAIL")
                    or payload["amountUsd"] is not None and (not finite_number(payload["amountUsd"]) or payload["amountUsd"] < 0)
                    or payload["selectedSide"] not in ("Up", "Down", None)
                    or type(payload["buyButtonEnabled"]) is not bool):
                raise ValueError("INVALID_PREFLIGHT_REPORT")
            if payload["schemaVersion"] >= 2 and any(payload[field] is not None and not valid_button_quote(payload[field])
                                                    for field in ("upQuoteCents", "downQuoteCents")):
                raise ValueError("INVALID_BUTTON_QUOTES")
            if payload["schemaVersion"] == 3 and (
                    payload["walletAddress"] is not None and (not isinstance(payload["walletAddress"], str)
                    or re.fullmatch(r"0x[0-9a-f]{40}", payload["walletAddress"]) is None)
                    or payload["cashUsd"] is not None and (payload["walletAddress"] is None
                    or not finite_number(payload["cashUsd"]) or payload["cashUsd"] < 0)):
                raise ValueError("INVALID_WALLET_REPORT")
            start = round_start_of(now, market_url_round(payload["marketUrl"])[0])
            if (payload["pagePeriodStart"] > start
                    or payload["navigation"] == "CURRENT" and payload["pagePeriodStart"] != start
                    or payload["navigation"] == "ENDED" and payload["pagePeriodStart"] >= start
                    or self.browser_report is not None and payload["checkedAt"] < self.browser_report["checkedAt"]):
                raise ValueError("INVALID_PREFLIGHT_MARKET_OR_TIME")
            self.browser_report = copy.deepcopy(payload)
            self.browser_received_at = now
            if payload["schemaVersion"] == 3:
                self.wallet_report = {"walletAddress": payload["walletAddress"], "cashUsd": payload["cashUsd"],
                                      "observedAt": payload["checkedAt"], "receivedAt": now,
                                      "marketUrl": payload["marketUrl"], "source": "FUTURE_PAGE"}
            source, error = self._read_source()
            return self._status(source, error, now, persist_preflight=True)

    def _preflight(self, source, source_error, now, persist=False):
        report = self.browser_report
        connected = bool(report and self.browser_received_at is not None
                         and 0 <= now - self.browser_received_at <= 5 and abs(now - report["checkedAt"]) <= 5)
        signal = self._current_signal(source, now, require_enabled=False, allow_flat=True) if not source_error and not self._stopped(source) else None
        series = self._series_at(now)
        up = report.get("upQuoteCents") if report else None
        down = report.get("downQuoteCents") if report else None
        preferred = higher_button_side(up, down)
        side_matches = bool(preferred and connected and report["selectedSide"] == preferred)
        reasons = [self.preflight_error] if self.preflight_error else []
        if source_error:
            reasons.append(source_error)
        if self._stopped(source):
            reasons.append("STOP_FILE_PRESENT")
        if not connected:
            reasons.append("BROWSER_NOT_CONNECTED")
        else:
            if report["navigation"] != "CURRENT" or market_url_round(report["marketUrl"]) != (series, self._start(now)):
                reasons.append("MARKET_NOT_CURRENT")
            if report["ticketStatus"] != "PASS":
                reasons.append("TICKET_CHECK_FAILED")
            if report["amountUsd"] != 1:
                reasons.append("AMOUNT_NOT_ONE_USD")
            if not report["buyButtonEnabled"]:
                reasons.append("BUY_BUTTON_DISABLED")
            if up is None or down is None:
                reasons.append("BUTTON_QUOTES_UNAVAILABLE")
            elif preferred is None:
                reasons.append("BUTTON_QUOTES_TIED")
            if not side_matches:
                reasons.append("SIDE_MISMATCH")
            window = entry_bounds(signal["period_start"], series, now) if signal else None
            if signal and not (window and window[0] <= report["checkedAt"] < window[1]):
                reasons.append("BROWSER_CHECK_OUTSIDE_ENTRY")
        if not signal:
            reasons.append("SIGNAL_NOT_FRESH")
        if not reasons and persist and (series, signal["period_start"]) not in self.preflight_seen:
            record = {"periodStart": signal["period_start"], "checkedAt": report["checkedAt"],
                      "marketUrl": report["marketUrl"], "signalSide": signal["side"],
                      "amountUsd": 1, "noSubmission": True, "schemaVersion": 2,
                      "selectionSource": "HIGHER_BUTTON_PRICE", "upQuoteCents": up, "downQuoteCents": down,
                      "preferredSide": preferred}
            try:
                ledger_path = self.state_dir / "preflight.jsonl"
                first_write = not ledger_path.exists()
                with ledger_path.open("a", encoding="utf-8") as ledger:
                    ledger.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
                    ledger.flush()
                    os.fsync(ledger.fileno())
                if first_write:
                    descriptor = os.open(self.state_dir, os.O_RDONLY)
                    try:
                        os.fsync(descriptor)
                    finally:
                        os.close(descriptor)
                self.preflight_seen.add((series, record["periodStart"]))
                self.last_preflight_pass = record
            except OSError:
                self.preflight_error = "PREFLIGHT_LEDGER_WRITE_FAILED"
                self.last_preflight_pass = None
                reasons.append(self.preflight_error)
        result = "READ_ONLY_READY" if not reasons else (
            "WAITING_BROWSER" if not connected and not self.preflight_error and not source_error and not self._stopped(source) else "BLOCKED"
        )
        return {"mode": "READ_ONLY", "noSubmission": True, "browserConnected": connected,
                "checkedAt": report["checkedAt"] if report else None, "receivedAt": self.browser_received_at,
                "marketUrl": report["marketUrl"] if report else None,
                "pagePeriodStart": report["pagePeriodStart"] if report else None,
                "navigation": report["navigation"] if report else "UNKNOWN",
                "ticketStatus": report["ticketStatus"] if report else "UNKNOWN",
                "amountUsd": report["amountUsd"] if report else None,
                "selectedSide": report["selectedSide"] if report else None,
                "buyButtonEnabled": report["buyButtonEnabled"] if report else False,
                "upQuoteCents": up, "downQuoteCents": down, "preferredSide": preferred,
                "selectionSource": "HIGHER_BUTTON_PRICE" if report and report["schemaVersion"] >= 2 else None,
                "signalFresh": bool(signal), "signalSide": signal["side"] if signal else None,
                "sideMatches": side_matches, "result": result, "reasons": reasons,
                "lastPassed": copy.deepcopy(self.last_preflight_pass)}

    def _save_control(self, now):
        temporary = self.state_dir / "control.json.tmp"
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump({"requestedEnabled": self.requested_enabled, "enabledAt": self.enabled_at,
                       "amountUsd": 1, "series": STRATEGIES[self.strategy], "strategy": self.strategy,
                       "updatedAt": now}, stream, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(self.state_dir / "control.json")
        descriptor = os.open(self.state_dir, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def _read_source(self):
        try:
            source = self.status_fn()
            if not isinstance(source, dict):
                return {}, "SIGNAL_SOURCE_INVALID"
            # Reject non-JSON/nonfinite upstream data before exposing it to the page.
            json.dumps(source, allow_nan=False)
            return copy.deepcopy(source), None
        except Exception:
            return {}, "SIGNAL_SOURCE_UNAVAILABLE"

    def _stopped(self, source):
        return (self.state_dir / "STOP").exists() or source.get("status") == "STOPPED"

    def _disable_for_stop(self, source, now):
        if self._stopped(source) and self.requested_enabled:
            self.requested_enabled = False
            self.enabled_at = None
            try:
                self._save_control(now)
            except OSError:
                self.storage_error = self.storage_error or "CONTROL_STATE_WRITE_FAILED"
        if self._stopped(source):
            self._revoke_preparation(now)

    def _wallet_view(self, now):
        if not self.wallet_report or self.wallet_report["walletAddress"] is None:
            return None
        fresh = 0 <= now - self.wallet_report["observedAt"] <= 15 and 0 <= now - self.wallet_report["receivedAt"] <= 15
        return {**self.wallet_report, "cashUsd": self.wallet_report["cashUsd"] if fresh else None, "fresh": fresh}

    def _status(self, source, source_error, now, persist_preflight=False):
        self._disable_for_stop(source, now)
        reasons = [self.storage_error] if self.storage_error else []
        if self._stopped(source):
            reasons.append("STOP_FILE_PRESENT")
        if source_error:
            reasons.append(source_error)
        reasons.append("EXECUTOR_NOT_CONNECTED")
        reason = reasons[0] if self.storage_error or self._stopped(source) else (
            "EXECUTOR_NOT_CONNECTED" if self.requested_enabled else "AUTO_DISABLED"
        )
        series = self._series_at(now)
        start = source.get("period_start")
        if (type(start) is not int or start % SERIES[series]["period"] != 0
                or source.get("round_series", "5m") != series):
            start = None
        return {
            "bridgeId": BRIDGE_ID, "online": True, "requestedEnabled": self.requested_enabled,
            "effectiveEnabled": False, "amountUsd": 1, "series": series, "strategy": self.strategy,
            "strategySeries": list(STRATEGY_SERIES[self.strategy]), "fourHour": self._four_hour_view(now),
            "mode": "BLOCKED" if self.requested_enabled else "DISABLED", "serverTime": now,
            "periodStart": start, "feedStatus": source.get("feed_status", "UNAVAILABLE"),
            "reason": reason, "blockReasons": reasons, "executorReady": False,
            "signal": copy.deepcopy(source.get("signal")) if isinstance(source.get("signal"), dict) else None,
            "orderCounts": {"total": len(self.records), "pending": 0, "submitted": 0,
                            "filled": 0, "failed": 0, "skipped": len(self.records)},
            "preflight": self._preflight(source, source_error, now, persist_preflight),
            "preparation": self._preparation_view(source, source_error, now),
            "wallet": self._wallet_view(now),
            "paperRegime": self._paper_regime_view(now),
        }

    def _paper_regime_view(self, now):
        if "15m" not in STRATEGY_SERIES[self.strategy]:
            return None
        try:
            return paper_summary(self.state_dir, now)
        except OSError:
            return None

    def status(self):
        with self.lock:
            source, error = self._read_source()
            return self._status(source, error, self.now_fn())

    def control(self, enabled):
        if type(enabled) is not bool:
            raise ValueError("ENABLED_MUST_BE_BOOLEAN")
        with self.lock:
            now = self.now_fn()
            source, error = self._read_source()
            self._disable_for_stop(source, now)
            if enabled and self.storage_error:
                raise ValueError(self.storage_error)
            if enabled and self._stopped(source):
                raise ValueError("STOP_FILE_PRESENT")
            if enabled and not self.requested_enabled:
                self.enabled_at = now
            elif not enabled:
                self.enabled_at = None
            self.requested_enabled = enabled
            try:
                self._save_control(now)
            except OSError:
                self.requested_enabled = False
                self.enabled_at = None
                self.storage_error = self.storage_error or "CONTROL_STATE_WRITE_FAILED"
                raise
            if not enabled:
                self._revoke_preparation(now)
            return self._status(source, error, now)

    def set_strategy(self, strategy):
        if strategy not in STRATEGIES:
            raise ValueError("UNKNOWN_STRATEGY")
        with self.lock:
            now = self.now_fn()
            source, error = self._read_source()
            if strategy != self.strategy:
                previous = self.strategy
                # A ticket being prepared for the old strategy's round is abandoned.
                self._revoke_preparation(now)
                self.strategy = strategy
                try:
                    self._save_control(now)
                except OSError:
                    self.strategy = previous
                    self.storage_error = self.storage_error or "CONTROL_STATE_WRITE_FAILED"
                    raise
            return self._status(source, error, now)

    def orders(self, page=1, size=20, status=None):
        if type(page) is not int or page < 1 or type(size) is not int or not 1 <= size <= 100:
            raise ValueError("INVALID_PAGINATION")
        if status is not None and not isinstance(status, str):
            raise ValueError("INVALID_STATUS")
        with self.lock:
            if self.storage_error in ("ORDER_LEDGER_INVALID", "ORDER_LEDGER_WRITE_FAILED"):
                raise OSError(self.storage_error)
            records = [record for record in reversed(self.records) if not status or record["status"] == status]
            offset = (page - 1) * size
            return {"list": copy.deepcopy(records[offset:offset + size]), "total": len(records), "page": page, "size": size}

    def paper(self, page=1, size=20):
        with self.lock:
            return paper_listing(self.state_dir, page, size)

    def detail(self, id):
        with self.lock:
            if self.storage_error in ("ORDER_LEDGER_INVALID", "ORDER_LEDGER_WRITE_FAILED"):
                raise OSError(self.storage_error)
            return next((copy.deepcopy(record) for record in self.records if record["id"] == id), None)

    def _current_signal(self, source, now, require_enabled=True, allow_flat=False):
        if (type(source.get("schema_version")) is not int or source["schema_version"] != 1
                or source.get("mode") != "ASSIST_ONLY" or source.get("live_enabled") is not False
                or not finite_number(source.get("amount_usd")) or source["amount_usd"] != 1
                or source.get("status") not in ("WAITING", "OBSERVING", "READY", "EXPIRED", "SKIPPED")
                or source.get("feed_status") != "CURRENT" or not finite_number(source.get("server_time"))
                or abs(now - source["server_time"]) > 3):
            return None
        series = self._series_at(now)
        start = self._start(now)
        bounds = entry_bounds(start, series, now)
        if bounds is None:
            return None
        first, last = bounds
        signal = source.get("signal")
        if (not isinstance(signal, dict) or type(source.get("period_start")) is not int or source["period_start"] != start
                or source.get("round_series", "5m") != series):
            return None
        if (not first <= now < last or type(signal.get("period_start")) is not int
                or signal["period_start"] != start or signal.get("period_end") != start + SERIES[series]["period"]
                or signal.get("id") != f"{series}:{start}" or signal.get("slug") != slug_for(start, series)
                or "side" not in signal
                or signal.get("series") != series or signal.get("price_source") != "binance_spot"
                or signal.get("open_price_source") != SERIES[series]["open_source"] or signal.get("twap_lookback_seconds") != 60
                or not finite_number(signal.get("price_observed_at"))
                or signal["price_observed_at"] > now
                or now - signal["price_observed_at"] > 5
                or require_enabled and (self.enabled_at is None or signal["price_observed_at"] < self.enabled_at)
                or not finite_number(signal.get("open_price")) or signal["open_price"] <= 0
                or not finite_number(signal.get("current_price")) or signal["current_price"] <= 0):
            return None
        expected = "Up" if signal["current_price"] > signal["open_price"] else (
            "Down" if signal["current_price"] < signal["open_price"] else None
        )
        return signal if signal.get("side") == expected and (expected in ("Up", "Down") or allow_flat and expected is None) else None

    def observe(self):
        with self.lock:
            now = self.now_fn()
            source, error = self._read_source()
            self._disable_for_stop(source, now)
            try:
                self._expire_preparation(now)
            except OSError:
                pass
            try:
                self._decide_four_hour(source, error, now)
            except OSError:
                self.preparation_error = "DECISION_LEDGER_WRITE_FAILED"
            reasons = self._preparation_reasons(source, error, now)
            paper_only = False
            track_reasons = reasons
            if reasons == ["AUTO_PREPARATION_DISABLED"]:
                # Toggle off = paper mode: decisions and the paper shadow keep
                # recording; only the preparation hand-off stays disabled.
                underlying = self._preparation_reasons(source, error, now, ignore_disabled=True)
                track_reasons = underlying
                if not underlying:
                    paper_only = True
                    reasons = []
            self._track_decision_window(now, track_reasons)
            signal = self._current_signal(source, now, require_enabled=not paper_only, allow_flat=True) if not reasons else None
            if signal:
                series = self._series_at(now)
                start = signal["period_start"]
                id = preparation_id(start, series)
                side = higher_button_side(self.browser_report["upQuoteCents"], self.browser_report["downQuoteCents"])
                decision = "PREPARE"
                if series == "15m" and id not in self.preparations:
                    decision = self.decisions.get(("15m", start))
                    if decision is None:
                        try:
                            decision = self._record_decision(start, now, side, source)
                        except OSError:
                            self.preparation_error = "DECISION_LEDGER_WRITE_FAILED"
                            decision = None
                if (decision == "PREPARE" and not paper_only and id not in self.preparations
                        and (series != "5m" or f"{BRIDGE_ID}:{start}" not in self.seen)):
                    record = {
                        "schemaVersion": 2, "id": id, "slug": signal["slug"],
                        "periodStart": start, "periodEnd": start + SERIES[series]["period"],
                        "side": side,
                        "upQuoteCents": self.browser_report["upQuoteCents"], "downQuoteCents": self.browser_report["downQuoteCents"],
                        "quoteObservedAt": self.browser_received_at, "selectionSource": "HIGHER_BUTTON_PRICE",
                        "amountUsd": 1, "createdAt": now, "expiresAt": entry_bounds(start, series, now)[1],
                        "priceObservedAt": signal["price_observed_at"], "openPrice": signal["open_price"],
                        "currentPrice": signal["current_price"], "priceSource": "binance_spot",
                        "openPriceSource": SERIES[series]["open_source"],
                        "twapLookbackSeconds": 60, "mode": "PREPARE_ONLY", "noSubmission": True,
                        "operatorAuthorized": True, "authorizationSource": "USER_REQUEST", "claimToken": None,
                        "state": "PENDING", "updatedAt": now, "claimedAt": None, "reason": None, "receipt": None,
                    }
                    try:
                        self._save_preparation(record)
                    except OSError:
                        pass
            return self._status(source, error, now, persist_preflight=True)
