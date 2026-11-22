import asyncio
import base64
import copy
import contextvars
import json
import logging
import math
import os
import random
import re
import time
import urllib.parse
from contextlib import asynccontextmanager, contextmanager
from typing import Optional, Tuple

import httpx
from playwright.async_api import async_playwright, Browser, BrowserContext, Page, Response

from bridge_metrics import metrics
from gamma_search_denials import GammaSearchDenials
from upstream_cooldown import UpstreamAccessDeferred, UpstreamCooldown

logger = logging.getLogger(__name__)

_EVALUATE_ARG_MISSING = object()


class LastMilePriceDriftError(RuntimeError):
    def __init__(
        self,
        signal_price: float,
        quoted_price: float,
        max_price_drift: float,
    ):
        self.signal_price = signal_price
        self.quoted_price = quoted_price
        self.drift = quoted_price - signal_price
        self.max_price_drift = max_price_drift
        super().__init__(
            "Last-mile price drift blocked BUY before submit: "
            f"signal={signal_price:.4f} quoted={quoted_price:.4f} "
            f"drift={self.drift:.4f} max={max_price_drift:.4f}"
        )


class PolymtradeExecutor:
    def __init__(self):
        self.playwright = None
        self.browser: Optional[Browser] = None
        self.context: Optional[BrowserContext] = None
        self._default_page: Optional[Page] = None
        self._page_override: contextvars.ContextVar[Optional[Page]] = contextvars.ContextVar(
            f"polymtrade_page_{id(self)}",
            default=None,
        )
        self.portfolio_page: Optional[Page] = None
        self.base_url = os.getenv("POLYMTRADE_URL", "https://polym.trade")
        self.proxy = os.getenv("BROWSER_PROXY", "").strip() or None  # e.g. http://host.docker.internal:7890
        self.profile_dir = os.path.abspath(os.getenv("BROWSER_PROFILE_DIR", "./browser_profile"))
        self.headless = os.getenv("HEADLESS", "false").lower() == "true"
        self.last_error: Optional[str] = None
        self._ready = False
        self._logged_in = False
        self._last_portfolio_synced_at: int = 0
        self._portfolio_snapshot_cache: Optional[dict] = None
        self._portfolio_snapshot_cached_at: float = 0.0
        self._portfolio_access_error: Optional[dict] = None
        self._portfolio_access_retry_at: float = 0.0
        # /portfolio is polled by both the backend synchronizer and the UI. Keep
        # one completed snapshot briefly so those readers do not repeatedly
        # reload the headed Polymtrade page.
        self._portfolio_snapshot_cache_ttl_seconds = max(
            0.0,
            float(os.getenv("BRIDGE_PORTFOLIO_SNAPSHOT_CACHE_TTL_SECONDS", "180")),
        )
        self._cached_wallet_address: Optional[str] = None
        self._cached_wallet_at: int = 0
        # Wallet address changes rarely; cache aggressively to keep /account fast
        # and avoid blocking behind /portfolio scrapes.
        self._wallet_cache_ttl_ms: int = 300000
        self._position_metadata_cache: dict[str, tuple[float, dict]] = {}
        self._position_metadata_inflight: dict[str, asyncio.Task] = {}
        self._metadata_cache_ttl_seconds = 21600.0
        self._metadata_negative_cache_ttl_seconds = 300.0
        self._metadata_cache_max_entries = 2048
        self._event_cache: dict[str, tuple[float, Tuple[str, str]]] = {}
        self._event_inflight: dict[str, asyncio.Task] = {}
        self._event_cache_ttl_seconds = 21600.0
        self._event_cache_max_entries = 2048
        self._http_client: Optional[httpx.AsyncClient] = None
        self._gamma_query_cache: dict[tuple, tuple] = {}
        self._gamma_query_inflight: dict[tuple, asyncio.Task] = {}
        self._gamma_request_lock = asyncio.Lock()
        self._gamma_next_request_at = 0.0
        self._navigation_lock = asyncio.Lock()
        self._next_navigation_at = 0.0
        # Human browsing is never metronome-exact. Jitter the shared navigation
        # cadence so repeated portfolio reads do not arrive at fixed intervals.
        self._navigation_jitter_enabled = (
            os.getenv("BRIDGE_NAVIGATION_JITTER_ENABLED", "true").lower() == "true"
        )
        self._upstream_cooldown = UpstreamCooldown(os.path.join(self.profile_dir, ".polyhermes-upstream-cooldowns.json"))
        self._gamma_search_denials = GammaSearchDenials(os.path.join(self.profile_dir, ".polyhermes-gamma-search-denials.json"))
        self._portfolio_page_idle_close_seconds = float(
            os.getenv("BRIDGE_PORTFOLIO_PAGE_IDLE_CLOSE_SECONDS", "120")
        )
        self._short_cycle_page_ready_timeout_seconds = float(
            os.getenv("BRIDGE_SHORT_CYCLE_PAGE_READY_TIMEOUT_SECONDS", "6")
        )
        self._short_cycle_buy_page_ready_timeout_seconds = float(
            os.getenv("BRIDGE_SHORT_CYCLE_BUY_PAGE_READY_TIMEOUT_SECONDS", "1.5")
        )
        self._short_cycle_page_ready_poll_seconds = float(
            os.getenv("BRIDGE_SHORT_CYCLE_PAGE_READY_POLL_SECONDS", "0.15")
        )
        self._short_cycle_target_visible_timeout_seconds = float(
            os.getenv("BRIDGE_SHORT_CYCLE_TARGET_VISIBLE_TIMEOUT_SECONDS", "2.5")
        )
        self._short_cycle_event_url_timeout_seconds = float(
            os.getenv("BRIDGE_SHORT_CYCLE_EVENT_URL_TIMEOUT_SECONDS", "2")
        )
        self._short_cycle_dialog_detect_timeout_seconds = float(
            os.getenv("BRIDGE_SHORT_CYCLE_DIALOG_DETECT_TIMEOUT_SECONDS", "1.25")
        )
        self._short_cycle_confirm_timeout_seconds = float(
            os.getenv("BRIDGE_SHORT_CYCLE_CONFIRM_TIMEOUT_SECONDS", "1.25")
        )
        self._short_cycle_submit_button_timeout_seconds = float(
            os.getenv("BRIDGE_SHORT_CYCLE_SUBMIT_BUTTON_TIMEOUT_SECONDS", "2")
        )
        self._short_cycle_post_outcome_settle_seconds = float(
            os.getenv("BRIDGE_SHORT_CYCLE_POST_OUTCOME_SETTLE_SECONDS", "0.15")
        )
        self._short_cycle_retry_navigation_settle_seconds = float(
            os.getenv("BRIDGE_SHORT_CYCLE_RETRY_NAVIGATION_SETTLE_SECONDS", "0.25")
        )
        self._short_cycle_portfolio_row_settle_seconds = float(
            os.getenv("BRIDGE_SHORT_CYCLE_PORTFOLIO_ROW_SETTLE_SECONDS", "0.35")
        )
        self._short_cycle_buy_attempts = max(
            1,
            int(os.getenv("BRIDGE_SHORT_CYCLE_BUY_ATTEMPTS", "3")),
        )
        self._short_cycle_sell_dialog_attempts = max(
            1,
            int(os.getenv("BRIDGE_SHORT_CYCLE_SELL_DIALOG_ATTEMPTS", "2")),
        )
        self._portfolio_page_idle_close_task: Optional[asyncio.Task] = None
        self._portfolio_page_last_used_at: float = 0.0
        self._portfolio_render_failures = 0
        self._portfolio_render_unhealthy_after = 2

    @property
    def page(self) -> Optional[Page]:
        return self._page_override.get() or self._default_page

    @page.setter
    def page(self, value: Optional[Page]):
        self._default_page = value

    @contextmanager
    def _page_scope(self, page: Page):
        token = self._page_override.set(page)
        try:
            yield
        finally:
            self._page_override.reset(token)

    @asynccontextmanager
    async def _http_client_context(self):
        if self._http_client is None or self._http_client.is_closed:
            # Gamma/CLOB requests pass through the local proxy. Reusing an idle
            # proxy connection can leave metadata resolution stuck until the
            # request timeout, so each completed request gets a fresh connection.
            limits = httpx.Limits(max_connections=20, max_keepalive_connections=0)
            transport = httpx.AsyncHTTPTransport(proxy=self.proxy, limits=limits)
            self._http_client = httpx.AsyncClient(
                transport=transport,
                timeout=20.0,
                trust_env=False,
            )
        yield self._http_client

    async def _close_http_client(self):
        if self._http_client and not self._http_client.is_closed:
            await self._http_client.aclose()

    async def start(self):
        """Start browser and load Polymtrade."""
        try:
            # Ensure profile directory exists
            os.makedirs(self.profile_dir, exist_ok=True)
            logger.info(f"Using browser profile: {self.profile_dir}")

            self.playwright = await async_playwright().start()

            browser_args = [
                "--disable-blink-features=AutomationControlled",
                "--disable-infobars",
                "--disable-dev-shm-usage",
                "--no-sandbox",
            ]
            if self.proxy:
                browser_args.append(f"--proxy-server={self.proxy}")

            # Use persistent context to keep login session.
            # ignore_default_args removes Playwright's --enable-automation flag,
            # which often triggers OAuth "browser or app may not be secure" errors.
            # Do not override the User-Agent by default: a spoofed UA that does
            # not match the real Chromium version/platform (sec-ch-ua) is a
            # strong bot signal for upstream protection. BROWSER_USER_AGENT can
            # restore an explicit UA if one is ever needed again.
            launch_options = dict(
                headless=self.headless,
                args=browser_args,
                ignore_default_args=["--enable-automation"],
                viewport={"width": 1280, "height": 900},
            )
            user_agent = os.getenv("BROWSER_USER_AGENT", "").strip()
            if user_agent:
                launch_options["user_agent"] = user_agent
            self.context = await self.playwright.chromium.launch_persistent_context(
                self.profile_dir,
                **launch_options,
            )

            restored_pages = list(self.context.pages)
            self.page = restored_pages[0] if restored_pages else await self.context.new_page()
            for extra_page in restored_pages[1:]:
                try:
                    await extra_page.close()
                except Exception as close_error:
                    logger.debug(f"Could not close restored browser page: {close_error}")
            await self._goto_with_retry(self.base_url, max_retries=4, timeout_ms=60000)
            # Give dynamic content / websockets a moment to settle
            await self._recover_stale_app_shell_after_settle(
                self.base_url,
                wait_until="domcontentloaded",
                timeout_ms=60000,
                settle_seconds=3,
            )

            logger.info(f"Loaded {self.base_url}")

            # Check if already logged in (look for balance or wallet button)
            self._logged_in = await self._detect_login_state_with_app_recovery()
            if self._logged_in:
                logger.info("Already logged in to Polymtrade")
            else:
                logger.warning("Not logged in. Please login manually via the browser window.")

            self._ready = True

        except UpstreamAccessDeferred as e:
            # A provider rejection is not a dead browser. Keep the original
            # profile and the visible page available; never restart to retry it.
            self.last_error = str(e)
            self._ready = self.context is not None and self.page is not None
            if not self._ready:
                raise
            self._logged_in = await self._detect_login_state(timeout=500)
            logger.warning("Startup deferred by upstream protection; browser/auth profile retained: %s", e)
        except Exception as e:
            self.last_error = str(e)
            logger.exception(f"Failed to start executor: {e}")
            raise

    async def stop(self):
        if self.context:
            try:
                await self.context.close()
            except Exception as e:
                message = str(e).lower()
                if "target page" in message or "context or browser has been closed" in message:
                    logger.info(f"Browser context already closed during shutdown: {e}")
                else:
                    raise
            finally:
                self.context = None
                self.page = None
                self.portfolio_page = None
                self._cancel_portfolio_page_idle_close()
        if self.playwright:
            try:
                await self.playwright.stop()
            finally:
                self.playwright = None
        await self._close_http_client()
        self._ready = False

    def is_ready(self) -> bool:
        if not self._ready or self.page is None or self.context is None:
            return False
        try:
            if self.page.is_closed():
                return False
            return bool(self.context.pages)
        except Exception as e:
            logger.warning(f"Browser readiness check failed: {e}")
            return False

    def browser_diagnostics(self) -> dict:
        """Return cheap page-level diagnostics without navigating or reading DOM."""
        page_infos = []
        try:
            pages = list(self.context.pages) if self.context else []
        except Exception as e:
            return {"page_count": None, "error": str(e)}

        for page in pages:
            try:
                page_infos.append({
                    "url": page.url,
                    "closed": page.is_closed(),
                    "role": (
                        "portfolio"
                        if page is self.portfolio_page
                        else "default"
                        if page is self._default_page
                        else "other"
                    ),
                })
            except Exception as e:
                page_infos.append({"url": None, "closed": None, "role": "unknown", "error": str(e)})

        return {
            "page_count": len(pages),
            "default_page_closed": self._default_page.is_closed() if self._default_page else None,
            "portfolio_page_closed": self.portfolio_page.is_closed() if self.portfolio_page else None,
            "portfolio_render_failures": self._portfolio_render_failures,
            "pages": page_infos,
        }

    def _record_portfolio_render_result(self, rendered: bool) -> None:
        if rendered:
            self._portfolio_render_failures = 0
            return
        self._portfolio_render_failures += 1
        if self._portfolio_render_failures == self._portfolio_render_unhealthy_after:
            logger.error(
                "Portfolio page failed to render %s consecutive times; portfolio data is degraded",
                self._portfolio_render_failures,
            )

    async def close_known_unmanaged_pages(self) -> int:
        """Close browser tabs that are known to be unrelated to execution."""
        if not self.context:
            return 0

        closed_count = 0
        for page in list(self.context.pages):
            if page is self._default_page or page is self.portfolio_page:
                continue
            try:
                hostname = urllib.parse.urlparse(page.url).hostname or ""
                if hostname != "docs.polym.trade":
                    continue
                await page.close()
                closed_count += 1
                logger.info("Closed unmanaged Polymtrade docs browser page")
            except Exception as e:
                logger.debug(f"Could not close unmanaged browser page: {e}")
        return closed_count

    def is_logged_in(self) -> bool:
        return self._logged_in

    def trading_readiness(self) -> dict:
        """Cheap local readiness; never navigate, clear auth or accept stale DOM."""
        now = time.time()
        reasons = []
        if not self.is_ready():
            reasons.append("executor_not_ready")
        if not self.is_logged_in():
            reasons.append("not_logged_in")
        if self._portfolio_access_error:
            reasons.append("portfolio_unavailable")
        restrictions = []
        for host in (urllib.parse.urlsplit(self.base_url).hostname, "gamma-api.polymarket.com"):
            entry = self._upstream_cooldown.entries.get(host)
            if entry and now < entry["retry_at"]:
                reasons.append(f"upstream_http_{entry['status']}")
                restrictions.append({"host": host, "status": entry["status"],
                                     "retry_at": entry["retry_at"], "failures": entry["failures"],
                                     "mitigation": entry.get("mitigation"),
                                     "manual_action_required": entry.get("mitigation") in ("challenge", "deny") or entry["failures"] >= 5})
        age = now * 1000 - self.last_portfolio_synced_at if self.last_portfolio_synced_at else None
        if age is None:
            reasons.append("portfolio_missing")
        elif age < 0 or age > 300000:
            reasons.append("portfolio_stale")
        return {"trading_ready": not reasons, "trading_block_reasons": reasons,
                "portfolio_age_seconds": round(age / 1000, 1) if age is not None else None,
                "upstream_restrictions": restrictions}

    @property
    def last_portfolio_synced_at(self) -> int:
        return self._last_portfolio_synced_at

    @property
    def cached_wallet_address(self) -> Optional[str]:
        """Return the last known wallet address without navigating.

        Suitable for callers that need a quick snapshot and should not block on
        page navigation (e.g. the /account endpoint while /portfolio is scraping).
        """
        if self._cached_wallet_address and (time.time() * 1000 - self._cached_wallet_at) < self._wallet_cache_ttl_ms:
            return self._cached_wallet_address
        return None

    async def _detect_login_state(self, timeout: int = 5000) -> bool:
        """Detect if user is logged in by looking for wallet/balance elements."""
        try:
            # Fast path: reading the body once is cheaper and works across
            # English/Chinese UI without waiting on one selector at a time.
            try:
                body_text = await self.page.inner_text("body", timeout=min(timeout, 3000))
                markers = ["0x", "pUSD", "USDC", "Balance", "Portfolio", "Deposit", "Withdraw",
                           "余额", "投资组合", "充值", "提现"]
                if any(token in body_text for token in markers):
                    return True
            except Exception:
                pass

            # Indicators of logged-in state on Polymtrade (English + Chinese UI)
            selectors = [
                "text=Portfolio",
                "text=Balance",
                "text=Deposit",
                "text=Withdraw",
                "text=Sign out",
                "text=Log out",
                "text=投资组合",   # Portfolio (zh)
                "text=余额",       # Balance (zh)
                "text=充值",       # Deposit (zh)
                "text=提现",       # Withdraw (zh)
                "[data-testid='wallet-button']",
                "[data-testid='balance']",
                ".balance-amount",
                "button:has-text('0x')",
            ]
            selector_timeout = min(timeout, 500)
            for selector in selectors:
                try:
                    await self.page.wait_for_selector(selector, timeout=selector_timeout, state="visible")
                    return True
                except Exception:
                    continue

            return False
        except Exception as e:
            logger.warning(f"Login detection error: {e}")
            return False

    async def _detect_login_state_with_app_recovery(self) -> bool:
        """Retry login detection after recovering a late-rendered error shell."""
        if await self._detect_login_state():
            return True
        recovered = await self._recover_stale_app_shell(
            self.base_url,
            wait_until="domcontentloaded",
            timeout_ms=60000,
        )
        if not recovered:
            return False
        await asyncio.sleep(3)
        return await self._detect_login_state()

    async def refresh_login_state(self):
        """Re-evaluate login state without restarting the browser."""
        if not self.page:
            self._logged_in = False
            return self._logged_in
        self._logged_in = await self._detect_login_state()
        if self._logged_in:
            logger.info("Login state refreshed: logged in")
        else:
            logger.warning("Login state refreshed: not logged in")
        return self._logged_in

    async def get_wallet_address(self) -> Optional[str]:
        """Extract the currently logged-in wallet address from the portfolio page."""
        cached_address = self.cached_wallet_address
        if cached_address:
            return cached_address
        if not self.page or not self._logged_in:
            return None
        page = await self._ensure_portfolio_page()
        if not page:
            return None
        try:
            with self._page_scope(page):
                await self._goto_with_retry(f"{self.base_url}/portfolio", max_retries=5, timeout_ms=30000)
                await asyncio.sleep(1)
                text = await self.page.inner_text("body", timeout=5000)
                ref_match = re.search(r'[?&]ref=(0x[a-fA-F0-9]{40})', text)
                if ref_match:
                    address = ref_match.group(1).lower()
                    self._cached_wallet_address = address
                    self._cached_wallet_at = int(time.time() * 1000)
                    return address
                addresses = re.findall(r'0x[a-fA-F0-9]{40}', text)
                if addresses:
                    address = addresses[0].lower()
                    self._cached_wallet_address = address
                    self._cached_wallet_at = int(time.time() * 1000)
                    return address
                return None
        except Exception as e:
            logger.warning(f"Failed to extract wallet address: {e}")
            return None
        finally:
            self._schedule_portfolio_page_idle_close()

    async def click_by_text(self, text: str) -> dict:
        """Click the first element containing the given text and return page info."""
        if not self.page:
            return {"error": "page not initialized"}
        try:
            selector = f"text={text}"
            await self.page.click(selector, timeout=5000)
            await asyncio.sleep(2)
            return await self.debug_info()
        except Exception as e:
            return {"error": str(e)}

    async def click_selector(self, selector: str) -> dict:
        """Click the first element matching a CSS selector and return page info."""
        if not self.page:
            return {"error": "page not initialized"}
        try:
            await self.page.click(selector, timeout=5000)
            await asyncio.sleep(2)
            return await self.debug_info()
        except Exception as e:
            return {"error": str(e)}

    async def navigate_to(self, url: str) -> dict:
        """Navigate to an arbitrary URL and return page info."""
        if not self.page:
            return {"error": "page not initialized"}
        try:
            await self._goto_with_retry(url, max_retries=4, timeout_ms=60000)
            await asyncio.sleep(2)
            return await self.debug_info()
        except Exception as e:
            return {"error": str(e)}

    async def eval_js(self, expression: str):
        """Evaluate an arbitrary JS expression in the page context."""
        if not self.page:
            return {"error": "page not initialized"}
        try:
            result = await self.page.evaluate(expression)
            return {"result": result}
        except Exception as e:
            return {"error": str(e)}

    @staticmethod
    def _is_navigation_race_error(error: Exception) -> bool:
        text = str(error).lower()
        return (
            "execution context was destroyed" in text
            or "most likely because of a navigation" in text
            or "target page, context or browser has been closed" in text
            or "page closed during navigation" in text
        )

    async def _wait_after_navigation_race(self, label: str, attempt: int) -> None:
        """Give a page that is mid-navigation a short chance to settle."""
        if not self.page:
            raise RuntimeError(f"{label}: page not initialized during navigation retry")
        is_closed = getattr(self.page, "is_closed", None)
        if callable(is_closed) and is_closed():
            raise RuntimeError(f"{label}: page closed during navigation retry")
        try:
            await self.page.wait_for_load_state("domcontentloaded", timeout=5000)
        except Exception as e:
            logger.debug(f"{label}: wait_for_load_state after navigation race failed: {e}")
        await asyncio.sleep(0.25 + attempt * 0.25)

    async def _evaluate_with_navigation_retry(
        self,
        expression: str,
        arg=_EVALUATE_ARG_MISSING,
        *,
        max_retries: int = 3,
        label: str = "page.evaluate",
    ):
        """Evaluate JS and retry transient navigation context loss."""
        last_error = None
        for attempt in range(max_retries):
            try:
                if arg is _EVALUATE_ARG_MISSING:
                    return await self.page.evaluate(expression)
                return await self.page.evaluate(expression, arg)
            except Exception as e:
                last_error = e
                if not self._is_navigation_race_error(e):
                    raise
                if attempt >= max_retries - 1:
                    break
                logger.warning(
                    f"{label} hit navigation race (attempt {attempt + 1}/{max_retries}); retrying: {e}"
                )
                await self._wait_after_navigation_race(label, attempt)
        raise RuntimeError(
            f"{label}: navigation race persisted after {max_retries} attempts: {last_error}"
        ) from last_error

    async def _evaluate_handle_with_navigation_retry(
        self,
        expression: str,
        arg=_EVALUATE_ARG_MISSING,
        *,
        max_retries: int = 3,
        label: str = "page.evaluate_handle",
    ):
        """Evaluate JS handle and retry transient navigation context loss."""
        last_error = None
        for attempt in range(max_retries):
            try:
                if arg is _EVALUATE_ARG_MISSING:
                    return await self.page.evaluate_handle(expression)
                return await self.page.evaluate_handle(expression, arg)
            except Exception as e:
                last_error = e
                if not self._is_navigation_race_error(e):
                    raise
                if attempt >= max_retries - 1:
                    break
                logger.warning(
                    f"{label} hit navigation race (attempt {attempt + 1}/{max_retries}); retrying: {e}"
                )
                await self._wait_after_navigation_race(label, attempt)
        raise RuntimeError(
            f"{label}: navigation race persisted after {max_retries} attempts: {last_error}"
        ) from last_error

    async def _ensure_portfolio_page(self) -> Optional[Page]:
        self._cancel_portfolio_page_idle_close()
        if self.portfolio_page and not self.portfolio_page.is_closed():
            self._portfolio_page_last_used_at = time.monotonic()
            return self.portfolio_page
        if not self.context:
            return self.page
        self.portfolio_page = await self.context.new_page()
        self._portfolio_page_last_used_at = time.monotonic()
        return self.portfolio_page

    def _cancel_portfolio_page_idle_close(self) -> None:
        task = self._portfolio_page_idle_close_task
        if task and not task.done():
            task.cancel()
        self._portfolio_page_idle_close_task = None

    def _schedule_portfolio_page_idle_close(self) -> None:
        if self._portfolio_page_idle_close_seconds <= 0 or not self.portfolio_page:
            return
        self._portfolio_page_last_used_at = time.monotonic()
        self._cancel_portfolio_page_idle_close()
        self._portfolio_page_idle_close_task = asyncio.create_task(
            self._close_portfolio_page_after_idle(
                self.portfolio_page,
                self._portfolio_page_last_used_at,
            )
        )

    async def _close_portfolio_page_after_idle(self, page: Page, last_used_at: float) -> None:
        try:
            await asyncio.sleep(self._portfolio_page_idle_close_seconds)
            if page is not self.portfolio_page:
                return
            if self._portfolio_page_last_used_at != last_used_at:
                return
            if page.is_closed():
                self.portfolio_page = None
                return
            await page.close()
            if page is self.portfolio_page:
                self.portfolio_page = None
            logger.info("Closed idle portfolio page after %.1fs", self._portfolio_page_idle_close_seconds)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.warning(f"Failed to close idle portfolio page: {e}")
        finally:
            if asyncio.current_task() is self._portfolio_page_idle_close_task:
                self._portfolio_page_idle_close_task = None

    async def get_portfolio_balance(self) -> Optional[float]:
        page = await self._ensure_portfolio_page()
        if not page:
            return None
        try:
            with self._page_scope(page):
                return await self._get_usdc_balance()
        finally:
            self._schedule_portfolio_page_idle_close()

    async def _fetch_positions_via_data_api(self, scraped: dict) -> Optional[dict]:
        """Last-resort holdings from Polymarket's data-api when the page scrape drops rows.

        The scrape and the API read the same wallet's public positions, so a clean API
        payload is at least as authoritative as the page. Two guards keep this
        fail-closed: the payload must map completely (any unusable row voids it), and
        it must cover every holding the scrape did see — conflicting evidence means
        we keep the deferral instead of trading on unknown holdings.
        """
        wallet = self.cached_wallet_address
        if not wallet:
            return None
        try:
            async with self._http_client_context() as client:
                response = await client.get(DATA_API_POSITIONS_URL, params={"user": wallet, "limit": 500})
            if response.status_code != 200:
                logger.warning("data-api positions fallback HTTP %s", response.status_code)
                return None
            positions = parse_data_api_positions(response.json())
        except Exception as e:
            logger.warning("data-api positions fallback failed: %s: %s", type(e).__name__, e)
            return None
        if not positions:
            # An empty list either means an unusable payload or a claim of zero holdings
            # that contradicts the scrape's dropped rows; neither is safe to trade on.
            logger.warning("data-api positions fallback returned no usable positions")
            return None
        scraped_titles = {p.get("marketTitle") for p in scraped.get("positions", [])}
        missing = [t for t in scraped_titles if t and not any(p["marketTitle"] == t for p in positions)]
        if missing:
            logger.warning("data-api fallback conflicts with scrape, missing: %s", missing[:3])
            return None
        synced_at = int(time.time() * 1000)
        self._last_portfolio_synced_at = synced_at
        redeemable = [p for p in positions if p.get("redeemable")]
        logger.warning("Page scrape incomplete; using data-api positions fallback (%d positions)", len(positions))
        return {
            "positions": positions,
            "synced_at": synced_at,
            "wallet_address": wallet,
            "portfolio_complete": True,
            "empty_state_confirmed": False,
            "positions_source": "data_api_fallback",
            "pending_redeem_value": sum(float(p.get("quantity") or 0) for p in redeemable),
            "redeemable_position_count": len(redeemable),
            "redeem_valuation_status": "COMPLETE",
        }

    async def fetch_portfolio_positions(self, *, force_refresh: bool = False) -> dict:
        # Fresh execution reads must not bypass an upstream access-denial cooldown
        # or fall back to an old, previously complete holdings snapshot.
        await self._complete_retained_portfolio_challenge()
        try:
            self._upstream_cooldown.check(f"{self.base_url}/portfolio")
        except UpstreamAccessDeferred as e:
            return self._defer_portfolio_read(
                {"error": str(e), "upstream_http_status": e.status, "positions": []},
                retry_at=e.retry_at,
            )
        if self._portfolio_access_error and time.monotonic() < self._portfolio_access_retry_at:
            return copy.deepcopy(self._portfolio_access_error)
        cached_snapshot = None if force_refresh else self._cached_portfolio_snapshot()
        if cached_snapshot:
            return cached_snapshot

        page = await self._ensure_portfolio_page()
        if not page:
            return {"error": "page not initialized"}
        try:
            with self._page_scope(page):
                result = await self._fetch_portfolio_positions_on_active_page()
            if result.get("portfolio_page_closed"):
                logger.warning("Portfolio page closed during scrape; recreating it immediately")
                try:
                    await page.close()
                except Exception as close_error:
                    logger.debug(f"Could not close crashed portfolio page: {close_error}")
                if page is self.portfolio_page:
                    self.portfolio_page = None
                fresh_page = await self._ensure_portfolio_page()
                if not fresh_page:
                    return self._defer_portfolio_read(result)
                with self._page_scope(fresh_page):
                    result = await self._fetch_portfolio_positions_on_active_page()
                if result.get("portfolio_page_closed"):
                    result = self._defer_portfolio_read(result)
            if result.get("error") or result.get("portfolio_complete") is not False:
                self._cache_portfolio_snapshot(result)
                return result

            logger.warning("Portfolio page returned an incomplete shell; retrying with a fresh page")
            try:
                await page.close()
            except Exception as e:
                logger.debug(f"Could not close incomplete portfolio page: {e}")
            if page is self.portfolio_page:
                self.portfolio_page = None

            fresh_page = await self._ensure_portfolio_page()
            if not fresh_page:
                return result
            with self._page_scope(fresh_page):
                result = await self._fetch_portfolio_positions_on_active_page()
                if result.get("portfolio_complete") is False and not result.get("error"):
                    fallback = await self._fetch_positions_via_data_api(result)
                    result = fallback if fallback is not None else self._defer_portfolio_read(result)
            self._cache_portfolio_snapshot(result)
            return result
        finally:
            self._schedule_portfolio_page_idle_close()

    async def _complete_retained_portfolio_challenge(self) -> None:
        """Observe a late official completion without navigating or using old holdings."""
        url = f"{self.base_url}/portfolio"
        entry = self._upstream_cooldown.entries.get(urllib.parse.urlsplit(url).hostname, {})
        page = self.portfolio_page
        if (entry.get("status") != 429 or entry.get("mitigation") != "challenge"
                or time.time() >= entry.get("retry_at", 0) or not page or page.is_closed()):
            return
        try:
            navigation = await page.evaluate("""() => {
                const n = performance.getEntriesByType('navigation')[0];
                if (!n) return null;
                const text = (document.body?.innerText || '').toLowerCase();
                return {url:n.name, status:n.responseStatus, started_at:performance.timeOrigin/1000,
                    transfer_size:n.transferSize, main_frame:window === window.top,
                    from_service_worker:!!navigator.serviceWorker.controller || n.workerStart > 0,
                    checkpoint_visible:document.title.toLowerCase().includes('security checkpoint') ||
                        text.includes('failed to verify your browser') || text.includes('verifying your browser')};
            }""")
            if not isinstance(navigation, dict) or navigation.get("checkpoint_visible", True) is not False:
                return
            proof = {**navigation, "denied_at": entry.get("last_denied_at")}
            if self._upstream_cooldown.complete_challenge(url, proof):
                self._portfolio_access_error = None
                self._portfolio_access_retry_at = 0.0
                self._portfolio_snapshot_cache = None
        except Exception as e:
            logger.debug("Retained portfolio challenge proof unavailable: %s", type(e).__name__)

    def _cached_portfolio_snapshot(self) -> Optional[dict]:
        if not self._portfolio_snapshot_cache or self._portfolio_snapshot_cache_ttl_seconds <= 0:
            return None
        if time.monotonic() - self._portfolio_snapshot_cached_at >= self._portfolio_snapshot_cache_ttl_seconds:
            return None
        return copy.deepcopy(self._portfolio_snapshot_cache)

    def _cache_portfolio_snapshot(self, result: dict) -> None:
        if result.get("portfolio_complete") is not True:
            return
        self._portfolio_access_error = None
        self._portfolio_access_retry_at = 0.0
        self._portfolio_snapshot_cache = copy.deepcopy(result)
        self._portfolio_snapshot_cached_at = time.monotonic()

    def _defer_portfolio_read(self, result: dict, *, retry_at: Optional[float] = None) -> dict:
        result = {**result, "portfolio_complete": False, "empty_state_confirmed": False}
        result.setdefault("error", "Portfolio snapshot incomplete; holdings unknown; retry deferred for 300s")
        self._portfolio_snapshot_cache = None
        self._portfolio_access_error = copy.deepcopy(result)
        delay = 300.0 if retry_at is None else max(0.0, retry_at - time.time())
        self._portfolio_access_retry_at = time.monotonic() + delay
        logger.warning(result["error"])
        return result

    async def _fetch_portfolio_positions_on_active_page(self) -> dict:
        """Scrape current open positions from the Polymtrade portfolio page.

        Returns a dict with {"positions": [...], "synced_at": timestamp}.
        Each position contains: marketTitle, side, quantity, currentValue,
        pnl, percentPnl, marketIcon, marketSlug, conditionId, eventSlug.
        """
        if not self.page:
            return {"error": "page not initialized"}
        try:
            response = await self._goto_with_retry(f"{self.base_url}/portfolio", max_retries=6)
            status = getattr(response, "status", None)
            if status in (401, 403, 429):
                # An HTTP rejection is not an empty/loading portfolio. Do not
                # recreate pages, clear auth state, or hammer the denied route.
                result = {
                    "error": f"Portfolio upstream HTTP {status}; holdings unknown; retry deferred for 300s",
                    "upstream_http_status": status,
                    "positions": [],
                    "portfolio_complete": False,
                    "empty_state_confirmed": False,
                }
                self._record_portfolio_render_result(False)
                return self._defer_portfolio_read(result)
            await self._select_portfolio_positions()
            rendered = await self._wait_for_portfolio_rows(timeout=12.0)
            if not rendered:
                logger.warning("Portfolio rows did not render before scrape; continuing with best effort")

            await self._scroll_portfolio_until_stable()

            js = r"""
            () => {
                const parseMoney = (s) => {
                    if (!s) return null;
                    const clean = s.replace(/,/g, '').replace(/\$/g, '');
                    const m = clean.match(/(-?[0-9]+\.?[0-9]*)/);
                    return m ? parseFloat(m[1]) : null;
                };
                const parsePercent = (s) => {
                    if (!s) return null;
                    const m = s.match(/(-?[0-9]+\.?[0-9]*)%/);
                    return m ? parseFloat(m[1]) : null;
                };
                const lis = Array.from(document.querySelectorAll(
                    'li[data-test="open-position-row"], li.flex.px-4.py-2.border-b.text-xs.items-center.cursor-pointer'
                )).filter(li => li.offsetParent !== null);

                const positions = [];
                for (const li of lis) {
                    const img = li.querySelector('img');
                    const lines = li.innerText.split(/\n/)
                        .map(t => t.trim())
                        .filter(t => t.length > 0);
                    if (lines.length < 3) continue;

                    const titleEl = li.querySelector('.font-semibold [class*="line-clamp"]') || li.querySelector('.font-semibold');
                    const sideNameEl = li.querySelector('.pos-tag__name');
                    const sharesEl = li.querySelector('.pos-shares');
                    const fieldValueEl = li.querySelector('.text-field-value');

                    const title = (titleEl && titleEl.textContent.trim()) || lines[0];
                    let currentValue = fieldValueEl ? parseMoney(fieldValueEl.textContent) : null;
                    if (currentValue == null) currentValue = parseMoney(lines[1]);
                    // Polymtrade renders this as either "Yes • 1.22 shares"
                    // or the localized "Yes • 1.22 份".  Match the bullet,
                    // not one particular language, so the live row is not
                    // discarded when the browser locale changes.
                    // v2 rows instead expose .pos-tag__name ("No") and
                    // .pos-shares ("17.4 shares") as separate elements.
                    let side = sideNameEl ? sideNameEl.textContent.trim() : '';
                    let quantity = null;
                    if (sharesEl) {
                        const sqm = sharesEl.textContent.replace(/,/g, '').match(/([0-9]+\.?[0-9]*)/);
                        if (sqm) quantity = parseFloat(sqm[1]);
                    }
                    if (!side || quantity == null) {
                        const sideQtyLine = lines.find(l => l.includes('•'));
                        if (sideQtyLine) {
                            const parts = sideQtyLine.split('•').map(t => t.trim());
                            if (!side) side = parts[0] || '';
                            if (quantity == null) {
                                const qm = (parts[1] || '').match(/([0-9]+\.?[0-9]*)/);
                                if (qm) quantity = parseFloat(qm[1]);
                            }
                        }
                    }
                    if (!side || quantity == null) {
                        for (let idx = 0; idx < lines.length; idx++) {
                            const l = lines[idx];
                            if (!side && /^(Yes|No|Up|Down)$/i.test(l)) side = l;
                            if (quantity == null) {
                                const qm = l.replace(/,/g, '').match(/^([0-9]+\.?[0-9]*)\s*(shares|份)$/i);
                                if (qm) quantity = parseFloat(qm[1]);
                            }
                        }
                    }
                    const pnlLine = lines.find(l => /^[+-]/.test(l));
                    const pnl = pnlLine ? parseMoney(pnlLine) : null;
                    const percentLine = lines.find(l => l.includes('%'));
                    let percentPnl = percentLine ? parsePercent(percentLine) : null;
                    if (percentPnl != null && pnl != null && pnl < 0 && percentPnl > 0) {
                        percentPnl = -percentPnl;
                    }

                    // Extract any link or data attributes that might contain market/event identifiers.
                    const link = li.querySelector('a[href]');
                    const href = link ? link.getAttribute('href') : null;
                    const allData = {};
                    for (const el of [li, link, img]) {
                        if (!el) continue;
                        for (const attr of el.attributes || []) {
                            if (attr.name.startsWith('data-') || attr.name.startsWith('dataTest')) {
                                allData[attr.name] = attr.value;
                            }
                        }
                    }

                    positions.push({
                        marketTitle: title,
                        side: side,
                        quantity: quantity,
                        currentValue: currentValue,
                        pnl: pnl,
                        percentPnl: percentPnl,
                        marketIcon: img ? img.src : null,
                        href: href,
                        cardData: allData,
                        redeemable: String(allData['data-redeemable'] || '').toLowerCase() === 'true',
                        _rawLines: lines,
                    });
                }
                return {
                    positions,
                    hasErrorBanner: !!document.querySelector('[data-test="portfolio-error-banner"]'),
                };
            }
            """
            snapshot = await self.page.evaluate(js)
            positions = snapshot["positions"]
            has_error_banner = snapshot.get("hasErrorBanner", False)
            self._record_portfolio_render_result(rendered and not has_error_banner)
            for position in positions:
                apply_portfolio_position_line_fallback(position)
                apply_redeemable_quantity_derivation(position)
            if has_error_banner:
                return self._defer_portfolio_read({
                    "positions": [pos for pos in positions if validate_portfolio_position(pos)],
                    "error": "Portfolio page reports a connection error; holdings unknown; retry deferred for 300s",
                })

            # Enrich with Gamma API metadata so the backend can map titles to
            # market/condition IDs and slugs without relying on its local cache.
            # Enrichments no longer navigate/click the page, so they can run concurrently.
            enrich_tasks = [self._enrich_position(pos) for pos in positions]
            enrichment_results = await asyncio.gather(*enrich_tasks, return_exceptions=True)
            for pos, meta in zip(positions, enrichment_results):
                if isinstance(meta, Exception):
                    logger.warning(f"Failed to enrich {pos.get('marketTitle')}: {type(meta).__name__}: {meta}")
                    continue
                pos.update(meta)

            # Filter out positions with missing critical fields to avoid phantom holdings.
            valid_positions = [pos for pos in positions if validate_portfolio_position(pos)]
            empty_state_confirmed = bool(rendered and not positions)
            portfolio_complete = bool(rendered and len(valid_positions) == len(positions))
            redeemable_positions = [pos for pos in valid_positions if pos.get("redeemable")]
            pending_redeem_value = sum(
                float(pos.get("quantity") or 0) for pos in redeemable_positions
            )

            synced_at = int(time.time() * 1000)
            if portfolio_complete:
                self._last_portfolio_synced_at = synced_at
            # /portfolio resolves the account address from the database. A
            # second navigation just to extract it would discard this page.
            wallet_address = self.cached_wallet_address

            return {
                "positions": valid_positions,
                "synced_at": synced_at,
                "wallet_address": wallet_address,
                "portfolio_complete": portfolio_complete,
                "empty_state_confirmed": empty_state_confirmed,
                "positions_source": "polymtrade_scrape",
                "pending_redeem_value": pending_redeem_value if portfolio_complete else None,
                "redeemable_position_count": len(redeemable_positions) if portfolio_complete else None,
                "redeem_valuation_status": "COMPLETE" if portfolio_complete else "UNKNOWN",
            }
        except UpstreamAccessDeferred as e:
            return self._defer_portfolio_read(
                {"error": str(e), "upstream_http_status": e.status, "positions": []},
                retry_at=e.retry_at,
            )
        except Exception as e:
            self._record_portfolio_render_result(False)
            if "target page, context or browser has been closed" in str(e).lower():
                logger.warning("Portfolio browser target closed during scrape: %s", e)
                return {
                    "error": str(e),
                    "positions": [],
                    "portfolio_complete": False,
                    "portfolio_page_closed": True,
                }
            logger.exception(f"Failed to fetch portfolio positions: {e}")
            return self._defer_portfolio_read({"error": str(e), "positions": []})

    async def _select_portfolio_positions(self) -> None:
        # New portfolio pages can default to History, whose rows share the
        # holdings selector. Never interpret transaction history as positions.
        # polym.trade v2 (2026-11) renders tabs as <button class="tab-strip-item"
        # data-test="portfolio-tab-positions" data-active="true">; older builds
        # used div.cursor-pointer. Accept both.
        tab = await self.page.wait_for_selector(
            '[data-test="portfolio-tab-positions"], div.cursor-pointer:text-is("Positions"), div.cursor-pointer:text-is("持仓")',
            state="visible", timeout=30000,
        )
        if not tab:
            raise RuntimeError("Portfolio positions tab missing; holdings unknown")
        tab_class = (await tab.get_attribute("class")) or ""
        tab_data_active = (await tab.get_attribute("data-active")) or ""
        if (
            "text-foreground" not in tab_class.split()
            and "active" not in tab_class.split()
            and tab_data_active != "true"
        ):
            await tab.click(timeout=3000)
        await self.page.wait_for_function(
            """() => {
                const tab = document.querySelector('[data-test="portfolio-tab-positions"]');
                if (tab) {
                    return tab.getAttribute('data-active') === 'true'
                        || tab.classList.contains('active');
                }
                return Array.from(document.querySelectorAll('div.cursor-pointer'))
                    .some(el => ['Positions', '持仓'].includes(el.textContent.trim())
                        && el.classList.contains('text-foreground'));
            }""",
            timeout=5000,
        )

    async def _scroll_portfolio_until_stable(
        self,
        max_scrolls: int = 8,
        settle_seconds: float = 0.3,
    ) -> None:
        last_state = None
        stable_samples = 0
        for _ in range(max_scrolls):
            state = await self.page.evaluate(
                """
                () => {
                    window.scrollTo(0, document.body.scrollHeight);
                    const selector = 'li[data-test="open-position-row"], li.flex.px-4.py-2.border-b.text-xs.items-center.cursor-pointer';
                    return {
                        height: document.body.scrollHeight,
                        rows: document.querySelectorAll(selector).length,
                    };
                }
                """
            )
            if state == last_state:
                stable_samples += 1
                if stable_samples >= 2:
                    return
            else:
                stable_samples = 0
                last_state = state
            if settle_seconds > 0:
                await asyncio.sleep(settle_seconds)

    async def _wait_for_portfolio_rows(self, timeout: float = 12.0) -> bool:
        """Wait until portfolio rows or an explicit empty state is rendered."""
        deadline = time.time() + timeout
        last_state = None
        js = """
        () => {
            const rowSelector = 'li[data-test="open-position-row"], li.flex.px-4.py-2.border-b.text-xs.items-center.cursor-pointer';
            const rows = Array.from(document.querySelectorAll(rowSelector))
                .filter(li => li.offsetParent !== null || li.getClientRects().length);
            const text = document.body ? (document.body.innerText || document.body.textContent || '') : '';
            const empty = /暂无持仓|没有持仓|No positions|No open positions/i.test(text);
            const portfolioVisible = text.includes('持仓') || /positions/i.test(text);
            return {count: rows.length, empty, portfolioVisible, textLength: text.length};
        }
        """
        while time.time() < deadline:
            try:
                state = await self._evaluate_with_navigation_retry(
                    js,
                    label="portfolio_rows_wait",
                    max_retries=2,
                )
                last_state = state
                if state.get("count", 0) > 0 or state.get("empty"):
                    return True
                if not state.get("portfolioVisible") and state.get("textLength", 0) == 0:
                    await asyncio.sleep(0.5)
                    continue
            except Exception as e:
                last_state = {"error": str(e)}
            await asyncio.sleep(0.5)
        logger.warning(f"Timed out waiting for portfolio rows: {last_state}")
        return False

    def _position_metadata_cache_key(self, position: dict) -> str:
        return "|".join(
            str(position.get(field) or "").strip().lower()
            for field in ("marketTitle", "conditionId", "marketSlug", "eventSlug", "href")
        )

    async def _enrich_position(self, position: dict) -> dict:
        key = self._position_metadata_cache_key(position)
        now = time.monotonic()
        cached = self._position_metadata_cache.get(key)
        if cached and cached[0] > now:
            metrics.gamma_metadata_cache_hits += 1
            return dict(cached[1])

        inflight = self._position_metadata_inflight.get(key)
        if inflight:
            metrics.gamma_metadata_cache_hits += 1
            return dict(await inflight)

        metrics.gamma_metadata_cache_misses += 1
        task = asyncio.create_task(self._resolve_position_metadata(position))
        self._position_metadata_inflight[key] = task
        try:
            metadata = await task
            ttl = (
                self._metadata_cache_ttl_seconds
                if metadata
                else self._metadata_negative_cache_ttl_seconds
            )
            self._position_metadata_cache[key] = (time.monotonic() + ttl, dict(metadata))
            while len(self._position_metadata_cache) > self._metadata_cache_max_entries:
                self._position_metadata_cache.pop(next(iter(self._position_metadata_cache)))
            return dict(metadata)
        finally:
            if self._position_metadata_inflight.get(key) is task:
                self._position_metadata_inflight.pop(key, None)

    async def _resolve_position_metadata(self, position: dict) -> dict:
        """Map a portfolio market title to conditionId/slugs.

        First tries to use identifiers already present in the scraped card
        (href, data attributes). Then searches Gamma markets/events by title.
        Enrichment is intentionally read-only; it never clicks portfolio cards,
        because the portfolio page carousel can reveal an unrelated event URL.
        """
        title = position.get("marketTitle")
        if not title:
            return {}

        # Strategy 0: use any slug/id extracted from the portfolio card.
        href = position.get("href") or ""
        event_slug = position.get("eventSlug")
        market_slug = position.get("marketSlug")
        condition_id = position.get("conditionId")

        if href:
            m = re.search(r"eventSlug=([^&]+)", href)
            if m:
                event_slug = urllib.parse.unquote(m.group(1))
            m = re.search(r"eventId=([0-9]+)", href)
            if m:
                position["eventId"] = m.group(1)

        if market_slug and not event_slug:
            try:
                markets = await self._search_gamma_markets_by_slug(market_slug)
                if markets:
                    market = self._find_market_by_title(markets, title)
                    if market:
                        event = (market.get("events") or [None])[0]
                        if event:
                            return {
                                "conditionId": market.get("conditionId"),
                                "marketSlug": market.get("slug"),
                                "eventSlug": event.get("slug"),
                            }
                    logger.info(
                        "Market slug search for %s did not contain a market matching portfolio title '%s'",
                        market_slug,
                        title,
                    )
            except Exception as e:
                logger.warning(f"Could not resolve market slug {market_slug}: {e}")

        if event_slug:
            try:
                events = await self._search_gamma_events_by_slug(event_slug)
                if events:
                    event = events[0]
                    market = self._find_event_market_by_title(event, title)
                    if market:
                        return {
                            "conditionId": market.get("conditionId"),
                            "marketSlug": market.get("slug"),
                            "eventSlug": event.get("slug"),
                        }
                    logger.info(
                        "Event slug %s did not contain a market matching portfolio title '%s'; "
                        "falling back to title search",
                        event_slug,
                        title,
                    )
            except Exception as e:
                logger.warning(f"Could not resolve event slug {event_slug}: {e}")

        for derived_event_slug in self._derive_portfolio_event_slugs(title):
            try:
                events = await self._search_gamma_events_by_slug(derived_event_slug)
                if not events:
                    continue
                event = events[0]
                market = self._find_event_market_by_title(event, title)
                if market:
                    logger.info(
                        "Enriched '%s' via derived event slug %s",
                        title,
                        derived_event_slug,
                    )
                    return {
                        "conditionId": market.get("conditionId"),
                        "marketSlug": market.get("slug"),
                        "eventSlug": event.get("slug"),
                    }
            except Exception as e:
                logger.warning(f"Could not resolve derived event slug {derived_event_slug}: {e}")

        for derived_market_slug in self._derive_portfolio_market_slugs(title):
            try:
                markets = await self._search_gamma_markets_by_slug(derived_market_slug)
                if not markets:
                    continue
                market = self._find_market_by_title(markets, title)
                if market:
                    event = (market.get("events") or [None])[0]
                    if event:
                        logger.info(
                            "Enriched '%s' via derived market slug %s",
                            title,
                            derived_market_slug,
                        )
                        return {
                            "conditionId": market.get("conditionId"),
                            "marketSlug": market.get("slug"),
                            "eventSlug": event.get("slug"),
                        }
            except Exception as e:
                logger.warning(f"Could not resolve derived market slug {derived_market_slug}: {e}")

        # Strategy 1: search Gamma markets API by title.
        try:
            markets = await self._search_gamma_markets_by_title(title)
            if markets:
                market = self._find_market_by_title(markets, title)
                if not market:
                    logger.warning(f"Gamma API did not return exact match for title: {title}")
                else:
                    event = (market.get("events") or [None])[0]
                    if event:
                        logger.info(f"Enriched '{title}' via Gamma markets title search")
                        return {
                            "conditionId": market.get("conditionId"),
                            "marketSlug": market.get("slug"),
                            "eventSlug": event.get("slug"),
                        }
        except Exception as e:
            logger.warning(f"Gamma markets title search failed for '{title}': {e}")

        # Strategy 2: search Gamma events API by title.
        try:
            events = await self._search_gamma_events_by_title(title)
            if events:
                event = next(
                    (e for e in events if e.get("title") == title),
                    events[0],
                )
                market = self._find_event_market_by_title(event, title)
                if market:
                    logger.info(f"Enriched '{title}' via Gamma events title search")
                    return {
                        "conditionId": market.get("conditionId"),
                        "marketSlug": market.get("slug"),
                        "eventSlug": event.get("slug"),
                    }
        except Exception as e:
            logger.warning(f"Gamma events title search failed for '{title}': {e}")

        logger.warning(f"Could not enrich position '{title}': exact metadata not found")
        return {}

    @staticmethod
    def _normalize_market_question(value: Optional[str]) -> str:
        if not value:
            return ""
        import unicodedata

        text = unicodedata.normalize("NFKD", str(value))
        text = "".join(char for char in text if not unicodedata.combining(char))
        text = text.lower().replace("&", " and ")
        text = re.sub(r"[^\w\u4e00-\u9fff]+", " ", text)
        return re.sub(r"\s+", " ", text).strip()

    def _find_event_market_by_title(self, event: dict, title: Optional[str]) -> Optional[dict]:
        """Return an event market only when its question matches the portfolio title.

        Portfolio list hrefs can point at the current carousel event rather than
        the individual position. Falling back to the first market in that event
        contaminates every scraped position with the same conditionId/slug and
        breaks SELL live-position matching.
        """
        target = self._normalize_market_question(title)
        if not target:
            return None
        for market in event.get("markets") or []:
            if self._normalize_market_question(market.get("question")) == target:
                return market
        return None

    def _find_market_by_title(self, markets: list, title: Optional[str]) -> Optional[dict]:
        target = self._normalize_market_question(title)
        if not target:
            return None
        for market in markets or []:
            if self._normalize_market_question(market.get("question")) == target:
                return market
        return None

    @staticmethod
    def _derive_portfolio_event_slugs(title: Optional[str]) -> list[str]:
        if not title:
            return []
        normalized = PolymtradeExecutor._normalize_market_question(title)
        group_match = re.search(
            r"^will .+ win group ([a-z]) in the 2026 fifa world cup$",
            normalized,
        )
        if group_match:
            return [f"world-cup-group-{group_match.group(1)}-winner"]
        return []

    @staticmethod
    def _derive_portfolio_market_slugs(title: Optional[str]) -> list[str]:
        if not title:
            return []
        normalized = PolymtradeExecutor._normalize_market_question(title)
        if not normalized:
            return []
        return [normalized.replace(" ", "-")]

    async def debug_inputs(self) -> dict:
        """Return all input/textarea elements on the current page."""
        if not self.page:
            return {"error": "page not initialized"}
        try:
            elements = await self.page.query_selector_all("input, textarea")
            result = []
            for el in elements:
                try:
                    outer = await el.evaluate("e => e.outerHTML")
                    result.append(outer)
                except Exception:
                    pass
            return {"url": self.page.url, "count": len(result), "inputs": result[:50]}
        except Exception as e:
            return {"error": str(e)}

    async def debug_html(self, save_path: str = "/tmp/polymtrade_page.html") -> dict:
        """Return the current page HTML source for debugging.

        The full HTML is written to save_path; the response returns the path and a sample.
        """
        if not self.page:
            return {"error": "page not initialized"}
        try:
            html = await self.page.content()
            with open(save_path, "w", encoding="utf-8") as f:
                f.write(html)
            return {
                "url": self.page.url,
                "title": await self.page.title(),
                "html_length": len(html),
                "html_path": save_path,
                "html_sample": html[:2000],
            }
        except Exception as e:
            return {"error": str(e)}

    async def debug_info(self, include_screenshot: bool = True) -> dict:
        """Return current page info and optional screenshot for debugging."""
        if not self.page:
            return {"error": "page not initialized"}
        try:
            title = await self.page.title()
            url = self.page.url
            body_text = await self.page.inner_text("body")
            result = {
                "title": title,
                "url": url,
                "text_sample": body_text[:3000],
                "text_length": len(body_text),
            }
            if include_screenshot:
                try:
                    screenshot_bytes = await self.page.screenshot(type="png", timeout=10000)
                    result["screenshot_png_base64"] = base64.b64encode(screenshot_bytes).decode("utf-8")
                except Exception as ss_err:
                    logger.warning(f"Screenshot failed: {ss_err}")
                    result["screenshot_error"] = str(ss_err)
            return result
        except Exception as e:
            logger.exception(f"Failed to collect debug info: {e}")
            return {"error": str(e)}

    async def _capture_target_market_diagnostics(
        self,
        market_slug: Optional[str],
        market_title: Optional[str],
        outcome: str,
        condition_id: Optional[str],
    ) -> None:
        """Persist the final target-market state without attempting a trade."""
        if not self.page:
            return
        safe_slug = re.sub(r"[^a-zA-Z0-9_.-]+", "_", market_slug or "unknown")
        try:
            screenshot_path = f"/tmp/trade_target_market_missing_{safe_slug}.png"
            await self.page.screenshot(path=screenshot_path)
            payload = await self._evaluate_with_navigation_retry(
                """() => {
                    const textOf = (el) => (el ? (el.innerText || el.textContent || '').trim() : '');
                    const isVisible = (el) => {
                        const rect = el.getBoundingClientRect();
                        const style = window.getComputedStyle(el);
                        return rect.width > 0 && rect.height > 0 && style.visibility !== 'hidden' && style.display !== 'none';
                    };
                    return {
                        url: window.location.href,
                        title: document.title,
                        bodyText: textOf(document.body).slice(0, 12000),
                        buttons: Array.from(document.querySelectorAll('button, [role="button"]'))
                            .filter(isVisible)
                            .slice(0, 100)
                            .map(el => ({text: textOf(el).slice(0, 160), disabled: !!el.disabled, className: el.className || ''})),
                    };
                }""",
                label="target_market_missing_diagnostics.evaluate",
            )
            if not isinstance(payload, dict):
                payload = {"diagnosticError": "target-page evaluation returned no payload"}
            payload.update({
                "marketSlug": market_slug,
                "marketTitle": market_title,
                "outcome": outcome,
                "conditionId": condition_id,
                "screenshot": screenshot_path,
            })
            snapshot_path = f"/tmp/trade_target_market_missing_{safe_slug}.json"
            with open(snapshot_path, "w", encoding="utf-8") as snapshot:
                json.dump(payload, snapshot, ensure_ascii=False)
            logger.warning("Target market diagnostics saved: %s", snapshot_path)
        except Exception as e:
            logger.warning("Failed to capture target market diagnostics: %s", e)

    async def search_markets(self, query: str) -> dict:
        """Use the Polymtrade search box to look for a market.

        Returns page info plus any market links found in the results.
        """
        if not self.page:
            return {"error": "page not initialized"}
        try:
            await self._goto_with_retry(self.base_url, wait_until="load", timeout_ms=60000)
            await asyncio.sleep(2)

            search_input = None

            # Strategy 1: direct visible search input
            search_selectors = [
                "input[placeholder='搜索市场']",
                "input[placeholder*='搜索']",
                "input[placeholder*='Search']",
                "input[type='search']",
                "[role='searchbox']",
            ]
            for sel in search_selectors:
                try:
                    search_input = await self.page.wait_for_selector(sel, timeout=2000)
                    if search_input:
                        logger.info(f"Found search input: {sel}")
                        break
                except Exception:
                    continue

            # Strategy 2: click the search trigger to open command palette
            if not search_input:
                trigger_selectors = [
                    "text=搜索市场",
                    "div:has-text('搜索市场')",
                    "button:has-text('搜索市场')",
                    "[cmdk-input]",
                ]
                for sel in trigger_selectors:
                    try:
                        await self.page.click(sel, timeout=2000)
                        logger.info(f"Clicked search trigger: {sel}")
                        await asyncio.sleep(1)
                        # Now look for an input in the opened dialog
                        for input_sel in search_selectors + ["input", "textarea", "[contenteditable='true']"]:
                            try:
                                search_input = await self.page.wait_for_selector(input_sel, timeout=2000)
                                if search_input:
                                    logger.info(f"Found input after trigger: {input_sel}")
                                    break
                            except Exception:
                                pass
                        if search_input:
                            break
                    except Exception:
                        continue

            # Strategy 3: use keyboard shortcut (Ctrl/Cmd + K)
            if not search_input:
                logger.info("Trying keyboard shortcut to open search")
                await self.page.keyboard.press("Meta+k")
                await asyncio.sleep(1)
                for input_sel in search_selectors + ["input", "textarea", "[contenteditable='true']"]:
                    try:
                        search_input = await self.page.wait_for_selector(input_sel, timeout=2000)
                        if search_input:
                            logger.info(f"Found input after Cmd+K: {input_sel}")
                            break
                    except Exception:
                        pass

            if not search_input:
                screenshot_path = "/tmp/polymtrade_search_error.png"
                try:
                    await self.page.screenshot(path=screenshot_path)
                except Exception:
                    pass
                return {
                    "error": "could not find search input",
                    "screenshot": screenshot_path,
                    "page": await self.debug_info(),
                }

            input_html = await search_input.evaluate("e => e.outerHTML")
            logger.info(f"Search input HTML: {input_html}")
            await search_input.click()
            await asyncio.sleep(0.5)
            try:
                await search_input.fill(query)
            except Exception:
                await search_input.type(query)
            # Wait for autocomplete results to render
            await asyncio.sleep(4)
            # If nothing changed, try pressing Enter as a fallback
            text_after_fill = await self.page.inner_text("body")
            if query.lower() not in text_after_fill.lower() and len(text_after_fill) < 300:
                await search_input.press("Enter")
                await asyncio.sleep(3)

            info = await self.debug_info()
            links = await self.page.eval_on_selector_all(
                "a[href*='/event/'], a[href*='/market/'], a[href*='/events/'], a[href*='/markets/']",
                "els => els.map(e => ({href: e.href, text: e.innerText.trim()}))",
            )
            info["market_links"] = links[:50]
            return info
        except Exception as e:
            logger.exception(f"Market search failed: {e}")
            return {"error": str(e)}

    async def _open_target_market_from_search_results(
        self,
        event_slug: Optional[str],
        market_title: Optional[str],
    ) -> bool:
        """Click the exact event result from Polymtrade's in-page search.

        A direct route can occasionally leave the SPA on its generic shell. A
        search-result click uses the application's own navigation state, but
        must only ever select the exact resolved event slug.
        """
        if not event_slug:
            return False
        try:
            result = await self.search_markets(market_title or event_slug)
            links = result.get("market_links", []) if isinstance(result, dict) else []
            expected_slug = event_slug.strip().lower()
            target_href = None
            for link in links:
                href = link.get("href") if isinstance(link, dict) else None
                if not isinstance(href, str):
                    continue
                parsed = urllib.parse.urlparse(href)
                slug = urllib.parse.unquote(parsed.path.rstrip("/")).rsplit("/", 1)[-1].lower()
                if (
                    parsed.hostname not in {"polym.trade", "www.polym.trade"}
                    or not parsed.path.startswith("/event/")
                    or slug != expected_slug
                ):
                    continue
                target_href = href
                break
            if not target_href:
                logger.warning("Search did not return exact event slug %s", event_slug)
                return False

            click_result = await self._evaluate_with_navigation_retry(
                """(href) => {
                    const target = Array.from(document.querySelectorAll('a[href]'))
                        .find(anchor => anchor.href === href);
                    if (!target) return {clicked: false};
                    target.scrollIntoView({block: 'center', inline: 'center'});
                    target.click();
                    return {clicked: true};
                }""",
                [target_href],
                label="open_search_market.evaluate",
            )
            if click_result and click_result.get("clicked"):
                logger.info("Clicked exact search result for target market %s", event_slug)
                return True
        except Exception as e:
            logger.warning("Failed to click exact search result for %s: %s", event_slug, e)
        return False

    async def _gamma_request_with_retry(
        self,
        client: httpx.AsyncClient,
        url: str,
        params: dict,
        max_retries: int = 3,
        base_delay: float = 1.0,
    ):
        """Coalesce identical metadata queries and cool down failures across scrapes."""
        self._gamma_search_denials.check(url, params)
        key = (url, tuple(sorted((str(k), str(v)) for k, v in params.items())))
        cached = self._gamma_query_cache.get(key)
        if cached and time.monotonic() < cached[0]:
            if cached[3]:
                self._upstream_cooldown.check(url)
                raise RuntimeError(f"Gamma query cooldown: {cached[3]}")
            return copy.deepcopy(cached[1])

        task = self._gamma_query_inflight.get(key)
        if task is None:
            async def request_and_cache():
                try:
                    result = await self._perform_gamma_request(client, url, params, max_retries, base_delay)
                except UpstreamAccessDeferred:
                    raise
                except Exception as error:
                    failures = min((cached[2] if cached else 0) + 1, 8)
                    status = error.response.status_code if isinstance(error, httpx.HTTPStatusError) else None
                    self._gamma_search_denials.record(url, params, status)
                    delay = min(1800 * 2 ** (failures - 1), 21600) if status == 403 else min(60 * 2 ** (failures - 1), 900)
                    if status == 429:
                        try:
                            delay = max(delay, float(error.response.headers.get("Retry-After", "0")))
                        except ValueError:
                            pass
                    reason = f"HTTP {status}" if status else type(error).__name__
                    self._gamma_query_cache[key] = (time.monotonic() + delay, None, failures, reason)
                    logger.warning("Gamma query entered cooldown for %.0fs after %s", delay, reason)
                    raise
                else:
                    self._gamma_query_cache[key] = (time.monotonic() + 300, result, 0, None)
                    return result
                finally:
                    while len(self._gamma_query_cache) > self._metadata_cache_max_entries:
                        self._gamma_query_cache.pop(next(iter(self._gamma_query_cache)))

            task = asyncio.create_task(request_and_cache())
            self._gamma_query_inflight[key] = task
            def completed(done):
                self._gamma_query_inflight.pop(key, None)
                if not done.cancelled():
                    done.exception()  # Retrieve failures even if all waiting scrapes were cancelled.
            task.add_done_callback(completed)
        return copy.deepcopy(await asyncio.shield(task))

    async def _perform_gamma_request(
        self,
        client: httpx.AsyncClient,
        url: str,
        params: dict,
        max_retries: int,
        base_delay: float,
    ):
        """Make a Gamma API request with exponential backoff on transient errors."""
        last_error = None
        for attempt in range(max_retries):
            resp = None
            try:
                # Serial, paced starts prevent a cold 84-position scrape from
                # flooding the upstream. Recheck after queueing so one denial
                # also stops different queries that have not started yet.
                async with self._gamma_request_lock:
                    self._upstream_cooldown.check(url)
                    await asyncio.sleep(max(0.0, self._gamma_next_request_at - time.monotonic()))
                    self._upstream_cooldown.check(url)
                    self._gamma_next_request_at = time.monotonic() + 0.25
                    metrics.gamma_api_requests += 1
                    resp = await client.get(url, params=params, timeout=20.0)
                    self._upstream_cooldown.record(url, resp.status_code, resp.headers)
                    if resp.status_code in (401, 403, 429):
                        code = re.search(r"\berror code:\s*(\d{4})\b", resp.text[:512])
                        logger.warning(
                            "Metadata access denied: host=%s status=%s server=%s request_id=%s code=%s",
                            urllib.parse.urlsplit(url).hostname, resp.status_code,
                            resp.headers.get("server", "unknown"),
                            resp.headers.get("cf-ray") or resp.headers.get("x-vercel-id") or "unknown",
                            code.group(1) if code else "unknown",
                        )
                resp.raise_for_status()
                return resp.json()
            except UpstreamAccessDeferred:
                # No HTTP attempt was made; do not inflate upstream failures.
                raise
            except Exception as e:
                last_error = e
                err = str(e)
                is_transient = (
                    isinstance(e, (httpx.TimeoutException, httpx.NetworkError))
                    or "ConnectError" in err
                    or "Timeout" in err
                    or "ReadError" in err
                    or (resp is not None and resp.status_code >= 500)
                )
                if is_transient and attempt < max_retries - 1:
                    delay = base_delay * (2 ** attempt)
                    logger.warning(f"Gamma request failed (attempt {attempt + 1}/{max_retries}): {e}; retrying in {delay}s")
                    metrics.gamma_api_failures += 1
                    if self._http_client is client:
                        self._http_client = None
                        await client.aclose()
                        async with self._http_client_context() as refreshed_client:
                            client = refreshed_client
                    await asyncio.sleep(delay)
                    continue
                metrics.gamma_api_failures += 1
                raise
        raise last_error

    async def _search_gamma_markets_by_title(
        self,
        title: str,
        max_retries: int = 3,
    ) -> list:
        """Flatten official public-search events while retaining parent identity."""
        events = await self._search_gamma_events_by_title(title, max_retries=max_retries)
        return [
            {**market, "events": [{"id": event.get("id"), "slug": event.get("slug")}]}
            for event in events
            for market in event.get("markets") or []
        ]

    async def _search_gamma_markets_by_slug(
        self,
        slug: str,
        max_retries: int = 3,
    ) -> list:
        """Search Gamma markets API by exact market slug."""
        async with self._http_client_context() as client:
            return await self._gamma_request_with_retry(
                client,
                "https://gamma-api.polymarket.com/markets",
                {"slug": slug, "limit": "10"},
                max_retries=max_retries,
            )

    async def _search_gamma_events_by_title(
        self,
        title: str,
        max_retries: int = 3,
    ) -> list:
        """Use Gamma's documented text search; list endpoints do not filter title."""
        async with self._http_client_context() as client:
            result = await self._gamma_request_with_retry(
                client,
                "https://gamma-api.polymarket.com/public-search",
                {"q": title, "limit_per_type": "10", "search_profiles": "false", "search_tags": "false"},
                max_retries=max_retries,
            )
            return result.get("events") or []

    async def _search_gamma_events_by_slug(
        self,
        slug: str,
        max_retries: int = 3,
    ) -> list:
        """Search Gamma events API by event slug."""
        async with self._http_client_context() as client:
            return await self._gamma_request_with_retry(
                client,
                "https://gamma-api.polymarket.com/events",
                {"slug": slug, "limit": "10"},
                max_retries=max_retries,
            )

    async def _resolve_event(
        self,
        market_slug: Optional[str] = None,
        condition_id: Optional[str] = None,
    ) -> Tuple[str, str]:
        key = f"{market_slug or ''}|{condition_id or ''}"
        now = time.monotonic()
        cached = self._event_cache.get(key)
        if cached and cached[0] > now:
            metrics.event_cache_hits += 1
            return cached[1]

        inflight = self._event_inflight.get(key)
        if inflight:
            metrics.event_cache_hits += 1
            return await inflight

        metrics.event_cache_misses += 1
        task = asyncio.create_task(
            self._resolve_event_uncached(
                market_slug=market_slug,
                condition_id=condition_id,
            )
        )
        self._event_inflight[key] = task
        try:
            result = await task
            self._event_cache[key] = (time.monotonic() + self._event_cache_ttl_seconds, result)
            while len(self._event_cache) > self._event_cache_max_entries:
                self._event_cache.pop(next(iter(self._event_cache)))
            return result
        finally:
            if self._event_inflight.get(key) is task:
                self._event_inflight.pop(key, None)

    async def _resolve_event_uncached(
        self,
        market_slug: Optional[str] = None,
        condition_id: Optional[str] = None,
    ) -> Tuple[str, str]:
        """Resolve Polymtrade event id/slug from market slug or condition id."""
        if self._is_short_cycle_market_slug(market_slug):
            logger.info("Using short-cycle market slug directly as Polymtrade event slug: %s", market_slug)
            return "", str(market_slug)

        async with self._http_client_context() as client:
            slug_to_use = market_slug

            # Short-cycle slugs identify Gamma markets, so avoid an unnecessary
            # events request on the first trade for each new 5m/15m window.
            if slug_to_use:
                short_cycle_slug = bool(
                    re.search(r"-(?:5|15)m-\d{10}$", slug_to_use, re.IGNORECASE)
                )
                endpoint_order = (
                    ("markets", "events") if short_cycle_slug else ("events", "markets")
                )
                for endpoint in endpoint_order:
                    try:
                        data = (
                            await self._search_gamma_events_by_slug(slug_to_use, max_retries=2)
                            if endpoint == "events"
                            else await self._search_gamma_markets_by_slug(slug_to_use, max_retries=2)
                        )
                        event = None
                        if data:
                            if endpoint == "events":
                                event = data[0]
                            else:
                                market = data[0]
                                event = (market.get("events") or [None])[0]
                                # Some Gamma markets do not expose a parent event.
                                # Polymtrade can still open these directly by their
                                # canonical market slug, without an eventId.
                                if (
                                    event is None
                                    and market.get("slug") == slug_to_use
                                    and (
                                        not condition_id
                                        or (market.get("conditionId") or "").lower()
                                        == condition_id.lower()
                                    )
                                ):
                                    logger.info(
                                        "Resolved standalone Gamma market slug: %s",
                                        slug_to_use,
                                    )
                                    return "", slug_to_use
                        if event and event.get("id"):
                            logger.info(
                                "Resolved event via Gamma %s slug: %s",
                                endpoint,
                                event["id"],
                            )
                            return str(event["id"]), event["slug"]
                    except Exception as e:
                        if self._is_metadata_access_denial(e):
                            raise
                        logger.warning(
                            "Failed to resolve event via Gamma %s slug: %s",
                            endpoint,
                            e,
                        )

            # Fallback: condition_id -> CLOB market slug -> Gamma event.
            # Gamma's conditionId filters are unreliable (they often return
            # unrelated results), so we use CLOB to get the canonical market_slug
            # and then resolve the event from Gamma using that slug.
            if condition_id:
                try:
                    slug_to_use = await self._canonical_market_slug_for_condition(condition_id) or slug_to_use
                    logger.info(f"Resolved CLOB slug {slug_to_use} for condition {condition_id}")
                except Exception as e:
                    if self._is_metadata_access_denial(e):
                        raise
                    logger.warning(f"Failed to resolve conditionId via CLOB: {e}")

            if slug_to_use:
                for endpoint in ["events", "markets"]:
                    try:
                        data = (
                            await self._search_gamma_events_by_slug(slug_to_use, max_retries=2)
                            if endpoint == "events"
                            else await self._search_gamma_markets_by_slug(slug_to_use, max_retries=2)
                        )
                        event = None
                        if data:
                            if endpoint == "events":
                                event = data[0]
                            else:
                                market = data[0]
                                event = (market.get("events") or [None])[0]
                                if (
                                    event is None
                                    and market.get("slug") == slug_to_use
                                    and (
                                        not condition_id
                                        or (market.get("conditionId") or "").lower()
                                        == condition_id.lower()
                                    )
                                ):
                                    logger.info(
                                        "Resolved standalone Gamma market slug via fallback: %s",
                                        slug_to_use,
                                    )
                                    return "", slug_to_use
                        if event and event.get("id"):
                            logger.info(f"Resolved event via {endpoint} fallback: {event['id']}")
                            return str(event["id"]), event["slug"]
                    except Exception as e:
                        if self._is_metadata_access_denial(e):
                            raise
                        logger.warning(f"Failed to resolve event via {endpoint} fallback: {e}")

            raise RuntimeError(
                f"Could not resolve Polymtrade event for slug={market_slug}, condition_id={condition_id}"
            )

    @staticmethod
    def _is_metadata_access_denial(error: Exception) -> bool:
        return isinstance(error, UpstreamAccessDeferred) or (
            isinstance(error, httpx.HTTPStatusError)
            and error.response.status_code in (401, 403, 429)
        )

    async def _canonical_market_slug_for_condition(
        self,
        condition_id: Optional[str],
    ) -> Optional[str]:
        """Return the CLOB canonical market slug for one verified condition."""
        if not condition_id:
            return None
        try:
            url = f"https://clob.polymarket.com/markets/{condition_id}"
            async with self._gamma_request_lock:
                self._upstream_cooldown.check(url)
                async with self._http_client_context() as client:
                    response = await client.get(url)
                    self._upstream_cooldown.record(url, response.status_code, response.headers)
                    response.raise_for_status()
                    market = response.json()
            returned_condition_id = market.get("condition_id") or market.get("conditionId")
            if (returned_condition_id or "").lower() != condition_id.lower():
                logger.warning("CLOB canonical slug condition mismatch for %s", condition_id)
                return None
            return market.get("market_slug") or None
        except Exception as e:
            if self._is_metadata_access_denial(e):
                raise
            logger.warning("Failed to resolve canonical CLOB slug for %s: %s", condition_id, e)
            return None

    @staticmethod
    def _is_short_cycle_market_slug(market_slug: Optional[str]) -> bool:
        return bool(
            market_slug
            and re.search(r"-(?:5|15)m-\d{10}$", market_slug, re.IGNORECASE)
        )

    async def execute_trade(
        self,
        market_slug: str,
        side: str,
        outcome: str,
        amount_usdc: float,
        condition_id: Optional[str] = None,
        size_shares: Optional[float] = None,
        market_title: Optional[str] = None,
        verify: bool = True,
        signal_price: Optional[float] = None,
        max_price_drift: Optional[float] = None,
    ):
        """Execute a trade on Polymtrade.

        Polymtrade's market page is `/portfolio?eventId=<id>&eventSlug=<slug>&eventSource=polymarket`.
        The outcome rows have a Yes (是) / No (否) button pair. We click the appropriate
        button to open the buy dialog, enter the amount, and submit.
        """
        if not self.is_ready():
            raise RuntimeError("Executor not ready")

        if not self._logged_in:
            logger.error("Cannot trade: not logged in to Polymtrade")
            raise RuntimeError("Not logged in")

        bring_to_front = getattr(self.page, "bring_to_front", None)
        if bring_to_front:
            await bring_to_front()

        side = side.upper()
        if side not in ("BUY", "SELL"):
            raise ValueError(f"Invalid side: {side}")

        try:
            resolve_started_at = time.perf_counter()
            event_id, event_slug = await self._resolve_event(
                market_slug=market_slug, condition_id=condition_id
            )
            metrics.observe_latency(
                f"event_resolve_{self._latency_bucket_for_market(market_slug)}_ms",
                (time.perf_counter() - resolve_started_at) * 1000,
                side=side,
                market_slug=market_slug or "",
                used_event_id=bool(event_id),
            )

            if side == "BUY":
                result = await self._execute_buy(
                    event_id, event_slug, outcome, amount_usdc,
                    market_slug=market_slug, market_title=market_title,
                    signal_price=signal_price, max_price_drift=max_price_drift,
                    condition_id=condition_id,
                )
                # Post-trade verification: confirm the buy actually affected the account.
                baseline = result.get("baseline") or {}
                verified = None
                if verify:
                    verified = await self._verify_buy_executed(
                        outcome=outcome,
                        amount_usdc=amount_usdc,
                        baseline=baseline,
                        market_slug=market_slug,
                        market_title=market_title,
                    )
                result["verified"] = verified
            else:
                result = await self._execute_sell(
                    event_id, event_slug, outcome, amount_usdc, size_shares,
                    market_slug=market_slug, market_title=market_title
                )
                # Post-trade verification: confirm the sell actually affected the account.
                baseline = result.get("baseline") or {}
                verified = None
                if verify:
                    verified = await self._verify_sell_executed(
                        outcome=outcome,
                        size_shares=size_shares,
                        baseline=baseline,
                        market_slug=market_slug,
                        market_title=market_title,
                    )
                result["verified"] = verified

            self.last_error = None
            logger.info(f"Trade executed: {result}")
            return result

        except Exception as e:
            if isinstance(e, LastMilePriceDriftError):
                logger.warning(f"Trade blocked by last-mile price drift: {e}")
            else:
                self.last_error = str(e)
                logger.exception(f"Trade execution failed: {e}")
            try:
                safe_slug = (market_slug or condition_id or "unknown").replace("/", "_")
                screenshot_path = f"/tmp/trade_error_{safe_slug}.png"
                await self.page.screenshot(path=screenshot_path)
                logger.info(f"Error screenshot saved: {screenshot_path}")
            except Exception:
                pass
            raise

    async def _wait_for_page_ready(
        self,
        timeout: float = 15.0,
        market_title: Optional[str] = None,
        event_id: Optional[str] = None,
        market_slug: Optional[str] = None,
        outcome: Optional[str] = None,
    ):
        """Wait until the event page has rendered market rows.

        The portfolio page may auto-rotate through position events, so we no
        longer gate on the exact ``eventId`` appearing in the URL. Instead we
        wait until the market keywords and Yes/No side buttons are visible in
        the DOM. ``event_id`` is kept as a diagnostic argument only.
        """
        keywords = []
        if market_title:
            keywords = self._extract_market_keywords(market_title=market_title)
            # Keep only the shortest/most specific keywords for a quick check.
            keywords = [k for k in keywords if len(k) <= 20][:4]
        binary_updown = self._is_binary_updown_market(market_slug, market_title)
        outcome_norm = (outcome or "").strip().lower()

        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                has_content = await self._evaluate_with_navigation_retry(
                    """(args) => {
                        const keywords = args[0];
                        const binaryUpdown = args[1];
                        const outcome = args[2];
                        const sideLabels = ['是', '否', 'Yes', 'No', 'Buy Yes', 'Buy No', 'Long', 'Short', '买入', '卖出', 'Buy', 'Sell'];
                        const textOf = (el) => (el ? (el.innerText || el.textContent || "").trim() : "");
                        const norm = (s) => (s || "").toLowerCase().replace(/\\s+/g, " ").trim();
                        const bodyText = (document.body?.innerText || '').trim();
                        const hasMarkets = document.querySelectorAll('.market, [class*="market"], [class*="outcome"], li, [role="listitem"]').length > 0;
                        const isTradeAction = (el) => {
                            const t = norm(textOf(el));
                            if (t.length > 80) return false;
                            return sideLabels.some(l => {
                                const lnorm = l.toLowerCase();
                                return t === lnorm || t.startsWith(lnorm + " ") || t.endsWith(" " + lnorm) || t.includes(" " + lnorm + " ");
                            });
                        };
                        const isBinaryAction = (el) => {
                            const t = norm(textOf(el));
                            if (!outcome || t.length > 40) return false;
                            if (t === outcome) return true;
                            if (t.startsWith(outcome + " ")) {
                                const suffix = t.slice(outcome.length).trim();
                                if (/(^|\\s)(up|down|涨|跌|上涨|下跌)(\\s|$)/.test(suffix)) return false;
                                return /^[\\d$¢]/.test(suffix);
                            }
                            return false;
                        };
                        const hasSideButtons = Array.from(document.querySelectorAll('button, [role="button"], a, div[class*="button"], div[tabindex="0"]')).some(isTradeAction);
                        if (binaryUpdown) {
                            const hasBinaryButton = Array.from(document.querySelectorAll('button, [role="button"], a, div[class*="button"], div[tabindex="0"]')).some(isBinaryAction);
                            if (hasBinaryButton) return true;
                        }
                        if (keywords.length > 0) {
                            const bodyLower = norm(bodyText);
                            const hasKeyword = keywords.some(kw => bodyLower.includes(kw.toLowerCase()));
                            const rows = Array.from(document.querySelectorAll('article, section, li, [role="listitem"], [class*="market"], [class*="outcome"], [class*="row"], div'));
                            const hasTargetTradeRow = rows.some(row => {
                                const rect = row.getBoundingClientRect();
                                if (rect.width === 0 || rect.height === 0) return false;
                                const text = norm(textOf(row));
                                if (!text || text.length > 1400) return false;
                                if (!keywords.some(kw => text.includes(kw.toLowerCase()))) return false;
                                return Array.from(row.querySelectorAll('button, [role="button"], a, div[class*="button"], div[tabindex="0"], .cursor-pointer')).some(isTradeAction);
                            });
                            if (hasTargetTradeRow) return true;
                            return hasMarkets && hasKeyword && hasSideButtons;
                        }
                        return (hasMarkets || hasSideButtons) && bodyText.length > 200;
                    }""",
                    [keywords, binary_updown, outcome_norm],
                    label="wait_for_page_ready.evaluate",
                )
                if has_content:
                    return True
            except Exception:
                pass
            await asyncio.sleep(self._page_ready_poll_seconds_for_market(market_slug))
        return False

    async def _wait_for_event_url(self, event_id: str, timeout: float = 8.0) -> bool:
        """Wait until the portfolio carousel lands on the target event URL."""
        if not event_id:
            return True
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if event_id in self.page.url:
                    return True
            except Exception:
                pass
            await asyncio.sleep(0.2)
        return False

    def _is_short_cycle_updown_market(self, market_slug: Optional[str]) -> bool:
        return bool(
            market_slug
            and re.search(r"(btc|eth|xrp|sol|doge|bnb)-updown-(5|15)m-\d+", market_slug, re.IGNORECASE)
        )

    def _page_ready_timeout_for_market(self, market_slug: Optional[str]) -> float:
        if self._is_short_cycle_updown_market(market_slug):
            return self._short_cycle_page_ready_timeout_seconds
        return 15.0

    def _buy_page_ready_timeout_for_market(self, market_slug: Optional[str]) -> float:
        if self._is_short_cycle_updown_market(market_slug):
            return self._short_cycle_buy_page_ready_timeout_seconds
        return self._page_ready_timeout_for_market(market_slug)

    def _page_ready_poll_seconds_for_market(self, market_slug: Optional[str]) -> float:
        if self._is_short_cycle_updown_market(market_slug):
            return self._short_cycle_page_ready_poll_seconds
        return 0.5

    def _target_visible_timeout_for_market(self, market_slug: Optional[str]) -> float:
        if self._is_short_cycle_updown_market(market_slug):
            return self._short_cycle_target_visible_timeout_seconds
        return 8.0

    def _target_visible_poll_seconds_for_market(self, market_slug: Optional[str]) -> float:
        if self._is_short_cycle_updown_market(market_slug):
            return self._short_cycle_page_ready_poll_seconds
        return 0.3

    def _event_url_timeout_for_market(self, market_slug: Optional[str], default: float) -> float:
        if self._is_short_cycle_updown_market(market_slug):
            return self._short_cycle_event_url_timeout_seconds
        return default

    def _navigation_wait_until_for_market(self, market_slug: Optional[str]) -> str:
        if self._is_short_cycle_updown_market(market_slug):
            return "commit"
        return "domcontentloaded"

    def _dialog_detect_timeout_for_market(self, market_slug: Optional[str]) -> float:
        if self._is_short_cycle_updown_market(market_slug):
            return self._short_cycle_dialog_detect_timeout_seconds
        return 3.0

    def _confirm_timeout_for_market(self, market_slug: Optional[str]) -> float:
        if self._is_short_cycle_updown_market(market_slug):
            return self._short_cycle_confirm_timeout_seconds
        return 15.0

    def _submit_button_timeout_for_market(self, market_slug: Optional[str]) -> float:
        if self._is_short_cycle_updown_market(market_slug):
            return self._short_cycle_submit_button_timeout_seconds
        return 10.0

    def _post_outcome_settle_seconds_for_market(self, market_slug: Optional[str]) -> float:
        if self._is_short_cycle_updown_market(market_slug):
            return self._short_cycle_post_outcome_settle_seconds
        return 0.8

    def _retry_navigation_settle_seconds_for_market(self, market_slug: Optional[str]) -> float:
        if self._is_short_cycle_updown_market(market_slug):
            return self._short_cycle_retry_navigation_settle_seconds
        return 1.0

    def _portfolio_row_settle_seconds_for_market(self, market_slug: Optional[str]) -> float:
        if self._is_short_cycle_updown_market(market_slug):
            return self._short_cycle_portfolio_row_settle_seconds
        return 1.5

    def _latency_bucket_for_market(self, market_slug: Optional[str]) -> str:
        if not market_slug:
            return "other"
        match = re.match(r"^(btc|eth|xrp|sol|doge|bnb)-updown-(5m|15m)-\d+$", market_slug)
        if match:
            return match.group(2)
        return "other"

    def _observe_trade_stage(
        self,
        side: str,
        market_slug: Optional[str],
        stage: str,
        started_at: float,
    ) -> None:
        bucket = self._latency_bucket_for_market(market_slug)
        metrics.observe_latency(
            f"{side.lower()}_{bucket}_{stage}_ms",
            (time.perf_counter() - started_at) * 1000,
            side=side.upper(),
            market_slug=market_slug or "",
            stage=stage,
        )

    def _buy_attempts_for_market(self, market_slug: Optional[str]) -> int:
        if self._is_short_cycle_updown_market(market_slug):
            return self._short_cycle_buy_attempts
        return 6

    def _sell_dialog_attempts_for_market(self, market_slug: Optional[str]) -> int:
        if self._is_short_cycle_updown_market(market_slug):
            return self._short_cycle_sell_dialog_attempts
        return 5

    async def _is_target_event_visible(
        self,
        outcome: str,
        market_slug: Optional[str] = None,
        market_title: Optional[str] = None,
        event_id: Optional[str] = None,
        event_slug: Optional[str] = None,
        timeout: float = 8.0,
    ) -> bool:
        """Return True when the target market/outcome is rendered on the page.

        This is used for BUY attempts instead of hard-gating on ``eventId``
        appearing in the URL. The portfolio carousel can rotate away from an
        event where the Bridge account has no open position, leaving the page
        content correct but the URL pointing at a different event.
        """
        keywords = self._extract_market_keywords(market_slug, market_title)
        # Keep the most specific short keywords; avoid overly long phrases.
        keywords = [k for k in keywords if len(k) <= 25][:5]

        binary_updown = self._is_binary_updown_market(market_slug, market_title)
        side_labels = self._side_labels_for_outcome(outcome, market_slug, market_title)

        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                result = await self._evaluate_with_navigation_retry(
                    """(args) => {
                        const [keywords, sideLabels, binaryOutcomeMode, marketTitle, marketSlug, eventId, eventSlug] = args;
                        const textOf = (el) => (el ? (el.innerText || el.textContent || "").trim() : "");
                        const norm = (s) => (s || "").toLowerCase().replace(/\\s+/g, " ").trim();
                        const bodyText = norm(textOf(document.body));
                        const targetTitle = norm(marketTitle || "");
                        const comparableTitle = (s) => norm(
                            (s || "").replace(
                                /\\(\\s*(?:h\\s*\\.\\s*r\\s*\\.?|s\\s*\\.?)\\s*\\d+[a-z0-9.-]*\\s*\\)/gi,
                                " "
                            )
                        );
                        const comparableTargetTitle = comparableTitle(marketTitle || "");
                        const targetSlug = norm(marketSlug || "");
                        const slugInUrl = !!targetSlug && norm(window.location.href).includes(targetSlug);
                        const currentUrl = new URL(window.location.href);
                        const eventIdMatches = !eventId || currentUrl.searchParams.get("eventId") === String(eventId);
                        const eventSlugMatches = !eventSlug || currentUrl.searchParams.get("eventSlug") === String(eventSlug);
                        const nativeEventMatches = !!eventSlug
                            && decodeURIComponent(currentUrl.pathname.replace(/\\/$/, "")) === "/event/" + eventSlug;
                        const exactEventRoute = nativeEventMatches
                            || (!!(eventId || eventSlug) && eventIdMatches && eventSlugMatches);

                        const keywordHits = keywords.filter(kw => bodyText.includes(kw.toLowerCase())).length;
                        const hasKeyword = keywords.length === 0 || keywordHits > 0;
                        const dateKeywords = keywords.filter(kw =>
                            /^\\d{1,2}月\\d{1,2}(日)?$/.test(kw)
                            || /^(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\\s+\\d{1,2}$/i.test(kw)
                        );

                        const tradeLabels = binaryOutcomeMode
                            ? [...sideLabels]
                            : [...sideLabels, '买入', '卖出', 'buy', 'sell', 'Buy', 'Sell'];
                        const isTradeAction = (el) => {
                            const t = norm(textOf(el));
                            if (t.length > 80) return false;
                            return tradeLabels.some(l => {
                                const lnorm = l.toLowerCase();
                                return t === lnorm || t.startsWith(lnorm + " ") || t.endsWith(" " + lnorm) || t.includes(" " + lnorm + " ");
                            });
                        };

                        const hasSide = Array.from(document.querySelectorAll('button, [role="button"], a, div[class*="button"], div[tabindex="0"], .cursor-pointer')).some(isTradeAction);

                        const hasOutcome = sideLabels.some(l => bodyText.includes(l.toLowerCase()));
                        if (binaryOutcomeMode && targetTitle) {
                            const isVisible = (el) => {
                                const rect = el.getBoundingClientRect();
                                return rect.width > 0 && rect.height > 0;
                            };
                            const center = (el) => {
                                const rect = el.getBoundingClientRect();
                                return {x: rect.left + rect.width / 2, y: rect.top + rect.height / 2};
                            };
                            const titleNodes = Array.from(document.querySelectorAll('*'))
                                .filter(el => isVisible(el) && norm(textOf(el)) === targetTitle);
                            const tradeButtons = Array.from(document.querySelectorAll('button, [role="button"], a, div[class*="button"], div[tabindex="0"], .cursor-pointer'))
                                .filter(el => isVisible(el) && isTradeAction(el));
                            const activeTarget = titleNodes.some(title => {
                                const titleCenter = center(title);
                                const hasNearbyTrade = tradeButtons.some(button => {
                                    const buttonCenter = center(button);
                                    return Math.abs(buttonCenter.x - titleCenter.x) < 350
                                        && Math.abs(buttonCenter.y - titleCenter.y) < 500;
                                });
                                return hasNearbyTrade;
                            });
                            if (!activeTarget) {
                                if (slugInUrl && hasSide && hasOutcome) {
                                    return {
                                        visible: true,
                                        keywordHits,
                                        hasSide,
                                        hasOutcome,
                                        strictTargetTitle: targetTitle,
                                        slugInUrl,
                                        strategy: "binary-slug-url",
                                        url: window.location.href,
                                    };
                                }
                                return {
                                    visible: false,
                                    keywordHits,
                                    hasSide,
                                    hasOutcome,
                                    strictTargetTitle: targetTitle,
                                    slugInUrl,
                                    url: window.location.href,
                                };
                            }
                            return {
                                visible: true,
                                keywordHits,
                                hasSide,
                                hasOutcome,
                                strictTargetTitle: targetTitle,
                                slugInUrl,
                                url: window.location.href,
                            };
                        }

                        // Single-market detail pages can place the market title and
                        // Yes/No buttons in separate subtrees under one large detail
                        // container. Accept that layout only when a specific title
                        // node and a trade action share an ancestor below MAIN. The
                        // comparison ignores legislative identifiers such as
                        // "(H.R.3633)", which Polymarket may add after signal capture.
                        if (comparableTargetTitle) {
                            const isVisible = (el) => {
                                const rect = el.getBoundingClientRect();
                                return rect.width > 0 && rect.height > 0;
                            };
                            const titleNodes = Array.from(document.querySelectorAll('h1, h2, h3, h4, h5, h6, p, span, div'))
                                .filter(el => {
                                    const text = textOf(el);
                                    return isVisible(el)
                                        && text.length <= 300
                                        && comparableTitle(text) === comparableTargetTitle;
                                });
                            const activeTarget = titleNodes.some(titleNode => {
                                let container = titleNode.parentElement;
                                for (let depth = 0; depth < 8 && container; depth++, container = container.parentElement) {
                                    if (['MAIN', 'BODY', 'HTML', 'ASIDE'].includes(container.tagName)) break;
                                    const actions = Array.from(container.querySelectorAll('button, [role="button"], a, div[class*="button"], div[tabindex="0"]'));
                                    if (actions.some(isTradeAction)) return true;
                                }
                                return false;
                            });
                            if (activeTarget) {
                                return {
                                    visible: true,
                                    keywordHits,
                                    hasSide,
                                    hasOutcome,
                                    strictTargetTitle: targetTitle,
                                    strategy: "title-container",
                                    url: window.location.href,
                                };
                            }
                        }
                        const rows = Array.from(document.querySelectorAll('article, section, li, [role="listitem"], [class*="market"], [class*="outcome"], [class*="row"], div'));
                        const hasTargetTradeRow = rows.some(row => {
                            const rect = row.getBoundingClientRect();
                            if (rect.width === 0 || rect.height === 0) return false;
                            const text = norm(textOf(row));
                            if (!text || text.length > 1400) return false;
                            const matchedKeywords = keywords.filter(kw => text.includes(kw.toLowerCase()));
                            if (keywords.length && matchedKeywords.length === 0) return false;
                            // Date-bounded markets such as ceasefire deadlines frequently
                            // share country and topic keywords with related-market cards.
                            // Require the target date and one additional market keyword in
                            // the same actionable row before treating it as the target.
                            if (dateKeywords.length) {
                                const hasTargetDate = dateKeywords.some(kw => text.includes(kw.toLowerCase()));
                                if (!hasTargetDate) return false;
                                if (!exactEventRoute && matchedKeywords.length < 2) return false;
                            }
                            const actions = Array.from(row.querySelectorAll('button, [role="button"], a, div[class*="button"], div[tabindex="0"], .cursor-pointer'));
                            return actions.some(isTradeAction);
                        });
                        if (hasTargetTradeRow) {
                            return {
                                visible: true,
                                keywordHits,
                                hasSide,
                                hasOutcome,
                                hasTargetTradeRow,
                                bodyLength: bodyText.length,
                                url: window.location.href,
                            };
                        }
                        if (binaryOutcomeMode) {
                            return {
                                visible: false,
                                keywordHits,
                                hasSide,
                                hasOutcome,
                                hasTargetTradeRow,
                                bodyLength: bodyText.length,
                                url: window.location.href,
                            };
                        }
                        return {
                            visible: false,
                            keywordHits,
                            hasSide,
                            hasOutcome,
                            hasTargetTradeRow,
                            bodyLength: bodyText.length,
                            url: window.location.href,
                        };
                    }""",
                    [
                        keywords,
                        side_labels,
                        binary_updown,
                        market_title or "",
                        market_slug or "",
                        event_id or "",
                        event_slug or "",
                    ],
                    label="target_event_visible.evaluate",
                )
                if result and result.get("visible"):
                    return True
            except Exception:
                pass
            await asyncio.sleep(self._target_visible_poll_seconds_for_market(market_slug))
        return False

    def _side_labels_for_outcome(
        self,
        outcome: str,
        market_slug: Optional[str] = None,
        market_title: Optional[str] = None,
    ) -> list[str]:
        outcome_norm = outcome.strip().lower()
        if self._is_binary_updown_market(market_slug, market_title) and outcome_norm in ("up", "down"):
            if outcome_norm == "up":
                return ["Up", "UP", "涨", "上涨"]
            return ["Down", "DOWN", "跌", "下跌"]
        if outcome_norm in ("yes", "是", "true"):
            return ["是", "Yes", "Buy Yes", "Long"]
        if outcome_norm in ("no", "否", "false"):
            return ["否", "No", "Buy No", "Short"]
        return ["是", "Yes", outcome]

    async def _open_target_market_from_portfolio_row(
        self,
        market_slug: Optional[str] = None,
        market_title: Optional[str] = None,
    ) -> bool:
        """Open a target market from the portfolio holdings list if we landed there.

        After a BUY succeeds, Polymtrade can leave the next trade on the portfolio
        dashboard. The holding row contains the market title and outcome text, but
        not the tradable Up/Down buttons. Clicking the row brings the event panel
        back before selection retries.
        """
        keywords = self._extract_market_keywords(market_slug, market_title)
        keywords = [k for k in keywords if len(k) <= 25][:6]
        try:
            result = await self._evaluate_with_navigation_retry(
                """(args) => {
                    const [marketTitle, keywords] = args;
                    const textOf = (el) => (el ? (el.innerText || el.textContent || "").trim() : "");
                    const norm = (s) => (s || "").toLowerCase().replace(/\\s+/g, " ").trim();
                    const titleNorm = norm(marketTitle || "");
                    const kws = (keywords || []).map(k => String(k).toLowerCase());
                    const isClickable = (el) => {
                        if (!el) return false;
                        const tag = el.tagName;
                        const role = el.getAttribute("role");
                        const cls = (el.getAttribute("class") || "").toLowerCase();
                        return tag === "BUTTON"
                            || tag === "A"
                            || role === "button"
                            || cls.includes("cursor-pointer")
                            || cls.includes("button")
                            || el.onclick
                            || el.getAttribute("tabindex") === "0";
                    };
                    const clickableAncestor = (el) => {
                        let cur = el;
                        for (let depth = 0; depth < 7 && cur; depth++, cur = cur.parentElement) {
                            if (isClickable(cur)) return cur;
                        }
                        return el;
                    };
                    const rows = Array.from(document.querySelectorAll('li, [role="listitem"], article, section, div'))
                        .map(row => ({row, text: textOf(row), lower: norm(textOf(row))}))
                        .filter(item => item.text && item.text.length < 700);
                    const portfolioHints = ["持仓", "历史", "份", "portfolio", "holdings"];
                    const candidates = rows.filter(item => {
                        const text = item.lower;
                        const titleHit = titleNorm && text.includes(titleNorm);
                        const kwHits = kws.filter(kw => text.includes(kw)).length;
                        const portfolioLike = portfolioHints.some(h => text.includes(h));
                        return (titleHit || kwHits >= Math.min(3, Math.max(1, kws.length))) && portfolioLike;
                    }).sort((a, b) => a.text.length - b.text.length);
                    for (const item of candidates) {
                        const target = clickableAncestor(item.row);
                        if (!target) continue;
                        target.scrollIntoView({block: "center", inline: "center"});
                        target.click();
                        return {clicked: true, label: textOf(target).slice(0, 120)};
                    }
                    return {clicked: false};
                }""",
                [market_title or "", keywords],
                label="open_portfolio_market.evaluate",
            )
            if result and result.get("clicked"):
                logger.info(f"Clicked portfolio market row: {result.get('label')}")
                return True
        except Exception as e:
            logger.warning(f"Failed to click portfolio market row: {e}")
        return False

    async def _is_buy_dialog_open(self, timeout: float = 3.0) -> bool:
        """Return True if a trade amount input is visible."""
        selectors = [
            "input[name='buyAmount']",
            "input[name*='amount' i]",
            "input[id*='amount' i]",
            "input[data-test*='amount' i]",
            "input[data-testid*='amount' i]",
            "input[inputmode='decimal']",
            "input[type='number']",
            "input[type='text']",
            "input[role='spinbutton']",
            "[role='spinbutton']",
            "input[placeholder*='Amount' i]",
            "input[placeholder*='amount' i]",
            "input[placeholder*='USDC' i]",
            "input[placeholder*='0.0' i]",
            "input[placeholder*='数量' i]",
            "input[placeholder*='金额' i]",
            "input[class*='amount' i]",
            "input[class*='trade-input' i]",
            "input[aria-label*='amount' i]",
            "input[aria-label*='USDC' i]",
            "input[aria-label*='数量' i]",
            "input[aria-label*='金额' i]",
            "textarea[placeholder*='Amount' i]",
            "textarea[placeholder*='amount' i]",
            "textarea[placeholder*='金额' i]",
            "[role='textbox'][aria-label*='amount' i]",
            "[role='textbox'][aria-label*='USDC' i]",
            "[role='textbox'][aria-label*='金额' i]",
            "[contenteditable='true'][aria-label*='amount' i]",
            "[contenteditable='true'][aria-label*='USDC' i]",
            "[contenteditable='true'][aria-label*='金额' i]",
            "[contenteditable='plaintext-only'][aria-label*='amount' i]",
            "[contenteditable='plaintext-only'][aria-label*='USDC' i]",
            "[contenteditable='plaintext-only'][aria-label*='金额' i]",
        ]
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                input_el = await self._find_trade_input(prefer_sell=False)
                if input_el and await input_el.is_visible():
                    return True
            except Exception:
                pass
            for selector in selectors:
                remaining = deadline - time.time()
                if remaining <= 0:
                    break
                try:
                    el = await self.page.wait_for_selector(
                        selector,
                        timeout=max(1, int(min(0.5, remaining) * 1000)),
                    )
                    if el and await el.is_visible():
                        in_trade_form = await el.evaluate(
                            "el => !!el.closest('[role=\"dialog\"], .trade-dialog, [class*=\"trade\"], [class*=\"modal\"], [data-test*=\"trade\" i], [data-testid*=\"trade\" i]')"
                        )
                        if in_trade_form:
                            return True
                except Exception:
                    continue
            await asyncio.sleep(0.2)
        return False

    async def _is_sell_dialog_open(self, timeout: float = 3.0) -> bool:
        """Return True if a real sell form/dialog is open."""
        selectors = [
            "input[name='soldAmount']",
            "[role='dialog'] button[data-test='trade-sell-button']",
            "[role='dialog'] input[inputmode='decimal']",
            "[role='dialog'] input[type='number']",
            "[role='dialog'] input[placeholder*='Shares' i]",
            "[role='dialog'] input[placeholder*='shares' i]",
            "button#fullsell",
            "button#sellbtn",
            "[role='dialog'] button:has-text('卖出')",
            "[role='dialog'] button:has-text('确认')",
        ]
        deadline = time.time() + timeout
        while time.time() < deadline:
            for selector in selectors:
                remaining = deadline - time.time()
                if remaining <= 0:
                    break
                try:
                    el = await self.page.wait_for_selector(
                        selector,
                        timeout=max(1, int(min(0.5, remaining) * 1000)),
                    )
                    if el and await el.is_visible():
                        return True
                except Exception:
                    continue
            await asyncio.sleep(0.2)
        return False

    @staticmethod
    def _is_transient_goto_error(error: Exception) -> bool:
        text = str(error).lower()
        return (
            "err_aborted" in text
            or "net::" in text
            or "err_connection" in text
            or "interrupted by another navigation" in text
            or ("timeout" in text and "goto" in text)
        )

    def _navigation_target_reached(self, url: str) -> bool:
        """Return True if the current page URL already represents the target."""
        try:
            current_url = self.page.url if self.page else ""
        except Exception:
            return False
        if not current_url:
            return False
        try:
            target = urllib.parse.urlparse(url)
            current = urllib.parse.urlparse(current_url)
            if target.netloc and current.netloc and target.netloc != current.netloc:
                return False
            target_qs = urllib.parse.parse_qs(target.query)
            current_qs = urllib.parse.parse_qs(current.query)
            for key in ("eventId", "eventSlug", "eventSource"):
                target_value = (target_qs.get(key) or [None])[0]
                if target_value and target_value != (current_qs.get(key) or [None])[0]:
                    return False
            target_path = target.path.rstrip("/")
            current_path = current.path.rstrip("/")
            if target_path and target_path != "/" and current_path != target_path:
                return False
            return True
        except Exception:
            return current_url.startswith(url)

    async def _app_load_error_visible(self) -> bool:
        """Return True when Polymtrade rendered its stale asset error shell."""
        if not self.page:
            return False
        inner_text = getattr(self.page, "inner_text", None)
        if not callable(inner_text):
            return False
        try:
            body_text = await inner_text("body", timeout=1500)
        except Exception as e:
            logger.debug(f"Could not inspect Polymtrade app shell after navigation: {e}")
            return False
        return "The app didn't load properly." in body_text

    @staticmethod
    def _cache_busted_url(url: str) -> str:
        parsed = urllib.parse.urlsplit(url)
        query = [
            (key, value)
            for key, value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
            if key != "bridge_cache_bust"
        ]
        query.append(("bridge_cache_bust", str(int(time.time() * 1000))))
        return urllib.parse.urlunsplit(
            (parsed.scheme, parsed.netloc, parsed.path, urllib.parse.urlencode(query), parsed.fragment)
        )

    async def _clear_stale_app_caches(self) -> None:
        """Clear static app caches without touching cookies or local storage."""
        await self.page.evaluate(
            """
            async () => {
                const cacheNames = await caches.keys();
                await Promise.all(cacheNames.map((name) => caches.delete(name)));
                if ('serviceWorker' in navigator) {
                    const registrations = await navigator.serviceWorker.getRegistrations();
                    await Promise.all(registrations.map((registration) => registration.unregister()));
                }
            }
            """
        )
        if not self.context:
            return
        session = None
        try:
            session = await self.context.new_cdp_session(self.page)
            await session.send("Network.clearBrowserCache")
        except Exception as e:
            logger.debug(f"Could not clear Chromium network cache: {e}")
        finally:
            if session:
                try:
                    await session.detach()
                except Exception:
                    pass

    async def _recover_stale_app_shell(
        self,
        url: str,
        *,
        wait_until: str,
        timeout_ms: int,
    ) -> bool:
        if not await self._app_load_error_visible():
            return False

        recovery_url = self._cache_busted_url(url)
        self._upstream_cooldown.check(recovery_url)
        logger.warning("Polymtrade app shell is stale; reloading with a cache-busting URL")
        await self._pace_navigation(recovery_url)
        await self._clear_stale_app_caches()
        response = await self._navigate_once(recovery_url, wait_until=wait_until, timeout_ms=timeout_ms)
        await asyncio.sleep(3)
        if await self._app_load_error_visible():
            raise RuntimeError("Polymtrade app still failed to load after cache-busting reload")
        return True

    async def _recover_stale_app_shell_after_settle(
        self,
        url: str,
        *,
        wait_until: str,
        timeout_ms: int,
        settle_seconds: float,
    ) -> bool:
        """Catch app-shell failures that render after ``domcontentloaded``."""
        await asyncio.sleep(settle_seconds)
        return await self._recover_stale_app_shell(
            url,
            wait_until=wait_until,
            timeout_ms=timeout_ms,
        )

    async def _navigate_once(self, url: str, *, wait_until: str, timeout_ms: int):
        """Observe normal browser verification; never solve, reload or fetch it."""
        self._upstream_cooldown.check(url)
        successes = []
        page = self.page
        watching = callable(getattr(page, "on", None))

        def observe(response):
            try:
                request = response.request
                if response.status == 200 and request.is_navigation_request() and request.frame == page.main_frame:
                    successes.append(response)
            except Exception:
                pass

        if watching:
            page.on("response", observe)
        try:
            response = await page.goto(url, wait_until=wait_until, timeout=timeout_ms)
            try:
                self._check_navigation_response(url, response)
            except UpstreamAccessDeferred:
                await self._record_navigation_denial_document(url, response)
                entry = self._upstream_cooldown.entries.get(urllib.parse.urlsplit(url).hostname, {})
                if (not watching or entry.get("mitigation") != "challenge"
                        or entry.get("provider_retry_at", float("inf")) > time.time()):
                    raise
                denied_at = entry.get("last_denied_at")
                deadline = asyncio.get_running_loop().time() + 15.0
                while asyncio.get_running_loop().time() < deadline:
                    if successes:
                        accepted = successes[-1]
                        try:
                            # NavigationTiming supplies completion proof below. Playwright's
                            # finished() leaves a target-close waiter alive on this version.
                            navigation = await page.evaluate("""() => {
                                const n = performance.getEntriesByType('navigation')[0];
                                return n ? {url:n.name,status:n.responseStatus,started_at:performance.timeOrigin/1000,
                                    transfer_size:n.transferSize} : null;
                            }""")
                            if navigation and accepted.url == page.url:
                                proof = {**navigation, "denied_at": denied_at, "main_frame": True,
                                         "from_service_worker": accepted.from_service_worker}
                                if self._upstream_cooldown.complete_challenge(url, proof):
                                    return accepted
                        except Exception:
                            pass
                    await asyncio.sleep(0.1)
                raise
            return response
        finally:
            if watching:
                page.remove_listener("response", observe)

    async def _record_navigation_denial_document(self, url, response) -> Optional[str]:
        """Classify an already received rejection; never fetch or log its body."""
        if getattr(response, "status", None) != 429 or not callable(getattr(response, "text", None)):
            return None
        kind = "unknown"
        try:
            body = (await asyncio.wait_for(response.text(), timeout=2.0))[:65536].lower()
            if "vercel security checkpoint" in body or "failed to verify your browser" in body:
                kind = "security_challenge"
                # This is a stricter local pause, not a challenge solution.
                self._upstream_cooldown.record(url, 429, {"x-vercel-mitigated": "challenge"})
            elif "<html" in body and "polymtrade" in body:
                kind = "application_html"
            elif "too many requests" in body or "rate limit exceeded" in body:
                kind = "rate_limit"
        except Exception:
            kind = "body_unavailable"
        logger.warning("Browser denial document: path=%s classification=%s",
                       urllib.parse.urlsplit(url).path[:160], kind)
        return kind

    def _check_navigation_response(self, url, response):
        status = getattr(response, "status", None)
        if isinstance(status, int):
            headers = getattr(response, "headers", {})
            if status == 429 and isinstance(headers, dict):
                # Never log Cookies, authorization, query strings or bodies.
                logger.warning(
                    "Browser HTTP 429: host=%s path=%s server=%s retry_after=%s request_id=%s mitigation=%s content_type=%s cache=%s age=%s date=%s service_worker=%s",
                    urllib.parse.urlsplit(url).hostname, urllib.parse.urlsplit(url).path[:160],
                    str(headers.get("server", ""))[:80], str(headers.get("retry-after", ""))[:80],
                    str(headers.get("x-vercel-id", headers.get("cf-ray", "")))[:160],
                    str(headers.get("x-vercel-mitigated", ""))[:40],
                    str(headers.get("content-type", ""))[:80],
                    str(headers.get("x-vercel-cache", ""))[:40],
                    str(headers.get("age", ""))[:40], str(headers.get("date", ""))[:80],
                    getattr(response, "from_service_worker", None),
                )
            self._upstream_cooldown.record(url, status, headers if isinstance(headers, dict) else {})
            self._upstream_cooldown.check(url)

    async def _pace_navigation(self, url: str) -> None:
        """Share a conservative start cadence across portfolio/trade/retry pages.

        This delays real fresh reads; it never substitutes cached DOM/holdings.
        A denial from another page while waiting must stop this navigation too.
        """
        self._upstream_cooldown.check(url)
        if urllib.parse.urlsplit(url).hostname != urllib.parse.urlsplit(self.base_url).hostname:
            return
        async with self._navigation_lock:
            self._upstream_cooldown.check(url)
            delay = self._next_navigation_at - time.monotonic()
            if delay > 0:
                logger.info("Browser navigation paced for %.1fs", delay)
                await asyncio.sleep(delay)
            self._upstream_cooldown.check(url)
            interval = self._upstream_cooldown.navigation_interval(url)
            if self._navigation_jitter_enabled:
                interval *= random.uniform(1.0, 1.8)
            self._next_navigation_at = time.monotonic() + interval

    async def _goto_with_retry(
        self,
        url: str,
        max_retries: int = 4,
        *,
        wait_until: str = "domcontentloaded",
        timeout_ms: int = 45000,
        fallback_wait_until: str = "commit",
    ) -> Optional[Response]:
        """Navigate to a URL, retrying on transient network/navigation errors."""
        last_error = None
        for attempt in range(max_retries):
            try:
                self._upstream_cooldown.check(url)
                await self._pace_navigation(url)
                response = await self._navigate_once(url, wait_until=wait_until, timeout_ms=timeout_ms)
                await self._recover_stale_app_shell(
                    url,
                    wait_until=wait_until,
                    timeout_ms=timeout_ms,
                )
                return response
            except Exception as e:
                last_error = e
                if self._is_transient_goto_error(e):
                    if self._navigation_target_reached(url):
                        logger.warning(
                            f"Navigation reported transient error but target URL is reached; continuing: {e}"
                        )
                        await self._recover_stale_app_shell(
                            url,
                            wait_until=wait_until,
                            timeout_ms=timeout_ms,
                        )
                        return
                    logger.warning(f"Navigation transient failure (attempt {attempt + 1}/{max_retries}): {e}")
                    if attempt < max_retries - 1:
                        await asyncio.sleep(min(1.0 + attempt * 1.5, 5.0))
                        continue
                    break
                raise

        if fallback_wait_until and fallback_wait_until != wait_until:
            try:
                self._upstream_cooldown.check(url)
                logger.warning(
                    f"Navigation failed after {max_retries} {wait_until} attempts; "
                    f"trying {fallback_wait_until} fallback for {url}: {last_error}"
                )
                await self._pace_navigation(url)
                response = await self._navigate_once(
                    url,
                    wait_until=fallback_wait_until,
                    timeout_ms=min(timeout_ms, 20000),
                )
                try:
                    await self.page.wait_for_load_state(wait_until, timeout=10000)
                except Exception as settle_error:
                    logger.warning(
                        f"Navigation reached {fallback_wait_until} but did not settle to "
                        f"{wait_until}: {settle_error}"
                    )
                await self._recover_stale_app_shell(
                    url,
                    wait_until=wait_until,
                    timeout_ms=timeout_ms,
                )
                return response
            except UpstreamAccessDeferred:
                raise
            except Exception as fallback_error:
                last_error = fallback_error
                if self._is_transient_goto_error(fallback_error) and self._navigation_target_reached(url):
                    logger.warning(
                        f"Fallback navigation reported transient error but target URL is reached; "
                        f"continuing: {fallback_error}"
                    )
                    await self._recover_stale_app_shell(
                        url,
                        wait_until=wait_until,
                        timeout_ms=timeout_ms,
                    )
                    return
        raise RuntimeError(f"Navigation failed after {max_retries} attempts for {url}: {last_error}") from last_error

    async def _execute_buy(
        self,
        event_id: str,
        event_slug: str,
        outcome: str,
        amount_usdc: float,
        market_slug: Optional[str] = None,
        market_title: Optional[str] = None,
        signal_price: Optional[float] = None,
        max_price_drift: Optional[float] = None,
        condition_id: Optional[str] = None,
    ):
        """Execute a BUY order on the Polymtrade event page.

        We open a fresh page for each BUY. The persistent portfolio page can be
        in the middle of its position-event carousel; reusing it causes the
        carousel to rotate away from events where the Bridge account has no
        open position. A new page starts from a clean state and keeps the
        target event stable.
        """
        if not self.context:
            raise RuntimeError("Browser context not initialized")

        trade_page = await self.context.new_page()
        try:
            with self._page_scope(trade_page):
                return await self._execute_buy_on_page(
                    event_id, event_slug, outcome, amount_usdc,
                    market_slug=market_slug, market_title=market_title,
                    signal_price=signal_price, max_price_drift=max_price_drift,
                    condition_id=condition_id,
                )
        finally:
            try:
                await trade_page.close()
            except Exception:
                pass

    async def _execute_buy_on_page(
        self,
        event_id: str,
        event_slug: str,
        outcome: str,
        amount_usdc: float,
        market_slug: Optional[str] = None,
        market_title: Optional[str] = None,
        signal_price: Optional[float] = None,
        max_price_drift: Optional[float] = None,
        condition_id: Optional[str] = None,
    ):
        """Internal BUY implementation that operates on ``self.page``."""
        # Fallback URL without eventId. Polymtrade redirects this to the canonical
        # event URL and it can be more reliable when the portfolio carousel would
        # otherwise rotate away from an event where we have no open position.
        fallback_url = (
            f"{self.base_url}/portfolio?eventSlug={event_slug}"
            f"&eventSource=polymarket"
        )
        market_url = (
            f"{self.base_url}/portfolio?eventId={event_id}"
            f"&eventSlug={event_slug}&eventSource=polymarket"
            if event_id
            else fallback_url
        )
        if event_slug and not self._is_short_cycle_updown_market(market_slug):
            market_url = f"{self.base_url}/event/{urllib.parse.quote(event_slug, safe='')}"
        logger.info(f"Navigating to {market_url}")
        stage_started_at = time.perf_counter()
        await self._goto_with_retry(
            market_url,
            wait_until=self._navigation_wait_until_for_market(market_slug),
        )
        self._observe_trade_stage("BUY", market_slug, "navigate", stage_started_at)
        page_ready_timeout = self._buy_page_ready_timeout_for_market(market_slug)
        target_visible_timeout = self._target_visible_timeout_for_market(market_slug)
        stage_started_at = time.perf_counter()
        if not await self._wait_for_page_ready(
            timeout=page_ready_timeout,
            market_title=market_title,
            event_id=event_id,
            market_slug=market_slug,
            outcome=outcome,
        ):
            logger.warning("Event page content did not render in time; proceeding anyway")
        self._observe_trade_stage("BUY", market_slug, "page_ready", stage_started_at)

        # Pre-flight balance check: fail fast if we can read the balance and it
        # is clearly insufficient. This avoids entering the modal retry loop when
        # the account simply cannot afford the trade.
        stage_started_at = time.perf_counter()
        balance = await self._get_usdc_balance()
        self._observe_trade_stage("BUY", market_slug, "balance_check", stage_started_at)
        if balance is not None and balance < amount_usdc * 1.05:
            raise RuntimeError(
                f"Insufficient balance for BUY: available {balance:.4f} USDC, "
                f"required ~{amount_usdc * 1.05:.4f} USDC (including 5% buffer)"
            )

        # On Polymtrade a network/token selection modal may pop up when the user
        # first clicks an outcome. We try to actively select Polygon/USDC in the
        # modal; if that fails we fall back to dismissing it. If the modal keeps
        # coming back, the account likely lacks sufficient deposit balance.
        buy_dialog_open = False
        outcome_selected = False
        selected_quote = None
        buy_attempts = self._buy_attempts_for_market(market_slug)
        dialog_detect_timeout = self._dialog_detect_timeout_for_market(market_slug)
        root_event_route_attempted = False
        canonical_slug_attempted = False
        search_result_attempted = False
        root_event_route_available = bool(event_id or event_slug) and not self._is_short_cycle_updown_market(market_slug)
        search_result_route_available = bool(event_slug) and not self._is_short_cycle_updown_market(market_slug)
        extra_attempts = (
            (1 if root_event_route_available else 0)
            + (1 if condition_id else 0)
            + (1 if search_result_route_available else 0)
        )
        for attempt in range(buy_attempts + extra_attempts):
            # The portfolio page auto-rotates through the user's position events.
            # Instead of waiting for the exact eventId to appear in the URL, we
            # verify the target market/outcome content is actually rendered. If
            # the carousel rotated away, we re-navigate to bring it back.
            stage_started_at = time.perf_counter()
            if not await self._is_target_event_visible(
                outcome,
                market_slug=market_slug,
                market_title=market_title,
                event_id=event_id,
                event_slug=event_slug,
                timeout=target_visible_timeout,
            ):
                self._observe_trade_stage("BUY", market_slug, "target_visible", stage_started_at)
                current_url = self.page.url if self.page else ""
                logger.warning(
                    f"Target market content not visible (attempt {attempt + 1}); "
                    f"current URL: {current_url}"
                )
                if attempt < buy_attempts - 1:
                    if await self._open_target_market_from_portfolio_row(
                        market_slug=market_slug, market_title=market_title
                    ):
                        await asyncio.sleep(self._portfolio_row_settle_seconds_for_market(market_slug))
                        continue
                    target_url = fallback_url if attempt % 2 else market_url
                    logger.info(f"Re-navigating to {target_url}")
                    await self._goto_with_retry(
                        target_url,
                        wait_until=self._navigation_wait_until_for_market(market_slug),
                    )
                    await asyncio.sleep(self._retry_navigation_settle_seconds_for_market(market_slug))
                    continue
                if not root_event_route_attempted and root_event_route_available:
                    root_event_route_attempted = True
                    root_event_url = (
                        f"{self.base_url}/?eventId={event_id}"
                        f"&eventSlug={event_slug}&eventSource=polymarket"
                        if event_id
                        else f"{self.base_url}/?eventSlug={event_slug}&eventSource=polymarket"
                    )
                    logger.info(
                        "Target market missing on portfolio route; retrying on root event route %s",
                        root_event_url,
                    )
                    await self._goto_with_retry(
                        root_event_url,
                        wait_until=self._navigation_wait_until_for_market(market_slug),
                    )
                    await asyncio.sleep(self._retry_navigation_settle_seconds_for_market(market_slug))
                    continue
                if not canonical_slug_attempted:
                    canonical_slug_attempted = True
                    canonical_slug = await self._canonical_market_slug_for_condition(condition_id)
                    if canonical_slug and canonical_slug != event_slug:
                        logger.info(
                            "Target market missing; retrying once with CLOB canonical slug %s",
                            canonical_slug,
                        )
                        market_slug = canonical_slug
                        canonical_url = (
                            f"{self.base_url}/?eventSlug={canonical_slug}"
                            "&eventSource=polymarket"
                        )
                        await self._goto_with_retry(
                            canonical_url,
                            wait_until=self._navigation_wait_until_for_market(market_slug),
                        )
                        await asyncio.sleep(self._retry_navigation_settle_seconds_for_market(market_slug))
                        continue
                if not search_result_attempted and search_result_route_available:
                    search_result_attempted = True
                    logger.info(
                        "Target market missing on direct routes; trying exact in-page search result"
                    )
                    if await self._open_target_market_from_search_results(
                        event_slug=event_slug,
                        market_title=market_title,
                    ):
                        await asyncio.sleep(self._retry_navigation_settle_seconds_for_market(market_slug))
                        continue
                await self._capture_target_market_diagnostics(
                    market_slug=market_slug,
                    market_title=market_title,
                    outcome=outcome,
                    condition_id=condition_id,
                )
                raise RuntimeError(
                    f"Target market content never appeared for {market_title or market_slug}"
                )
            self._observe_trade_stage("BUY", market_slug, "target_visible", stage_started_at)

            try:
                stage_started_at = time.perf_counter()
                selection_result = await self._select_polymtrade_outcome(
                    outcome, market_slug=market_slug, market_title=market_title
                )
                self._observe_trade_stage("BUY", market_slug, "select_outcome", stage_started_at)
                if isinstance(selection_result, dict):
                    quoted_price = self._extract_quoted_price(
                        selection_result.get("label", "")
                    )
                    if quoted_price is not None:
                        selected_quote = quoted_price
                        if signal_price is not None and max_price_drift is not None:
                            quote_drift = selected_quote - signal_price
                            if quote_drift > max_price_drift:
                                raise LastMilePriceDriftError(
                                    signal_price=signal_price,
                                    quoted_price=selected_quote,
                                    max_price_drift=max_price_drift,
                                )
                outcome_selected = True
            except RuntimeError as e:
                if "Could not select outcome" in str(e):
                    logger.warning(f"Outcome selection failed (attempt {attempt + 1}): {e}")
                    if attempt < buy_attempts - 1:
                        # Categorical pages sometimes render rows lazily; wait
                        # a bit and try again without reloading first.
                        await asyncio.sleep(1.5)
                        continue
                    raise
                raise

            await asyncio.sleep(self._post_outcome_settle_seconds_for_market(market_slug))

            if await self._is_network_modal_open():
                logger.info(f"Network modal open after outcome click (attempt {attempt + 1}), handling")
                if await self._is_deposit_or_insufficient_modal_open():
                    raise RuntimeError(
                        "Insufficient balance for BUY: deposit modal is blocking the trade. "
                        "The Bridge account needs USDC balance or a deposit."
                    )
                # First try to actually select a network/token.
                handled = await self._select_network_and_token_in_modal()
                if not handled:
                    handled = await self._dismiss_modal_dialogs()
                if not handled:
                    raise RuntimeError("Could not handle network/deposit modal")
                await asyncio.sleep(0.5)
                continue

            stage_started_at = time.perf_counter()
            if await self._is_buy_dialog_open(timeout=dialog_detect_timeout):
                self._observe_trade_stage("BUY", market_slug, "dialog_detect", stage_started_at)
                logger.info("Buy dialog detected after outcome click")
                buy_dialog_open = True
                break
            self._observe_trade_stage("BUY", market_slug, "dialog_detect", stage_started_at)

            logger.warning(f"Buy dialog not detected after outcome click (attempt {attempt + 1}), retrying")
            # Page may have navigated; give it a moment to settle before retrying.
            await asyncio.sleep(1.0)

        if not buy_dialog_open:
            if await self._is_network_modal_open():
                if await self._is_deposit_or_insufficient_modal_open():
                    raise RuntimeError(
                        "Insufficient balance for BUY: deposit modal is blocking the trade. "
                        "The Bridge account needs USDC balance or a deposit."
                    )
                raise RuntimeError(
                    "Network/deposit modal keeps blocking the trade. "
                    "The Bridge account probably has insufficient USDC balance or needs a deposit."
                )
            if not outcome_selected:
                raise RuntimeError("Could not select outcome after retries")
            try:
                screenshot_path = "/tmp/trade_buy_dialog_open_error.png"
                await self.page.screenshot(path=screenshot_path)
                logger.warning(f"Buy dialog open error screenshot saved: {screenshot_path}")
            except Exception:
                pass
            raise RuntimeError("Could not open buy dialog after outcome click")

        # Final safety check before entering the amount.
        if await self._is_network_modal_open():
            if await self._is_deposit_or_insufficient_modal_open():
                raise RuntimeError(
                    "Insufficient balance for BUY: deposit modal is blocking the trade. "
                    "The Bridge account needs USDC balance or a deposit."
                )
            if not await self._select_network_and_token_in_modal():
                await self._dismiss_modal_dialogs()
            await asyncio.sleep(0.3)
            if await self._is_network_modal_open():
                raise RuntimeError("Network/deposit modal blocked trade")

        # Capture pre-trade baseline for post-execution verification.
        stage_started_at = time.perf_counter()
        baseline = await self._capture_buy_baseline(
            outcome, market_slug=market_slug, market_title=market_title
        )
        self._observe_trade_stage("BUY", market_slug, "baseline", stage_started_at)

        # Enter amount in the buy dialog
        stage_started_at = time.perf_counter()
        await self._enter_amount(amount_usdc)
        self._observe_trade_stage("BUY", market_slug, "enter_amount", stage_started_at)

        # Submit the buy order
        stage_started_at = time.perf_counter()
        await self._click_buy_button(
            timeout=self._submit_button_timeout_for_market(market_slug),
        )
        self._observe_trade_stage("BUY", market_slug, "click_submit", stage_started_at)

        # Wait for confirmation
        stage_started_at = time.perf_counter()
        await self._confirm_trade(timeout=self._confirm_timeout_for_market(market_slug))
        self._observe_trade_stage("BUY", market_slug, "submit_confirm", stage_started_at)

        return {
            "status": "executed",
            "side": "BUY",
            "outcome": outcome,
            "amount_usdc": amount_usdc,
            "event_id": event_id,
            "event_slug": event_slug,
            "baseline": baseline,
            "submitted_quote": selected_quote,
        }

    async def _execute_sell(
        self,
        event_id: str,
        event_slug: str,
        outcome: str,
        amount_usdc: float,
        size_shares: Optional[float] = None,
        market_slug: Optional[str] = None,
        market_title: Optional[str] = None,
    ):
        """Execute a SELL order on the Polymtrade event page.

        The position card on the event page exposes a sell button. Clicking it
        opens a dialog with input[name='soldAmount'] and #sellbtn. If size_shares
        is provided we sell that many shares; otherwise we sell the full position.
        """
        market_url = (
            f"{self.base_url}/portfolio?eventId={event_id}"
            f"&eventSlug={event_slug}&eventSource=polymarket"
            if event_id
            else f"{self.base_url}/portfolio?eventSlug={event_slug}&eventSource=polymarket"
        )
        if event_slug and not self._is_short_cycle_updown_market(market_slug):
            market_url = f"{self.base_url}/event/{urllib.parse.quote(event_slug, safe='')}"
        logger.info(f"Navigating to event page for SELL: {market_url}")
        stage_started_at = time.perf_counter()
        await self._goto_with_retry(
            market_url,
            wait_until=self._navigation_wait_until_for_market(market_slug),
        )
        self._observe_trade_stage("SELL", market_slug, "navigate", stage_started_at)
        page_ready_timeout = self._page_ready_timeout_for_market(market_slug)
        target_visible_timeout = self._target_visible_timeout_for_market(market_slug)
        stage_started_at = time.perf_counter()
        if not await self._wait_for_page_ready(
            timeout=page_ready_timeout,
            market_title=market_title,
            event_id=event_id,
            market_slug=market_slug,
            outcome=outcome,
        ):
            logger.warning("Event page content did not render in time for SELL; proceeding anyway")
        self._observe_trade_stage("SELL", market_slug, "page_ready", stage_started_at)

        # Dismiss any network/token modal before trying to open the sell dialog.
        if await self._is_network_modal_open():
            if await self._is_deposit_or_insufficient_modal_open():
                raise RuntimeError(
                    "Insufficient balance/deposit modal blocked SELL. "
                    "The Bridge account needs USDC balance or a deposit."
                )
            logger.info("Network modal open before SELL, handling")
            handled = await self._select_network_and_token_in_modal()
            if not handled:
                handled = await self._dismiss_modal_dialogs()
            if not handled:
                raise RuntimeError("Could not handle network/deposit modal before SELL")
            await asyncio.sleep(0.5)

        # Open the sell dialog for the position matching the outcome, retrying if
        # a modal or lazy rendering interferes.
        sell_dialog_open = False
        sell_dialog_attempts = self._sell_dialog_attempts_for_market(market_slug)
        dialog_detect_timeout = self._dialog_detect_timeout_for_market(market_slug)
        search_result_attempted = False
        search_result_route_available = bool(event_slug) and not self._is_short_cycle_updown_market(market_slug)
        for attempt in range(sell_dialog_attempts + (1 if search_result_route_available else 0)):
            stage_started_at = time.perf_counter()
            if not await self._is_target_event_visible(
                outcome,
                market_slug=market_slug,
                market_title=market_title,
                event_id=event_id,
                event_slug=event_slug,
                timeout=target_visible_timeout,
            ):
                self._observe_trade_stage("SELL", market_slug, "target_visible", stage_started_at)
                logger.warning(
                    "Target market content not visible before SELL attempt %s", attempt + 1
                )
                if attempt < sell_dialog_attempts - 1:
                    if await self._open_target_market_from_portfolio_row(
                        market_slug=market_slug, market_title=market_title
                    ):
                        await asyncio.sleep(self._portfolio_row_settle_seconds_for_market(market_slug))
                    else:
                        await self._goto_with_retry(
                            market_url,
                            wait_until=self._navigation_wait_until_for_market(market_slug),
                        )
                        await asyncio.sleep(self._retry_navigation_settle_seconds_for_market(market_slug))
                    continue
                if not search_result_attempted and search_result_route_available:
                    search_result_attempted = True
                    if await self._open_target_market_from_search_results(
                        event_slug=event_slug,
                        market_title=market_title,
                    ):
                        await asyncio.sleep(self._retry_navigation_settle_seconds_for_market(market_slug))
                        continue
                await self._capture_target_market_diagnostics(
                    market_slug=market_slug,
                    market_title=market_title,
                    outcome=outcome,
                    condition_id=None,
                )
                raise RuntimeError(
                    f"Target market content never appeared for SELL: {market_title or market_slug}"
                )
            self._observe_trade_stage("SELL", market_slug, "target_visible", stage_started_at)

            try:
                stage_started_at = time.perf_counter()
                await self._open_sell_dialog(
                    outcome, market_slug=market_slug, market_title=market_title
                )
                self._observe_trade_stage("SELL", market_slug, "open_dialog", stage_started_at)
            except RuntimeError as e:
                logger.warning(f"Open sell dialog failed (attempt {attempt + 1}): {e}")
                if attempt < sell_dialog_attempts - 1:
                    await asyncio.sleep(1.5)
                    continue
                raise

            await asyncio.sleep(0.8)

            if await self._is_network_modal_open():
                logger.info(f"Network modal open after SELL dialog attempt {attempt + 1}, handling")
                if await self._is_deposit_or_insufficient_modal_open():
                    raise RuntimeError(
                        "Insufficient balance/deposit modal blocked SELL. "
                        "The Bridge account needs USDC balance or a deposit."
                    )
                handled = await self._select_network_and_token_in_modal()
                if not handled:
                    handled = await self._dismiss_modal_dialogs()
                if not handled:
                    raise RuntimeError("Could not handle network/deposit modal during SELL")
                await asyncio.sleep(0.5)
                continue

            stage_started_at = time.perf_counter()
            if await self._is_sell_dialog_open(timeout=dialog_detect_timeout):
                self._observe_trade_stage("SELL", market_slug, "dialog_detect", stage_started_at)
                logger.info("Sell dialog detected")
                sell_dialog_open = True
                break
            self._observe_trade_stage("SELL", market_slug, "dialog_detect", stage_started_at)

            logger.warning(f"Sell dialog not detected after open attempt {attempt + 1}, retrying")
            await asyncio.sleep(1.0)

        if not sell_dialog_open:
            if await self._is_network_modal_open():
                if await self._is_deposit_or_insufficient_modal_open():
                    raise RuntimeError(
                        "Insufficient balance/deposit modal blocked SELL. "
                        "The Bridge account needs USDC balance or a deposit."
                    )
                raise RuntimeError(
                    "Network/deposit modal keeps blocking the SELL. "
                    "The Bridge account may need a network selection or deposit."
                )
            try:
                screenshot_path = "/tmp/trade_sell_dialog_open_error.png"
                await self.page.screenshot(path=screenshot_path)
                logger.warning(f"Sell dialog open error screenshot saved: {screenshot_path}")
            except Exception:
                pass
            raise RuntimeError("Could not open sell dialog after sell button click")

        # Final safety check before entering the amount.
        if await self._is_network_modal_open():
            if await self._is_deposit_or_insufficient_modal_open():
                raise RuntimeError(
                    "Insufficient balance/deposit modal blocked SELL. "
                    "The Bridge account needs USDC balance or a deposit."
                )
            if not await self._select_network_and_token_in_modal():
                await self._dismiss_modal_dialogs()
            await asyncio.sleep(0.3)
            if await self._is_network_modal_open():
                raise RuntimeError("Network/deposit modal blocked SELL")

        # Capture pre-trade baseline for post-execution verification.
        stage_started_at = time.perf_counter()
        baseline = await self._capture_sell_baseline(
            outcome, market_slug=market_slug, market_title=market_title
        )
        self._observe_trade_stage("SELL", market_slug, "baseline", stage_started_at)
        live_position_qty = baseline.get("position_quantity")
        if (
            live_position_qty is not None
            and size_shares is not None
            and size_shares > live_position_qty
            and live_position_qty > 0
        ):
            logger.warning(
                f"Clamping SELL shares from {size_shares} to live position {live_position_qty}"
            )
            size_shares = live_position_qty

        # The sell dialog works in shares, not USDC.
        stage_started_at = time.perf_counter()
        if size_shares is not None and size_shares > 0:
            entered = await self._enter_sell_shares(size_shares)
            if not entered:
                logger.warning("Could not enter sell shares, falling back to full")
                try:
                    await self.page.click("button#fullsell", timeout=3000)
                    logger.info("Selected full position sell (100%)")
                except Exception:
                    pass
        else:
            try:
                await self.page.click("button#fullsell", timeout=3000)
                logger.info("Selected full position sell (100%)")
            except Exception:
                logger.info("Full-sell button not found, using default amount")
        self._observe_trade_stage("SELL", market_slug, "enter_amount", stage_started_at)

        # Submit the sell order, retrying the button click if it is transiently stale.
        stage_started_at = time.perf_counter()
        for attempt in range(3):
            try:
                await self._click_sell_button(
                    timeout=self._submit_button_timeout_for_market(market_slug),
                )
                break
            except RuntimeError as e:
                logger.warning(f"Click sell button failed (attempt {attempt + 1}): {e}")
                if attempt < 2:
                    await asyncio.sleep(1.0)
                    continue
                raise
        self._observe_trade_stage("SELL", market_slug, "click_submit", stage_started_at)

        # Wait for confirmation
        stage_started_at = time.perf_counter()
        await self._confirm_trade(timeout=self._confirm_timeout_for_market(market_slug))
        self._observe_trade_stage("SELL", market_slug, "submit_confirm", stage_started_at)

        return {
            "status": "executed",
            "side": "SELL",
            "outcome": outcome,
            "amount_usdc": amount_usdc,
            "size_shares": size_shares,
            "event_id": event_id,
            "event_slug": event_slug,
            "baseline": baseline,
        }

    def _extract_market_keywords(self, market_slug: Optional[str] = None, market_title: Optional[str] = None) -> list:
        """Extract searchable keywords from a market slug or title.

        Long English titles/slugs are split and common stop-words are removed so
        we can match the short translated labels rendered by Polymtrade.
        """
        import unicodedata

        # FIFA / common 3-letter country codes that Polymarket embeds in slugs
        # such as "fifwc-bra-hai". Maps code -> (english forms, chinese forms).
        code_aliases = {
            "arg": (["argentina"], ["阿根廷"]),
            "bel": (["belgium"], ["比利时"]),
            "bra": (["brazil"], ["巴西"]),
            "can": (["canada"], ["加拿大"]),
            "col": (["colombia"], ["哥伦比亚"]),
            "cpv": (["cape verde"], ["佛得角"]),
            "cro": (["croatia"], ["克罗地亚"]),
            "cur": (["curacao", "curaçao"], ["库拉索"]),
            "den": (["denmark"], ["丹麦"]),
            "ecu": (["ecuador"], ["厄瓜多尔"]),
            "eng": (["england"], ["英格兰"]),
            "esp": (["spain"], ["西班牙"]),
            "fra": (["france"], ["法国"]),
            "ger": (["germany"], ["德国"]),
            "hai": (["haiti"], ["海地"]),
            "hti": (["haiti"], ["海地"]),
            "irn": (["iran"], ["伊朗"]),
            "ita": (["italy"], ["意大利"]),
            "jpn": (["japan"], ["日本"]),
            "ksa": (["saudi arabia"], ["沙特阿拉伯"]),
            "mar": (["morocco"], ["摩洛哥"]),
            "mex": (["mexico"], ["墨西哥"]),
            "ned": (["netherlands"], ["荷兰"]),
            "por": (["portugal"], ["葡萄牙"]),
            "sco": (["scotland"], ["苏格兰"]),
            "sui": (["switzerland"], ["瑞士"]),
            "swe": (["sweden"], ["瑞典"]),
            "tun": (["tunisia"], ["突尼斯"]),
            "uru": (["uruguay"], ["乌拉圭"]),
            "usa": (["usa"], ["美国"]),
        }

        country_aliases = {
            "argentina": ["阿根廷"],
            "belgium": ["比利时"],
            "brazil": ["巴西"],
            "canada": ["加拿大"],
            "cape verde": ["佛得角"],
            "colombia": ["哥伦比亚"],
            "croatia": ["克罗地亚"],
            "curacao": ["库拉索"],
            "curaçao": ["库拉索"],
            "denmark": ["丹麦"],
            "ecuador": ["厄瓜多尔"],
            "england": ["英格兰"],
            "france": ["法国"],
            "germany": ["德国"],
            "haiti": ["海地"],
            "iran": ["伊朗"],
            "italy": ["意大利"],
            "japan": ["日本"],
            "mexico": ["墨西哥"],
            "morocco": ["摩洛哥"],
            "netherlands": ["荷兰"],
            "portugal": ["葡萄牙"],
            "saudi arabia": ["沙特阿拉伯"],
            "scotland": ["苏格兰"],
            "spain": ["西班牙"],
            "sweden": ["瑞典"],
            "switzerland": ["瑞士"],
            "tunisia": ["突尼斯"],
            "uruguay": ["乌拉圭"],
            "usa": ["美国"],
        }

        stop_words = {
            "will", "the", "a", "an", "be", "at", "in", "of", "for", "to", "by",
            "and", "or", "is", "are", "on", "vs", "with", "from", "as", "it",
            "their", "there", "this", "that", "these", "those", "i", "you", "he",
            "she", "we", "they", "my", "your", "his", "her", "our", "their",
            "score", "win", "lose", "reach", "final", "market", "event", "more",
            "than", "points", "matchup", "game", "winner", "top", "can", "qat",
            "draw", "world", "cup", "fifa", "fifwc", "2026", "nation", "national", "group",
            # Generic political terms that appear in many unrelated market titles.
            "presidential", "president", "election", "elections", "candidate",
            "candidates", "vote", "voting", "primary", "primaries", "general",
            "runoff", "ballot", "poll", "campaign", "debate", "nomination",
            # Esports/event-level words that should not anchor team rows.
            "team", "esports", "iem", "cologne", "major", "counter", "strike",
            "cs2", "bo3", "playoffs", "map", "handicap", "game1", "away",
            "home", "1pt5", "vit", "fal2", "ts7",
        }

        raw = " ".join(part for part in [market_title, market_slug] if part)
        # Normalize unicode (ç -> c) and drop combining marks so that the
        # following ASCII split keeps multi-byte characters intact.
        raw = unicodedata.normalize("NFKD", raw)
        raw = "".join(c for c in raw if not unicodedata.combining(c)).lower()
        # Remove dates like 2026-06-19 or 06/19/2026
        raw = re.sub(r"\b\d{4}[-/]\d{1,2}[-/]\d{1,2}\b", " ", raw)
        raw = re.sub(r"\b\d{1,2}[-/]\d{1,2}[-/]\d{4}\b", " ", raw)

        tokens = re.split(r"[^a-z0-9]+", raw)
        keywords = []
        seen = set()
        title_country_hits = set()
        if market_title:
            title_norm_for_codes = unicodedata.normalize("NFKD", market_title).lower()
            title_norm_for_codes = "".join(c for c in title_norm_for_codes if not unicodedata.combining(c))
            for en in country_aliases:
                if en in title_norm_for_codes:
                    title_country_hits.add(en)

        def add(k: str):
            k = k.strip()
            if not k or k in seen:
                return
            seen.add(k)
            keywords.append(k)

        if raw:
            month_aliases = {
                "january": ("1", "jan"),
                "february": ("2", "feb"),
                "march": ("3", "mar"),
                "april": ("4", "apr"),
                "may": ("5", "may"),
                "june": ("6", "jun"),
                "july": ("7", "jul"),
                "august": ("8", "aug"),
                "september": ("9", "sep"),
                "october": ("10", "oct"),
                "november": ("11", "nov"),
                "december": ("12", "dec"),
            }
            title_for_dates = unicodedata.normalize("NFKD", raw).lower()
            title_for_dates = "".join(c for c in title_for_dates if not unicodedata.combining(c))
            for month_name, (month_num, month_short) in month_aliases.items():
                for match in re.finditer(rf"\b{month_name}\s+(\d{{1,2}})\b", title_for_dates):
                    day = str(int(match.group(1)))
                    add(f"{month_name} {day}")
                    add(f"{month_short} {day}")
                    add(f"{month_num}月{day}日")
                    add(f"{month_num}月{day}")

        # Extract tokens; expand known country codes and country names.
        for t in tokens:
            t = t.strip()
            if not t or t in stop_words or len(t) <= 1:
                continue
            # 3-letter country code -> expand to full country name + Chinese
            if t in code_aliases:
                if title_country_hits and not any(en in title_country_hits for en in code_aliases[t][0]):
                    continue
                for en in code_aliases[t][0]:
                    add(en)
                for zh in code_aliases[t][1]:
                    add(zh)
                continue
            # Drop generic 2-letter alphabetic tokens, but keep esports/team
            # names like "g2" that carry a digit and are meaningful outcomes.
            if len(t) == 2 and t.isalpha() and t != "us":
                continue
            add(t)
            if t in country_aliases:
                for zh in country_aliases[t]:
                    add(zh)

        # Add full country names/phrases that appear in the title (handles
        # multi-word names like "Cape Verde" or "Saudi Arabia").
        if market_title:
            title_norm = unicodedata.normalize("NFKD", market_title).lower()
            title_norm = re.sub(r"\b\d{4}[-/]\d{1,2}[-/]\d{1,2}\b", " ", title_norm)
            title_norm = re.sub(r"\b\d{1,2}[-/]\d{1,2}[-/]\d{4}\b", " ", title_norm)
            for en, zh_list in country_aliases.items():
                if en in title_norm:
                    add(en)
                    for zh in zh_list:
                        add(zh)

        # For non-country markets (WNBA team names, etc.) keep significant
        # phrases from the title so "Toronto Tempo" can match as a phrase.
        if market_title:
            title_norm = unicodedata.normalize("NFKD", market_title).lower()
            title_norm = re.sub(r"[^\w\s]", " ", title_norm)
            title_norm = re.sub(r"\b\d{4}[-/]\d{1,2}[-/]\d{1,2}\b", " ", title_norm)
            title_norm = re.sub(r"\b\d{1,2}[-/]\d{1,2}[-/]\d{4}\b", " ", title_norm)
            title_tokens = [
                w for w in title_norm.split()
                if w and w not in stop_words and len(w) > 2
            ]
            for i in range(len(title_tokens)):
                for j in range(i + 1, min(i + 4, len(title_tokens) + 1)):
                    phrase = " ".join(title_tokens[i:j])
                    if len(phrase) >= 6:
                        add(phrase)

        return keywords

    @staticmethod
    def _select_outcome_script() -> str:
        """Return the browser-side outcome selector script.

        Polymtrade renders categorical event pages as a list of outcome rows
        (e.g. "荷兰  是 77¢ / 否 25¢"). We first try to anchor on the small
        text element that contains the market keyword (country/team name), then
        walk up to the nearest row that exposes the Yes/No side buttons. This
        avoids clicking the large outer event card that also contains the
        keyword somewhere in its body.
        """
        return """
        (args) => {
            const [outcome, sideLabels, keywords, binaryOutcomeMode, trustedClickMode, identityKeywordsArg] = args;
            const textOf = (el) => (el ? (el.innerText || el.textContent || "").trim() : "");
            const norm = (s) => (s || "").toLowerCase().replace(/\\s+/g, " ").trim();

            function isDateIdentityKeyword(keyword) {
                const value = norm(keyword);
                return /^(january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sep|oct|nov|dec) \\d{1,2}$/.test(value)
                    || /^\\d{1,2}月\\d{1,2}日?$/.test(value);
            }

            const identityKeywords = Array.isArray(identityKeywordsArg) && identityKeywordsArg.length > 0
                ? identityKeywordsArg
                : keywords.filter(isDateIdentityKeyword);

            function matchesRequiredIdentity(text) {
                if (identityKeywords.length === 0) return true;
                const value = norm(text);
                return identityKeywords.some(keyword => value.includes(norm(keyword)));
            }

            function matchesSideLabel(text) {
                const t = norm(text);
                // Side buttons are short labels like "是 77¢" or "否 25¢".
                // Long texts belong to event cards, not side buttons.
                if (t.length > 40) return false;
                for (const label of sideLabels) {
                    const l = label.toLowerCase();
                    // On binary markets, "Up Or Down" is a navigation/category
                    // label, not the tradable "Up" outcome.  Only accept the
                    // bare outcome or an outcome followed immediately by a
                    // quoted price (for example "Up 66¢").
                    if (binaryOutcomeMode && (l === 'up' || l === 'down')) {
                        if (t === l) return true;
                        if (t.startsWith(l + ' ')) {
                            const suffix = t.slice(l.length).trim();
                            return /^[\\d$¢]/.test(suffix);
                        }
                        continue;
                    }
                    if (t === l || t.startsWith(l + " ") || t.endsWith(" " + l) || t.includes(" " + l + " ")) {
                        return true;
                    }
                }
                return false;
            }

            function isClickable(el) {
                if (!el) return false;
                const tag = el.tagName;
                const role = el.getAttribute("role");
                const cls = (el.getAttribute("class") || "").toLowerCase();
                // Polymtrade side buttons use the class "button ... cursor-pointer".
                // We intentionally do NOT treat every cursor-pointer element as a
                // button to avoid matching large event cards.
                return tag === "BUTTON"
                    || tag === "A"
                    || role === "button"
                    || cls.includes("button")
                    || el.onclick
                    || el.getAttribute("tabindex") === "0";
            }

            function clickableAncestor(el) {
                let cur = el;
                for (let depth = 0; depth < 5 && cur; depth++, cur = cur.parentElement) {
                    if (isClickable(cur)) return cur;
                }
                return el;
            }

            function clickTarget(el) {
                const target = clickableAncestor(el);
                target.scrollIntoView({block: "center", inline: "center"});
                if (trustedClickMode) {
                    document.querySelectorAll('[data-polyhermes-outcome-target="true"]').forEach(node => {
                        node.removeAttribute('data-polyhermes-outcome-target');
                    });
                    target.setAttribute('data-polyhermes-outcome-target', 'true');
                } else {
                    target.click();
                }
                return target;
            }

            function isInsideComments(el) {
                while (el) {
                    const cls = (el.getAttribute("class") || "").toLowerCase();
                    if (cls.includes("comment") || cls.includes("review")) return true;
                    el = el.parentElement;
                }
                return false;
            }

            function isInNoise(el) {
                // Ignore anchors inside navigation, sidebar, header, footer, or
                // modal overlays to avoid clicking top-bar language/search items.
                // We match whole class tokens so that Tailwind utilities like
                // "bg-sidebar" or "sidebar-wrapper" do not mask the main content.
                function hasClassToken(cls, token) {
                    const re = new RegExp("(^|\\s)" + token + "($|\\s)");
                    return re.test(cls);
                }
                while (el) {
                    const tag = el.tagName;
                    const cls = (el.getAttribute("class") || "").toLowerCase();
                    if (
                        tag === "HEADER" ||
                        tag === "NAV" ||
                        tag === "ASIDE" ||
                        tag === "FOOTER" ||
                        hasClassToken(cls, "sidebar") ||
                        hasClassToken(cls, "header") ||
                        hasClassToken(cls, "breadcrumb") ||
                        hasClassToken(cls, "dialog") ||
                        hasClassToken(cls, "modal") ||
                        hasClassToken(cls, "overlay")
                    ) {
                        return true;
                    }
                    el = el.parentElement;
                }
                return false;
            }

            function findSideButtons(container) {
                const buttons = [];
                const candidates = Array.from(container.querySelectorAll("*"));
                for (const c of candidates) {
                    if (isClickable(c) && matchesSideLabel(textOf(c))) {
                        buttons.push(clickableAncestor(c));
                    }
                }
                return buttons;
            }

            function scoreText(text) {
                const t = norm(text);
                let s = 0;
                for (const kw of keywords) {
                    if (t.includes(kw.toLowerCase())) s += 1;
                }
                return s;
            }

            // Fast path for single-market binary Up/Down pages. These short-
            // cycle markets do not need categorical row anchoring, and avoiding
            // scroll/lazy-row discovery keeps the submit path tight.
            if (binaryOutcomeMode) {
                const binaryButtons = Array.from(document.querySelectorAll("button, [role='button'], a, div, span"))
                    .filter(el => isClickable(el) && !isInNoise(el));
                for (const sideLabel of sideLabels) {
                    const l = sideLabel.toLowerCase();
                    const target = binaryButtons.find(b => {
                        const t = norm(textOf(b));
                        if (t.length > 40) return false;
                        if (t === l) return true;
                        if (t.startsWith(l + " ")) {
                            const suffix = t.slice(l.length).trim();
                            if (/(^|\\s)(up|down|涨|跌|上涨|下跌)(\\s|$)/.test(suffix)) return false;
                            return /^[\\d$¢]/.test(suffix);
                        }
                        return false;
                    });
                    if (target) {
                        const clicked = clickTarget(target);
                        return {
                            clicked: true,
                            label: textOf(clicked),
                            rowScore: 0,
                            rowText: textOf(clicked).slice(0, 80),
                            strategy: "binary-fast"
                        };
                    }
                }
            }

            // Strategy 1: anchor on the smallest visible text element that
            // contains a keyword, then walk up to the nearest row with side
            // buttons. This is the primary path for categorical pages.
            const leafSelectors = "span, div, p, h1, h2, h3, h4, h5, h6, a, button, li";
            const anchors = [];
            for (const leaf of document.querySelectorAll(leafSelectors)) {
                const t = textOf(leaf);
                if (!t || t.length > 80) continue;
                if (isInsideComments(leaf) || isInNoise(leaf)) continue;
                const s = scoreText(t);
                if (s > 0 && matchesRequiredIdentity(t)) {
                    anchors.push({ el: leaf, text: t, score: s });
                }
            }
            // Prefer the most specific anchor (shortest exact text), then
            // highest keyword score.
            anchors.sort((a, b) => a.text.length - b.text.length || b.score - a.score);

            for (const anchor of anchors) {
                let el = anchor.el;
                for (let depth = 0; depth < 8 && el; depth++) {
                    const btns = findSideButtons(el);
                    if (btns.length >= 1 && matchesRequiredIdentity(textOf(el))) {
                        for (const sideLabel of sideLabels) {
                            const l = sideLabel.toLowerCase();
                            const target = btns.find(b => {
                                const t = norm(textOf(b));
                                return t === l || t.startsWith(l + " ") || t.endsWith(" " + l) || t.includes(" " + l + " ");
                            });
                            if (target) {
                                const clicked = clickTarget(target);
                                return {clicked: true, label: textOf(clicked), rowScore: anchor.score, rowText: textOf(el).slice(0, 80), identityMatched: true, strategy: "anchor"};
                            }
                        }
                        // Fallback: click the first side button we found.
                        const clicked = clickTarget(btns[0]);
                        return {clicked: true, label: textOf(clicked), rowScore: anchor.score, rowText: textOf(el).slice(0, 80), identityMatched: true, strategy: "anchor-fallback"};
                    }
                    el = el.parentElement;
                }
            }

            // Strategy 2: score candidate rows and pick the smallest row that
            // contains side buttons and the most keywords.
            const rows = Array.from(document.querySelectorAll('li, [role="listitem"], section, article, div'))
                .filter(row => !isInNoise(row));
            const scoredRows = rows
                .map(row => {
                    const rowText = textOf(row);
                    const titleEl = row.querySelector("h1,h2,h3,h4,h5,h6");
                    const titleScore = titleEl ? scoreText(textOf(titleEl)) : 0;
                    const fullScore = scoreText(rowText);
                    const btns = findSideButtons(row);
                    return {
                        row,
                        fullScore,
                        titleScore,
                        score: fullScore + titleScore * 2,
                        identityMatch: matchesRequiredIdentity(rowText),
                        textLength: rowText.length,
                        btns,
                        rowText: rowText.slice(0, 80),
                    };
                })
                .filter(item => item.score > 0 && item.identityMatch && item.btns.length > 0)
                .sort((a, b) => {
                    if (b.score !== a.score) return b.score - a.score;
                    return a.textLength - b.textLength;
                });
            const bestScore = scoredRows.length > 0 ? scoredRows[0].score : 0;

            for (const { row, score, btns } of scoredRows) {
                for (const sideLabel of sideLabels) {
                    const l = sideLabel.toLowerCase();
                    const target = btns.find(b => {
                        const t = norm(textOf(b));
                        return t === l || t.startsWith(l + " ") || t.endsWith(" " + l) || t.includes(" " + l + " ");
                    });
                    if (target) {
                        const clicked = clickTarget(target);
                        return {clicked: true, label: textOf(clicked), rowScore: score, rowText: textOf(row).slice(0, 80), identityMatched: true, strategy: "row-score"};
                    }
                }
            }

            // Binary Up/Down pages have one market on the event page and the
            // actionable labels are the outcomes themselves. Market keywords
            // may only appear in the page title, so row scoring can be 0 even
            // while the correct short "Up"/"Down" button is visible.
            if (binaryOutcomeMode) {
                const allButtons = Array.from(document.querySelectorAll("button, [role='button'], a, div, span"))
                    .filter(el => isClickable(el) && !isInNoise(el));
                for (const sideLabel of sideLabels) {
                    const l = sideLabel.toLowerCase();
                    const target = allButtons.find(b => {
                        const t = norm(textOf(b));
                        if (t.length > 40) return false;
                        return t === l || t.startsWith(l + " ") || t.endsWith(" " + l) || t.includes(" " + l + " ");
                    });
                    if (target) {
                        const clicked = clickTarget(target);
                        return {
                            clicked: true,
                            label: textOf(clicked),
                            rowScore: bestScore,
                            rowText: textOf(clicked).slice(0, 80),
                            strategy: "binary-global"
                        };
                    }
                }
            }

            // Fallback: search globally only when we have no market-specific
            // keywords. On multi-market event pages, a global Yes/No fallback
            // can click the wrong row.
            if (keywords.length > 0) {
                return {
                    clicked: false,
                    bestScore: bestScore,
                    keywords: keywords,
                    identityKeywords: identityKeywords,
                    skippedGlobalFallback: true
                };
            }

            const xpath = "//*[contains(text(), '" + outcome.replace(/'/g, "\\'") + "')]";
            const iter = document.evaluate(xpath, document, null, XPathResult.ORDERED_NODE_ITERATOR_TYPE, null);
            let node;
            while ((node = iter.iterateNext())) {
                let el = node;
                for (let i = 0; i < 10; i++) {
                    if (!el) break;
                    const btns = findSideButtons(el);
                    for (const sideLabel of sideLabels) {
                        const l = sideLabel.toLowerCase();
                        const target = btns.find(b => {
                            const t = norm(textOf(b));
                            return t === l || t.startsWith(l + " ") || t.endsWith(" " + l) || t.includes(" " + l + " ");
                        });
                        if (target) {
                            const clicked = clickTarget(target);
                            return {clicked: true, label: textOf(clicked), fallback: true};
                        }
                    }
                    el = el.parentElement;
                }
            }
            return {clicked: false, bestScore: bestScore, keywords: keywords};
        }
        """

    @staticmethod
    def _required_market_identity_keywords(keywords: list[str]) -> list[str]:
        """Return date aliases that must be present in a selected market row."""
        month_pattern = (
            r"(?:january|february|march|april|may|june|july|august|"
            r"september|october|november|december|jan|feb|mar|apr|jun|"
            r"jul|aug|sep|oct|nov|dec)\s+\d{1,2}"
        )
        return [
            keyword
            for keyword in keywords
            if re.fullmatch(month_pattern, keyword, re.IGNORECASE)
            or re.fullmatch(r"\d{1,2}月\d{1,2}日?", keyword)
        ]

    @staticmethod
    def _extract_quoted_price(label: str) -> Optional[float]:
        """Extract a 0..1 probability from a short outcome button label."""
        if not label:
            return None
        cents = re.search(r"(\d+(?:\.\d+)?)\s*¢", label)
        if cents:
            value = float(cents.group(1)) / 100.0
            return value if 0 <= value <= 1 else None
        dollars = re.search(r"\$\s*(0(?:\.\d+)?|1(?:\.0+)?)", label)
        if dollars:
            value = float(dollars.group(1))
            return value if 0 <= value <= 1 else None
        return None

    @staticmethod
    def _is_binary_updown_market(
        market_slug: Optional[str] = None,
        market_title: Optional[str] = None,
    ) -> bool:
        raw = " ".join(part for part in [market_slug, market_title] if part).lower()
        return (
            "updown" in raw
            or "up-or-down" in raw
            or "up or down" in raw
            or ("bitcoin" in raw and "up" in raw and "down" in raw)
            or ("btc" in raw and "up" in raw and "down" in raw)
        )

    async def _select_polymtrade_outcome(
        self,
        outcome: str,
        market_slug: Optional[str] = None,
        market_title: Optional[str] = None,
        max_attempts: int = 4,
    ):
        """Click the Yes/No button for the chosen outcome on the event page.

        For categorical event pages (e.g. World Cup golden boot) Polymtrade lists
        several sub-markets. We use `market_slug`/`market_title` keywords to find
        the correct row, then click the side (Yes/No) button inside that row.

        This method retries with short waits to give lazy-rendered rows time to
        appear, and scrolls the target element into view before clicking to
        improve reliability.
        """
        outcome_norm = outcome.strip().lower()
        binary_updown = self._is_binary_updown_market(market_slug, market_title)
        if binary_updown and outcome_norm in ("up", "down"):
            if outcome_norm == "up":
                side_labels = ["Up", "UP", "涨", "上涨"]
            else:
                side_labels = ["Down", "DOWN", "跌", "下跌"]
        elif outcome_norm in ("yes", "是", "true"):
            side_labels = ["是", "Yes", "Buy Yes", "Long"]
        elif outcome_norm in ("no", "否", "false"):
            side_labels = ["否", "No", "Buy No", "Short"]
        else:
            # For custom outcome names (e.g. "France") default to Yes/是 side.
            side_labels = ["是", "Yes", outcome]

        keywords = self._extract_market_keywords(market_slug, market_title)
        if outcome_norm not in ("yes", "是", "true", "no", "否", "false"):
            outcome_keywords = self._extract_market_keywords(None, outcome)
            merged_keywords = []
            seen_keywords = set()
            for keyword in [*outcome_keywords, *keywords]:
                if keyword not in seen_keywords:
                    seen_keywords.add(keyword)
                    merged_keywords.append(keyword)
            keywords = merged_keywords
        identity_keywords = self._required_market_identity_keywords(keywords)
        last_result = None

        for attempt in range(max_attempts):
            # Lazy rows may need a moment; scroll the page to trigger rendering.
            if not (binary_updown and attempt == 0):
                try:
                    await self._evaluate_with_navigation_retry(
                        "() => { window.scrollTo(0, 0); }",
                        label="select_outcome.scroll_top",
                    )
                    await asyncio.sleep(0.2)
                    await self._evaluate_with_navigation_retry(
                        "() => { window.scrollTo(0, document.body.scrollHeight); }",
                        label="select_outcome.scroll_bottom",
                    )
                    await asyncio.sleep(0.2)
                except Exception:
                    pass

            result = await self._evaluate_with_navigation_retry(
                self._select_outcome_script(),
                [outcome, side_labels, keywords, binary_updown, True, identity_keywords],
                label="select_outcome.evaluate",
            )
            last_result = result

            if result and result.get("clicked"):
                if (
                    identity_keywords
                    and not binary_updown
                    and result.get("identityMatched") is not True
                ):
                    raise RuntimeError(
                        "Selected outcome row does not match required market identity: "
                        f"required={identity_keywords}, row={result.get('rowText')}"
                    )
                try:
                    clicked_el = await self.page.wait_for_selector(
                        '[data-polyhermes-outcome-target="true"]', timeout=1000
                    )
                    if not clicked_el:
                        raise RuntimeError("Selected outcome element disappeared before trusted click")
                    await clicked_el.scroll_into_view_if_needed()
                    await clicked_el.click(timeout=3000)
                    await clicked_el.evaluate(
                        "el => el.removeAttribute('data-polyhermes-outcome-target')"
                    )
                except Exception as e:
                    logger.warning(
                        f"Trusted outcome click failed (attempt {attempt + 1}/{max_attempts}): {e}"
                    )
                    if attempt < max_attempts - 1:
                        await asyncio.sleep(1.5)
                        continue
                    raise RuntimeError(f"Could not click selected outcome: {e}") from e
                logger.info(
                    f"Selected outcome: {outcome} -> {result.get('label')} "
                    f"(rowScore={result.get('rowScore')}, strategy={result.get('strategy')}, "
                    f"keywords={keywords}, attempt={attempt + 1})"
                )
                return result

            logger.warning(
                f"Outcome selection failed (attempt {attempt + 1}/{max_attempts}): "
                f"outcome={outcome}, keywords={keywords}, rowScore={result.get('bestScore') if result else None}"
            )
            if attempt < max_attempts - 1:
                # On the first failure, try revealing low-liquidity markets before
                # waiting and retrying.
                if attempt == 0:
                    await self._show_low_liquidity_markets()
                await asyncio.sleep(1.5)

        raise RuntimeError(
            f"Could not select outcome: {outcome} ({side_labels}), keywords={keywords}, "
            f"rowScore={last_result.get('bestScore') if last_result else None}"
        )

    async def _show_low_liquidity_markets(self) -> bool:
        """Click the 'show low-liquidity markets' toggle if it is currently hiding them.

        On categorical event pages Polymtrade hides low-liquidity markets by default.
        If the target market row is not visible, flipping this switch reveals it.
        """
        try:
            toggle = await self.page.query_selector('button[role="switch"][aria-checked="true"]')
            if not toggle:
                return False
            label = await toggle.get_attribute("aria-label") or ""
            label_lower = label.lower()
            # Match Chinese or English liquidity labels.
            if "低流动性" in label or "liquidity" in label_lower:
                logger.info(f"Clicking low-liquidity toggle to reveal hidden markets: {label}")
                await toggle.click()
                await asyncio.sleep(1.5)
                return True
        except Exception as e:
            logger.debug(f"Failed to toggle low-liquidity markets: {e}")
        return False

    async def _is_network_modal_open(self) -> bool:
        """Return True if the network/token selection modal is visible."""
        try:
            return await self.page.evaluate(
                """() => {
                    const modalTexts = ['选择网络和代币', '选择网络', '选择币种', 'Select Network', 'Select Token'];
                    const all = Array.from(document.querySelectorAll('*[role="dialog"], div, section'));
                    return all.some(d => {
                        if (!modalTexts.some(mt => (d.innerText || '').includes(mt))) return false;
                        // Ignore hidden elements; display:none can still report innerText in some browsers.
                        const rect = d.getBoundingClientRect();
                        const visible = rect.width > 0 && rect.height > 0 && d.style.display !== 'none';
                        return visible;
                    });
                }"""
            )
        except Exception as e:
            logger.warning(f"Failed to check modal state: {e}")
            return False

    async def _is_deposit_or_insufficient_modal_open(self) -> bool:
        """Return True if the visible network/token modal is actually a funding block."""
        try:
            return await self.page.evaluate(
                """() => {
                    const modalTexts = ['选择网络和代币', '选择网络', '选择币种', 'Select Network', 'Select Token'];
                    const fundingPattern = /deposit|充值|insufficient|余额不足|not enough/i;
                    const all = Array.from(document.querySelectorAll('*[role="dialog"], div, section, aside, [class*="modal"], [class*="chakra-modal"]'));
                    return all.some(d => {
                        const text = (d.innerText || '').trim();
                        if (!text || !modalTexts.some(mt => text.includes(mt))) return false;
                        if (!fundingPattern.test(text)) return false;
                        const rect = d.getBoundingClientRect();
                        return rect.width > 0 && rect.height > 0 && d.style.display !== 'none';
                    });
                }"""
            )
        except Exception as e:
            logger.warning(f"Failed to check deposit modal state: {e}")
            return False

    async def _select_network_and_token_in_modal(
        self,
        preferred_network: str = "Polygon",
        preferred_token: str = "USDC",
    ) -> bool:
        """Try to actively select a network and token in the modal instead of just closing it.

        Returns True if a selection was made and the modal appears to be gone.
        """
        js = """
        (args) => {
            const [preferredNetwork, preferredToken] = args;
            const modalTexts = ['选择网络和代币', '选择网络', '选择币种', 'Select Network', 'Select Token'];
            const all = Array.from(document.querySelectorAll('div, section, aside, [role="dialog"], [class*="modal"], [class*="chakra-modal"]'));
            let modal = null;
            for (const dialog of all) {
                const rect = dialog.getBoundingClientRect();
                if (rect.width === 0 || rect.height === 0 || dialog.style.display === 'none') continue;
                const text = (dialog.innerText || '').trim();
                if (modalTexts.some(mt => text.includes(mt))) {
                    modal = dialog;
                    break;
                }
            }
            if (!modal) return {selected: false, reason: 'no_modal'};

            const modalText = (modal.innerText || '').trim();
            const isDepositModal = /deposit|充值|insufficient|余额不足|not enough/i.test(modalText);
            if (isDepositModal) return {selected: false, reason: 'deposit_modal'};

            // Helper: click an element whose text matches one of the candidates.
            function clickByText(candidates, context) {
                const elements = Array.from(context.querySelectorAll('button, [role="button"], div, li, span'));
                for (const el of elements) {
                    const text = (el.innerText || el.textContent || '').trim();
                    const lower = text.toLowerCase();
                    if (candidates.some(c => lower === c.toLowerCase())) {
                        el.click();
                        return {clicked: true, text: text};
                    }
                }
                // Fallback: substring match.
                for (const el of elements) {
                    const text = (el.innerText || el.textContent || '').trim();
                    const lower = text.toLowerCase();
                    if (candidates.some(c => lower.includes(c.toLowerCase()))) {
                        el.click();
                        return {clicked: true, text: text};
                    }
                }
                return {clicked: false};
            }

            // 1) Select network.
            const networkResult = clickByText([preferredNetwork, 'Polygon', 'Polygon Mainnet', '137'], modal);
            if (!networkResult.clicked) return {selected: false, reason: 'network_not_found'};

            // 2) Select token.
            const tokenResult = clickByText([preferredToken, 'USDC', 'pUSD', 'USDC.e'], modal);
            if (!tokenResult.clicked) return {selected: false, reason: 'token_not_found'};

            // 3) Confirm if a confirm button exists.
            const confirmResult = clickByText(['Confirm', '确认', 'Done', '完成'], modal);

            return {
                selected: true,
                network: networkResult.text,
                token: tokenResult.text,
                confirmed: confirmResult.clicked,
            };
        }
        """
        try:
            result = await self.page.evaluate(js, [preferred_network, preferred_token])
            if result and result.get("selected"):
                metrics.modal_blocks += 1
                metrics.modal_dismissals += 1
                logger.info(
                    f"Selected network/token in modal: {result.get('network')} / {result.get('token')}"
                )
                await asyncio.sleep(0.8)
                if not await self._is_network_modal_open():
                    return True
                logger.warning("Modal still visible after network/token selection")
                return False
            logger.warning(f"Could not select network/token in modal: {result}")
            return False
        except Exception as e:
            logger.warning(f"Failed to select network/token in modal: {e}")
            return False

    async def _get_usdc_balance(self) -> Optional[float]:
        """Try to read the USDC/pUSD balance from the page DOM.

        Returns the balance as a float, or None if it cannot be parsed.
        """
        js = """
        () => {
            const balanceTexts = ['USDC', 'pUSD', 'USD Coin'];
            const all = Array.from(document.querySelectorAll('div, span, p, button, [data-testid]'));
            for (const el of all) {
                if (!el.getClientRects().length) continue;
                const text = (el.innerText || '').trim();
                if (text.length > 160) continue;
                if (!balanceTexts.some(bt => text.includes(bt))) continue;
                const m = text.match(/([0-9][0-9,]*(?:\\.[0-9]+)?)\\s*(USDC|pUSD)/i);
                if (m) {
                    return {text: text, value: parseFloat(m[1].replace(/,/g, ''))};
                }
            }
            // Broader regex for any balance-looking text near the element.
            for (const el of all) {
                if (!el.getClientRects().length) continue;
                const text = (el.innerText || '').trim();
                if (text.length > 160) continue;
                if (!/balance|余额|wallet|钱包/i.test(text) && !balanceTexts.some(bt => text.includes(bt))) continue;
                const m = text.match(/\\$?\\s*([0-9][0-9,]*(?:\\.[0-9]+)?)/);
                if (m) {
                    return {text: text, value: parseFloat(m[1].replace(/,/g, '')), approx: true};
                }
            }
            return null;
        }
        """
        try:
            result = await self.page.evaluate(js)
            if result and result.get("value") is not None:
                balance = float(result["value"])
                if math.isfinite(balance) and balance >= 0:
                    logger.info("Detected balance: %s", balance)
                    return balance
        except Exception as e:
            logger.warning(f"Failed to read balance from page: {e}")
        return None

    async def _get_event_page_position_quantity(
        self,
        outcome: str,
        market_slug: Optional[str] = None,
        market_title: Optional[str] = None,
    ) -> Optional[float]:
        """Try to read the current position quantity for an outcome from the event page.

        Polymtrade sometimes shows 'You own X shares' or '持仓 X 份' near the
        selected outcome row. Returns the quantity as a float, or None.
        """
        outcome_norm = outcome.strip().lower()
        keywords = self._extract_market_keywords(market_slug, market_title)
        keywords = [k.lower() for k in keywords if len(k) <= 25][:5]
        js = """
        (args) => {
            const [outcomeNorm, keywords] = args;
            const bodyText = (document.body?.innerText || '');
            const norm = (s) => (s || '').toLowerCase().replace(/\\s+/g, ' ').trim();
            const parse = (text) => {
                const patterns = [
                    /(?:You own|持仓|持有|Position|pos)\\s*[:：]?\\s*([0-9,]+\\.?[0-9]*)\\s*(?:shares?|份|shares?)/i,
                    /([0-9,]+\\.?[0-9]*)\\s*(?:shares?|份)\\s*(?:owned|held|持仓)/i,
                    /(?:own|hold|持仓)\\s+([0-9,]+\\.?[0-9]*)\\s*(?:shares?|份)/i,
                    /(?:剩余|Remaining|Available)\\s*[:：]?\\s*([0-9,]+\\.?[0-9]*)/i,
                ];
                for (const re of patterns) {
                    const m = text.match(re);
                    if (m) return {text: m[0], value: parseFloat(m[1].replace(/,/g, ''))};
                }
                return null;
            };
            const score = (text) => {
                const lower = norm(text);
                let s = 0;
                for (const kw of keywords) {
                    if (lower.includes(kw)) s += 1;
                }
                return s;
            };

            const hasMarketContext = keywords.length > 0;
            const rows = Array.from(document.querySelectorAll('li, [role="listitem"], section, article, div'))
                .map(row => {
                    const text = (row.innerText || '').trim();
                    const className = norm(row.getAttribute('class') || '');
                    return {row, text, lower: norm(text), className, score: score(text), len: text.length};
                })
                .filter(item => item.text && item.len < (hasMarketContext ? 520 : 1200))
                .sort((a, b) => b.score - a.score || a.len - b.len);

            for (const item of rows) {
                if (keywords.length && item.score <= 0) continue;
                if (outcomeNorm && !item.lower.includes(outcomeNorm)) continue;
                const parsed = parse(item.text);
                if (parsed) return parsed;
            }

            // Patterns ordered from most specific to least specific.
            const patterns = [
                /(?:You own|持仓|持有|Position|pos)\\s*[:：]?\\s*([0-9,]+\\.?[0-9]*)\\s*(?:shares?|份|shares?)/i,
                /([0-9,]+\\.?[0-9]*)\\s*(?:shares?|份)\\s*(?:owned|held|持仓)/i,
                /(?:own|hold|持仓)\\s+([0-9,]+\\.?[0-9]*)\\s*(?:shares?|份)/i,
                /(?:剩余|Remaining|Available)\\s*[:：]?\\s*([0-9,]+\\.?[0-9]*)/i,
            ];
            if (!keywords.length) {
                for (const re of patterns) {
                    const m = bodyText.match(re);
                    if (m) return {text: m[0], value: parseFloat(m[1].replace(/,/g, ''))};
                }
            }
            // Outcome-specific: look near the outcome row for quantity text.
            for (const row of rows) {
                const text = row.text;
                const lower = row.lower;
                if (keywords.length && row.score <= 0) continue;
                if (!lower.includes(outcomeNorm)) continue;
                if (!/(holding|portfolio|position|open-position)/.test(row.className)) continue;
                const m = text.match(/([0-9,]+\\.?[0-9]*)\\s*(?:shares?|份)/i);
                if (m) return {text: m[0], value: parseFloat(m[1].replace(/,/g, ''))};
            }
            return null;
        }
        """
        try:
            result = await self.page.evaluate(js, [outcome_norm, keywords])
            if result and result.get("value") is not None:
                logger.info(f"Detected position quantity: {result.get('value')} from '{result.get('text')}'")
                return float(result.get("value"))
        except Exception as e:
            logger.warning(f"Failed to read position quantity from page: {e}")
        return None

    async def _capture_buy_baseline(
        self,
        outcome: str,
        market_slug: Optional[str] = None,
        market_title: Optional[str] = None,
    ) -> dict:
        """Capture pre-trade state for later verification.

        Returns a dict with balance and position quantity (both may be None).
        """
        balance = await self._get_usdc_balance()
        quantity = await self._get_event_page_position_quantity(
            outcome, market_slug=market_slug, market_title=market_title
        )
        baseline = {
            "balance": balance,
            "position_quantity": quantity,
            "captured_at": int(time.time() * 1000),
        }
        logger.info(f"Captured BUY baseline: balance={balance}, qty={quantity}")
        return baseline

    async def _capture_sell_baseline(
        self,
        outcome: str,
        market_slug: Optional[str] = None,
        market_title: Optional[str] = None,
    ) -> dict:
        """Capture pre-SELL state for later verification.

        Returns a dict with balance and position quantity (both may be None).
        """
        balance = await self._get_usdc_balance()
        quantity = await self._get_event_page_position_quantity(
            outcome, market_slug=market_slug, market_title=market_title
        )
        baseline = {
            "balance": balance,
            "position_quantity": quantity,
            "captured_at": int(time.time() * 1000),
        }
        logger.info(f"Captured SELL baseline: balance={balance}, qty={quantity}")
        return baseline

    async def _dismiss_modal_dialogs(self) -> bool:
        """Dismiss the network/token selection modal that blocks the buy dialog.

        First tries to actively select Polygon/USDC in the modal. If that fails,
        falls back to closing the modal. We only act if the modal title text is
        present, to avoid closing the actual trade dialog.
        """
        if await self._select_network_and_token_in_modal():
            return True

        js = """
        () => {
            const modalTexts = ['选择网络和代币', '选择网络', '选择币种', 'Select Network', 'Select Token'];
            // Broad search: any element whose text contains the modal title
            const all = Array.from(document.querySelectorAll('div, section, aside, [role="dialog"], [class*="modal"], [class*="chakra-modal"]'));
            for (const dialog of all) {
                const rect = dialog.getBoundingClientRect();
                if (rect.width === 0 || rect.height === 0 || dialog.style.display === 'none') continue;
                const text = (dialog.innerText || '').trim();
                if (modalTexts.some(mt => text.includes(mt))) {
                    // Try to find the close button inside this modal (must be a clickable element, not an svg)
                    let closeBtn = dialog.querySelector('button[aria-label="Close"], button[class*="close"], [class*="close-btn"]');
                    if (!closeBtn) {
                        // Look for a button whose text is exactly a close label
                        const closeLabels = ['Close', '关闭', '×', 'X'];
                        const btns = Array.from(dialog.querySelectorAll('button'));
                        closeBtn = btns.find(b => {
                            const t = b.textContent.trim();
                            return closeLabels.includes(t) || closeLabels.some(l => b.getAttribute('aria-label') === l);
                        });
                    }
                    if (!closeBtn) {
                        // Some modals put the svg directly inside a button; look for a button containing an svg
                        const btns = Array.from(dialog.querySelectorAll('button'));
                        closeBtn = btns.find(b => b.querySelector('svg') && b.getAttribute('aria-label') === 'Close');
                    }
                    if (!closeBtn) {
                        // Last resort: any button in the top-right area of the modal
                        const rect = dialog.getBoundingClientRect();
                        const btns = Array.from(dialog.querySelectorAll('button'));
                        closeBtn = btns.find(b => {
                            const br = b.getBoundingClientRect();
                            return br.top < rect.top + 60 && br.right > rect.right - 60;
                        });
                    }
                    if (closeBtn) {
                        closeBtn.click();
                        return {dismissed: true, text: text.slice(0, 50)};
                    }
                    // Fallback: hide the modal so we can interact with the page
                    dialog.style.display = 'none';
                    return {dismissed: true, text: text.slice(0, 50), method: 'hidden'};
                }
            }
            return {dismissed: false};
        }
        """
        try:
            result = await self.page.evaluate(js)
            if result and result.get("dismissed"):
                metrics.modal_blocks += 1
                metrics.modal_dismissals += 1
                logger.info(f"Dismissed network selection modal: {result.get('text')}")
                await asyncio.sleep(0.5)
                # Verify the modal is really gone; if not, force-hide it.
                still_visible = await self.page.evaluate(
                    """() => {
                        const modalTexts = ['选择网络和代币', '选择网络', '选择币种', 'Select Network', 'Select Token'];
                        const all = Array.from(document.querySelectorAll('*[role="dialog"], div, section'));
                        return all.some(d => {
                            if (!modalTexts.some(mt => (d.innerText || '').includes(mt))) return false;
                            const rect = d.getBoundingClientRect();
                            return rect.width > 0 && rect.height > 0 && d.style.display !== 'none';
                        });
                    }"""
                )
                if still_visible:
                    logger.warning("Modal still visible after close attempt, forcing hide")
                    await self.page.evaluate(
                        """() => {
                            const modalTexts = ['选择网络和代币', '选择网络', '选择币种', 'Select Network', 'Select Token'];
                            const all = Array.from(document.querySelectorAll('*[role="dialog"], div, section'));
                            for (const d of all) {
                                if (!modalTexts.some(mt => (d.innerText || '').includes(mt))) continue;
                                const rect = d.getBoundingClientRect();
                                if (rect.width === 0 || rect.height === 0 || d.style.display === 'none') continue;
                                d.style.display = 'none';
                                    const overlay = d.parentElement;
                                    if (overlay && overlay.getAttribute('data-state') === 'open') overlay.style.display = 'none';
                                }
                            }
                        }"""
                    )
                    await asyncio.sleep(0.3)
                return True
        except Exception as e:
            logger.warning(f"Failed to evaluate modal dismiss script: {e}")

        # Fallback: press Escape to close any open modal (safe before outcome is clicked)
        try:
            await self.page.keyboard.press('Escape')
            logger.info("Pressed Escape to dismiss modal dialog")
            await asyncio.sleep(0.5)
            return True
        except Exception:
            return False

    async def _fill_input_safely(self, input_el, value: str):
        """Focus, clear and fill a Playwright input element robustly."""
        tag_name = ""
        is_custom_editable = False
        try:
            fast_result = await input_el.evaluate(
                """(el, value) => {
                    const tag = el.tagName;
                    if (tag !== 'INPUT' && tag !== 'TEXTAREA') {
                        return {filled: false, reason: 'unsupported_tag', tag};
                    }
                    if (el.disabled || el.readOnly) {
                        return {filled: false, reason: 'disabled_or_readonly', tag};
                    }
                    const proto = tag === 'TEXTAREA'
                        ? window.HTMLTextAreaElement.prototype
                        : window.HTMLInputElement.prototype;
                    const descriptor = Object.getOwnPropertyDescriptor(proto, 'value');
                    if (!descriptor || !descriptor.set) {
                        return {filled: false, reason: 'missing_value_setter', tag};
                    }
                    el.focus();
                    descriptor.set.call(el, '');
                    el.dispatchEvent(new InputEvent('input', {bubbles: true, inputType: 'deleteContent'}));
                    descriptor.set.call(el, value);
                    el.dispatchEvent(new InputEvent('input', {bubbles: true, data: value, inputType: 'insertText'}));
                    el.dispatchEvent(new Event('change', {bubbles: true}));
                    return {filled: String(el.value || '') === String(value), value: el.value, tag};
                }""",
                value,
            )
            if fast_result and fast_result.get("filled"):
                return True
        except Exception as e:
            logger.debug(f"fast input fill failed: {e}")
        try:
            await input_el.scroll_into_view_if_needed()
            await input_el.click(timeout=3000)
            tag_name = await input_el.evaluate("el => el.tagName")
            is_text_editable = await input_el.evaluate(
                "el => el.isContentEditable || el.getAttribute('role') === 'textbox'"
            )
            is_custom_editable = await input_el.evaluate(
                "el => el.isContentEditable || ['textbox', 'spinbutton'].includes(el.getAttribute('role'))"
            )
            if tag_name not in ("INPUT", "TEXTAREA") and is_text_editable:
                await input_el.evaluate(
                    """el => {
                        if (el.isContentEditable) {
                            el.textContent = '';
                            el.dispatchEvent(new InputEvent('input', {bubbles: true, inputType: 'deleteContent'}));
                        }
                    }"""
                )
                await input_el.press("Control+a")
                await input_el.press("Backspace")
                await input_el.type(value, timeout=3000)
                return True
        except Exception as e:
            logger.debug(f"editable type failed: {e}")
        try:
            tag_name = await input_el.evaluate("el => el.tagName")
            if tag_name not in ("INPUT", "TEXTAREA") and is_custom_editable:
                await input_el.scroll_into_view_if_needed()
                await input_el.click(timeout=3000)
                await input_el.press("Control+a")
                await input_el.press("Backspace")
                await input_el.type(value, timeout=3000)
                typed_value = await input_el.evaluate(
                    "el => (el.value || el.textContent || el.getAttribute('aria-valuenow') || '').trim()"
                )
                if value in typed_value:
                    return True
                await input_el.evaluate(
                    """(el, value) => {
                        el.textContent = value;
                        el.setAttribute('aria-valuenow', value);
                        el.setAttribute('data-bridge-filled-value', value);
                        el.dispatchEvent(new InputEvent('input', {bubbles: true, data: value, inputType: 'insertText'}));
                        el.dispatchEvent(new Event('change', {bubbles: true}));
                    }""",
                    value,
                )
                return True
        except Exception as e:
            logger.debug(f"custom editable fill failed: {e}")
        try:
            await input_el.scroll_into_view_if_needed()
            await input_el.click(timeout=3000)
            await input_el.fill(value, timeout=3000)
            return True
        except Exception as e:
            logger.debug(f"fill failed: {e}")
        try:
            await input_el.click(timeout=3000)
            await input_el.press("Control+a")
            await input_el.press("Backspace")
            await input_el.type(value, timeout=3000)
            return True
        except Exception as e:
            logger.debug(f"type fallback failed: {e}")
        return False

    async def _enter_amount(self, amount_usdc: float):
        """Enter the trade amount in the buy dialog with retries and fallbacks."""
        selectors = [
            "input[name='buyAmount']",
            "input[name*='amount' i]",
            "input[id*='amount' i]",
            "input[data-test*='amount' i]",
            "input[data-testid*='amount' i]",
            "input[inputmode='decimal']",
            "input[type='number']",
            "input[type='text']",
            "input[role='spinbutton']",
            "[role='spinbutton']",
            "input[placeholder*='Amount' i]",
            "input[placeholder*='amount' i]",
            "input[placeholder*='USDC' i]",
            "input[placeholder*='0.0' i]",
            "input[placeholder*='0' i]",
            "input[placeholder*='数量' i]",
            "input[placeholder*='金额' i]",
            "input[class*='amount' i]",
            "input[class*='trade-input' i]",
            "input[aria-label*='amount' i]",
            "input[aria-label*='USDC' i]",
            "input[aria-label*='数量' i]",
            "input[aria-label*='金额' i]",
            "[data-test='trade-amount-input']",
            "textarea[placeholder*='Amount' i]",
            "textarea[placeholder*='amount' i]",
            "textarea[placeholder*='金额' i]",
            "[role='textbox'][aria-label*='amount' i]",
            "[role='textbox'][aria-label*='USDC' i]",
            "[role='textbox'][aria-label*='金额' i]",
            "[contenteditable='true'][aria-label*='amount' i]",
            "[contenteditable='true'][aria-label*='USDC' i]",
            "[contenteditable='true'][aria-label*='金额' i]",
            "[contenteditable='plaintext-only'][aria-label*='amount' i]",
            "[contenteditable='plaintext-only'][aria-label*='USDC' i]",
            "[contenteditable='plaintext-only'][aria-label*='金额' i]",
        ]
        deadline = time.time() + 18.0
        last_error = None
        while time.time() < deadline:
            try:
                input_el = await self._find_trade_input(prefer_sell=False)
                if input_el and await self._fill_input_safely(input_el, str(amount_usdc)):
                    logger.info(f"Entered amount via trade-input scan: {amount_usdc}")
                    return
            except Exception as e:
                last_error = e

            # Prefer a visible input that is inside a dialog or trade area.
            for selector in selectors:
                try:
                    input_el = await self.page.wait_for_selector(selector, timeout=1500)
                    if input_el and await input_el.is_visible() and await input_el.is_enabled():
                        # Restrict to elements inside a dialog/trade panel to avoid
                        # filling unrelated search inputs on the page.
                        in_dialog = await input_el.evaluate(
                            "el => !!el.closest('[role=\"dialog\"], .trade-dialog, [class*=\"trade\"], [class*=\"modal\"]')"
                        )
                        if not in_dialog:
                            continue
                        if await self._fill_input_safely(input_el, str(amount_usdc)):
                            logger.info(f"Entered amount: {amount_usdc}")
                            return
                except Exception as e:
                    last_error = e
                    continue

            # Fallback: try any visible decimal/number input inside a dialog.
            try:
                input_el = await self.page.wait_for_selector(
                    "[role='dialog'] input[inputmode='decimal'], "
                    "[role='dialog'] input[type='number'], "
                    "[role='dialog'] input[type='text'], "
                    "[role='dialog'] input[role='spinbutton'], "
                    "[role='dialog'] [role='spinbutton'], "
                    ".trade-dialog input, "
                    "[class*='trade'] input[type='text'], "
                    "[class*='trade'] [role='spinbutton'], "
                    "[class*='dialog'] input[inputmode='decimal']",
                    timeout=1500
                )
                if input_el and await input_el.is_visible() and await input_el.is_enabled():
                    if await self._fill_input_safely(input_el, str(amount_usdc)):
                        logger.info(f"Entered amount via fallback: {amount_usdc}")
                        return
            except Exception as e:
                last_error = e
                pass

            await asyncio.sleep(0.5)

        # Screenshot and DOM candidate snapshot help diagnose why the input
        # could not be found on the next loop iteration.
        try:
            screenshot_path = "/tmp/trade_amount_input_error.png"
            await self.page.screenshot(path=screenshot_path)
            logger.warning(f"Amount input error screenshot saved: {screenshot_path}")
        except Exception:
            pass
        await self._capture_trade_input_diagnostics(
            "/tmp/trade_amount_input_candidates.json",
            prefer_sell=False,
        )
        raise RuntimeError(f"Could not enter trade amount: {last_error}")

    async def _capture_trade_input_diagnostics(self, path: str, prefer_sell: bool = False) -> None:
        """Write a compact DOM snapshot of possible trade inputs for debugging."""
        try:
            payload = await self.page.evaluate(
                """
                (preferSell) => {
                    const textOf = (el) => (el ? (el.innerText || el.textContent || '').trim() : '');
                    const isVisible = (el) => {
                        const rect = el.getBoundingClientRect();
                        const style = window.getComputedStyle(el);
                        return rect.width > 0 && rect.height > 0 && style.visibility !== 'hidden' && style.display !== 'none';
                    };
                    const selector = [
                        "input",
                        "textarea",
                        "[role='textbox']",
                        "[role='spinbutton']",
                        "[contenteditable='true']",
                        "[contenteditable='plaintext-only']",
                        "[contenteditable]:not([contenteditable='false'])"
                    ].join(',');
                    return Array.from(document.querySelectorAll(selector)).slice(0, 80).map((el) => {
                        const rect = el.getBoundingClientRect();
                        let ancestor = el;
                        const ancestors = [];
                        for (let i = 0; i < 5 && ancestor; i++, ancestor = ancestor.parentElement) {
                            ancestors.push({
                                tag: ancestor.tagName,
                                role: ancestor.getAttribute('role'),
                                className: ancestor.getAttribute('class'),
                                text: textOf(ancestor).slice(0, 160),
                            });
                        }
                        return {
                            tag: el.tagName,
                            type: el.getAttribute('type'),
                            role: el.getAttribute('role'),
                            name: el.getAttribute('name'),
                            id: el.getAttribute('id'),
                            className: el.getAttribute('class'),
                            placeholder: el.getAttribute('placeholder'),
                            ariaLabel: el.getAttribute('aria-label'),
                            dataTest: el.getAttribute('data-test') || el.getAttribute('data-testid'),
                            value: el.value || el.getAttribute('aria-valuenow') || textOf(el).slice(0, 120),
                            visible: isVisible(el),
                            disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true',
                            rect: {x: rect.x, y: rect.y, width: rect.width, height: rect.height},
                            ancestors,
                        };
                    });
                }
                """,
                prefer_sell,
            )
            with open(path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            logger.warning(f"Trade input diagnostics saved: {path}")
        except Exception as e:
            logger.debug(f"Failed to capture trade input diagnostics: {e}")

    async def _find_trade_input(self, prefer_sell: bool = False):
        """Find the most likely active trade amount/shares input."""
        js = """
        (preferSell) => {
            const textOf = (el) => (el ? (el.innerText || el.textContent || '').trim() : '');
            const isVisible = (el) => {
                const rect = el.getBoundingClientRect();
                const style = window.getComputedStyle(el);
                return rect.width > 0 && rect.height > 0 && style.visibility !== 'hidden' && style.display !== 'none';
            };
            const isNoise = (el) => {
                let cur = el;
                for (let i = 0; i < 8 && cur; i++, cur = cur.parentElement) {
                    const tag = cur.tagName;
                    const cls = (cur.getAttribute('class') || '').toLowerCase();
                    const role = cur.getAttribute('role');
                    if (tag === 'ASIDE' || tag === 'NAV' || tag === 'HEADER' || tag === 'FOOTER') return true;
                    if (role === 'search') return true;
                    if (/(sidebar|navigation|header|footer|search)/.test(cls)) return true;
                }
                return false;
            };
            const inputs = Array.from(document.querySelectorAll(
                "input[name='buyAmount'], input[name='soldAmount'], input[name*='amount' i], input[name*='quantity' i], input[name*='shares' i], input[id*='amount' i], input[id*='quantity' i], input[id*='shares' i], input[data-test*='amount' i], input[data-testid*='amount' i], input[data-test*='usdc' i], input[data-testid*='usdc' i], input[inputmode='decimal'], input[inputmode='numeric'], input[type='number'], input[type='text'], input[role='spinbutton'], input[placeholder*='Amount' i], input[placeholder*='amount' i], input[placeholder*='USDC' i], input[placeholder*='Shares' i], input[placeholder*='数量' i], input[placeholder*='金额' i], input[aria-label*='Amount' i], input[aria-label*='amount' i], input[aria-label*='USDC' i], input[aria-label*='Shares' i], input[aria-label*='数量' i], input[aria-label*='金额' i], textarea[placeholder*='Amount' i], textarea[placeholder*='amount' i], textarea[placeholder*='金额' i], textarea[aria-label*='金额' i], [role='textbox'], [role='spinbutton'], [contenteditable='true'], [contenteditable='plaintext-only'], [contenteditable]:not([contenteditable='false'])"
            ));
            const scored = [];
            for (const input of inputs) {
                if (!isVisible(input) || input.disabled || input.readOnly || isNoise(input)) continue;
                if (input.hasAttribute('contenteditable') && input.getAttribute('contenteditable') === 'false') continue;
                const attrs = [
                    input.name || '',
                    input.id || '',
                    input.placeholder || '',
                    input.getAttribute('aria-label') || '',
                    input.getAttribute('data-test') || '',
                    input.getAttribute('data-testid') || '',
                    input.getAttribute('class') || '',
                    input.getAttribute('role') || '',
                ].join(' ').toLowerCase();
                if (/search|filter|邮箱|email|address|wallet/.test(attrs)) continue;
                let score = 0;
                let cur = input;
                for (let depth = 0; depth < 8 && cur; depth++, cur = cur.parentElement) {
                    const text = textOf(cur).toLowerCase();
                    const cls = (cur.getAttribute('class') || '').toLowerCase();
                    const role = cur.getAttribute('role') || '';
                    if (role === 'dialog' || cls.includes('dialog') || cls.includes('modal')) score += 10;
                    if (cls.includes('trade') || cls.includes('order') || cls.includes('amount')) score += 4;
                    if (/买入|buy|卖出|sell|amount|shares|份|数量|金额|usdc|pusd/.test(text)) score += 3;
                    if (preferSell && /卖出|sell|shares|份|sold/.test(text + ' ' + attrs)) score += 5;
                    if (!preferSell && /买入|buy|amount|usdc|pusd|金额|数量/.test(text + ' ' + attrs)) score += 5;
                    if (/搜索市场|search market|你的推荐链接|solana钱包地址/.test(text)) score -= 10;
                }
                scored.push({input, score});
            }
            scored.sort((a, b) => b.score - a.score);
            if (!scored.length || scored[0].score < 3) return null;
            return scored[0].input;
        }
        """
        handle = await self._evaluate_handle_with_navigation_retry(
            js,
            prefer_sell,
            label="find_trade_input.evaluate_handle",
        )
        if not handle:
            return None
        return handle.as_element()

    async def _enter_sell_shares(self, size_shares: float) -> bool:
        """Enter the sell shares amount in the sell dialog."""
        selectors = [
            "input[name='soldAmount']",
            "input[inputmode='decimal']",
            "input[type='number']",
            "input[placeholder*='Shares' i]",
            "input[placeholder*='shares' i]",
            "input[placeholder*='Amount' i]",
            "input[placeholder*='amount' i]",
            "input[class*='amount' i]",
            "[role='dialog'] input",
            ".trade-dialog input",
        ]
        deadline = time.time() + 10.0
        while time.time() < deadline:
            try:
                input_el = await self._find_trade_input(prefer_sell=True)
                if input_el and await self._fill_input_safely(input_el, str(size_shares)):
                    logger.info(f"Entered sell shares via trade-input scan: {size_shares}")
                    return True
            except Exception:
                pass
            for selector in selectors:
                try:
                    input_el = await self.page.wait_for_selector(selector, timeout=2000)
                    if input_el and await input_el.is_visible() and await input_el.is_enabled():
                        if await self._fill_input_safely(input_el, str(size_shares)):
                            logger.info(f"Entered sell shares: {size_shares}")
                            return True
                except Exception:
                    continue
            await asyncio.sleep(0.5)
        return False

    async def _click_buy_button(self, timeout: float = 10.0):
        """Click the buy button in the trade dialog."""
        selectors = [
            "button[data-test='trade-buy-button']",
            "button#buybtn",
            "[role='dialog'] button:has-text('确认买入')",
            "button:has-text('买入')",
            "[role='dialog'] button:has-text('买入')",
            "[role='dialog'] button:has-text('确认')",
            "[role='dialog'] button:has-text('下单')",
            "[role='dialog'] button:has-text('Review')",
            "[role='dialog'] button:has-text('Place')",
        ]
        deadline = time.time() + max(0.0, timeout)
        while time.time() < deadline:
            for selector in selectors:
                remaining_ms = max(0, int((deadline - time.time()) * 1000))
                if remaining_ms <= 0:
                    break
                try:
                    await self.page.click(selector, timeout=min(750, remaining_ms))
                    logger.info("Clicked buy button")
                    return
                except Exception:
                    continue
            if time.time() >= deadline:
                break
            if await self._click_trade_submit_button("BUY"):
                return
            remaining = deadline - time.time()
            if remaining <= 0:
                break
            await asyncio.sleep(min(0.35, remaining))
        try:
            screenshot_path = "/tmp/trade_buy_submit_button_error.png"
            await self.page.screenshot(path=screenshot_path)
            logger.warning(f"Buy submit button error screenshot saved: {screenshot_path}")
        except Exception:
            pass
        await self._capture_trade_submit_diagnostics(
            "/tmp/trade_buy_submit_button_candidates.json",
            "BUY",
        )
        raise RuntimeError("Could not click buy button")

    async def _open_sell_dialog(
        self,
        outcome: str,
        market_slug: Optional[str] = None,
        market_title: Optional[str] = None,
    ):
        """Click the sell button for the position matching the outcome.

        On the event page the position card has a sell button. When there are
        multiple positions we use market_slug/market_title keywords to find the
        right card, then click its sell button.
        """
        outcome_norm = outcome.strip().lower()
        side_labels = []
        if outcome_norm in ("yes", "是", "true"):
            side_labels = ["Yes", "是"]
        elif outcome_norm in ("no", "否", "false"):
            side_labels = ["No", "否"]
        else:
            side_labels = [outcome]

        keywords = self._extract_market_keywords(market_slug, market_title)

        js = """
        (args) => {
            const [outcome, sideLabels, keywords] = args;
            const textOf = (el) => (el.innerText || el.textContent || "").trim();
            const isVisible = (el) => !!(el.offsetParent || el.getClientRects().length);

            function isSellButton(b) {
                const t = textOf(b).toLowerCase();
                return t === '卖出' || t.includes('卖出') || t === 'sell' || t.includes('sell');
            }

            function isWalletPmSellButton(b) {
                const ownText = textOf(b).toLowerCase();
                if (ownText.includes('$pm') || ownText.match(/\\bpm\\b/)) return true;
                let el = b;
                for (let i = 0; i < 5 && el; i++, el = el.parentElement) {
                    const text = textOf(el).toLowerCase();
                    if (
                        text.includes('持仓') ||
                        text.includes('剩余') ||
                        text.includes('position') ||
                        text.includes('remaining')
                    ) {
                        return false;
                    }
                    if (text.length > 350) {
                        el = el.parentElement;
                        continue;
                    }
                    if (
                        text.includes('solana钱包地址') ||
                        text.includes('solana wallet') ||
                        text.includes('买入 $pm') ||
                        text.includes('sell $pm') ||
                        text.includes('0 pm')
                    ) {
                        return true;
                    }
                }
                return false;
            }

            function hasPositionContext(card) {
                const text = textOf(card).toLowerCase();
                return text.includes('持仓') ||
                    text.includes('剩余') ||
                    text.includes('remaining') ||
                    text.includes('position') ||
                    text.includes('pnl') ||
                    text.includes('market') ||
                    text.includes('市场');
            }

            function clickableAncestor(el) {
                let cur = el;
                for (let depth = 0; depth < 5 && cur; depth++, cur = cur.parentElement) {
                    const tag = cur.tagName;
                    const role = cur.getAttribute('role');
                    const cls = (cur.getAttribute('class') || '').toLowerCase();
                    if (tag === 'BUTTON' || role === 'button' || cls.includes('button') || cur.onclick || cur.getAttribute('tabindex') === '0') {
                        return cur;
                    }
                }
                return el;
            }

            function clickTarget(el) {
                const target = clickableAncestor(el);
                target.scrollIntoView({block: 'center', inline: 'center'});
                target.click();
                return target;
            }

            function scoreCard(card) {
                const text = textOf(card).toLowerCase();
                let s = 0;
                for (const kw of keywords) {
                    if (text.includes(kw)) s += 1;
                }
                return s;
            }

            function bestAncestorFor(btn) {
                let best = btn;
                let bestScore = -1;
                let bestTextLen = 0;
                let el = btn;
                for (let i = 0; i < 14 && el; i++, el = el.parentElement) {
                    const text = textOf(el);
                    if (!text) continue;
                    if (text.length > 1200) continue;
                    if (isWalletPmSellButton(btn) || text.includes('买入 $pm') || text.includes('sell $pm')) continue;
                    const score = scoreCard(el);
                    if (keywords.length && score <= 0) continue;
                    if (!hasPositionContext(el)) continue;
                    const textLen = text.length;
                    if (score > bestScore || (score === bestScore && (bestTextLen === 0 || textLen < bestTextLen))) {
                        best = el;
                        bestScore = score;
                        bestTextLen = textLen;
                    }
                }
                return {card: best, keywordScore: Math.max(bestScore, 0)};
            }

            // Strategy 1: find all sell buttons and score their ancestor cards.
            // The old nearest-div grouping could score only a tiny wrapper whose
            // text was just "卖出", causing multi-market event pages to click the
            // current unrelated position. Require a keyword hit when keywords are
            // available.
            const allSellBtns = Array.from(document.querySelectorAll('button, [role="button"], .cursor-pointer, [class*="button"]'))
                .filter(b => isVisible(b) && isSellButton(b) && !isWalletPmSellButton(b));

            let bestBtn = null;
            let bestScore = -1;
            let bestKeywordScore = 0;
            for (const btn of allSellBtns) {
                const candidate = bestAncestorFor(btn);
                const card = candidate.card;
                const s = candidate.keywordScore;
                if (keywords.length && s <= 0) continue;
                // Tie-break: prefer a card whose text also contains the side label/outcome
                const cardText = textOf(card).toLowerCase();
                const sideMatch = sideLabels.some(l => cardText.includes(l.toLowerCase()));
                const outcomeMatch = cardText.includes(outcome.toLowerCase());
                const positionMatch = hasPositionContext(card);
                if (!positionMatch) continue;
                const finalScore = s * 10 + (sideMatch ? 5 : 0) + (outcomeMatch ? 5 : 0);
                if (finalScore > bestScore) {
                    bestScore = finalScore;
                    bestKeywordScore = s;
                    bestBtn = btn;
                }
            }

            if (bestBtn && (!keywords.length || bestKeywordScore > 0)) {
                const clicked = clickTarget(bestBtn);
                return {clicked: true, label: textOf(clicked), score: bestScore, keywordScore: bestKeywordScore};
            }

            // Strategy 2: walk up from any element containing the outcome/side label
            // and look for a sell button.
            const searchTerms = [...sideLabels, outcome];
            for (const term of searchTerms) {
                if (!term) continue;
                const iter = document.evaluate(
                    "//*[contains(text(), '" + term + "')]",
                    document, null, XPathResult.ORDERED_NODE_ITERATOR_TYPE, null
                );
                let node;
                while ((node = iter.iterateNext())) {
                    let el = node;
                    for (let i = 0; i < 10 && el; i++) {
                        const text = textOf(el).toLowerCase();
                        if (keywords.length && !keywords.some(kw => text.includes(kw))) {
                            el = el.parentElement;
                            continue;
                        }
                        if (!hasPositionContext(el)) {
                            el = el.parentElement;
                            continue;
                        }
                        const sell = el.querySelector
                            ? Array.from(el.querySelectorAll('button, [role="button"], .cursor-pointer'))
                                .find(b => isSellButton(b) && !isWalletPmSellButton(b))
                            : null;
                        if (sell) {
                            const clicked = clickTarget(sell);
                            return {clicked: true, label: textOf(clicked), fallback: true};
                        }
                        el = el.parentElement;
                    }
                }
            }

            // Strategy 3: global #sell button
            const sell = keywords.length ? null : document.querySelector('#sell');
            if (sell && isVisible(sell) && !isWalletPmSellButton(sell)) {
                const clicked = clickTarget(sell);
                return {clicked: true, label: textOf(sell), fallback: true};
            }
            return {clicked: false, keywords, sellButtons: allSellBtns.length};
        }
        """
        result = await self._evaluate_with_navigation_retry(
            js,
            [outcome, side_labels, keywords],
            label="open_sell_dialog.evaluate",
        )
        if not result or not result.get("clicked"):
            raise RuntimeError(f"Could not open sell dialog for outcome: {outcome} (keywords={keywords}, sellButtons={result.get('sellButtons') if result else None})")
        logger.info(f"Opened sell dialog for outcome: {outcome} -> {result.get('label')} (score={result.get('score')})")

    async def _click_sell_button(self, timeout: float = 10.0):
        """Click the sell button in the sell dialog."""
        if not await self._is_sell_dialog_open(timeout=0.75):
            try:
                screenshot_path = "/tmp/trade_sell_submit_context_missing.png"
                await self.page.screenshot(path=screenshot_path)
                logger.warning(f"Sell submit context missing screenshot saved: {screenshot_path}")
            except Exception:
                pass
            await self._capture_trade_submit_diagnostics(
                "/tmp/trade_sell_submit_button_candidates.json",
                "SELL",
            )
            raise RuntimeError("Sell dialog disappeared before submit")
        selectors = [
            "[role='dialog'] button[data-test='trade-sell-button']",
            "[role='dialog'] [data-test='trade-sell-button']",
            "button[data-test='trade-sell-button']",
            "button#sellbtn",
            "[role='dialog'] button:has-text('确认卖出')",
            "[role='dialog'] button:has-text('卖出')",
            "[role='dialog'] button:has-text('确认')",
            "[role='dialog'] button:has-text('下单')",
            "[role='dialog'] button:has-text('Review')",
            "[role='dialog'] button:has-text('Place')",
        ]
        deadline = time.time() + max(0.0, timeout)
        while time.time() < deadline:
            for selector in selectors:
                remaining_ms = max(0, int((deadline - time.time()) * 1000))
                if remaining_ms <= 0:
                    break
                try:
                    await self.page.click(selector, timeout=min(750, remaining_ms))
                    logger.info("Clicked sell button")
                    return
                except Exception:
                    continue
            if time.time() >= deadline:
                break
            if await self._click_trade_submit_button("SELL"):
                return
            remaining = deadline - time.time()
            if remaining <= 0:
                break
            await asyncio.sleep(min(0.35, remaining))
        try:
            screenshot_path = "/tmp/trade_sell_submit_button_error.png"
            await self.page.screenshot(path=screenshot_path)
            logger.warning(f"Sell submit button error screenshot saved: {screenshot_path}")
        except Exception:
            pass
        await self._capture_trade_submit_diagnostics(
            "/tmp/trade_sell_submit_button_candidates.json",
            "SELL",
        )
        raise RuntimeError("Could not click sell button")

    async def _click_trade_submit_button(self, side: str) -> bool:
        """Click the active submit button inside the current trade dialog/form."""
        js = """
        (side) => {
            const sideLower = side.toLowerCase();
            const textOf = (el) => {
                if (!el) return '';
                const visibleText = (el.innerText || el.textContent || '').trim();
                const attrs = [
                    el.getAttribute('aria-label') || '',
                    el.getAttribute('title') || '',
                    el.getAttribute('value') || '',
                    el.getAttribute('data-testid') || '',
                    el.getAttribute('data-test') || '',
                    el.getAttribute('id') || '',
                    el.getAttribute('name') || '',
                    el.getAttribute('type') || '',
                ].filter(Boolean).join(' ');
                return (visibleText + ' ' + attrs).trim();
            };
            const isVisible = (el) => {
                const rect = el.getBoundingClientRect();
                const style = window.getComputedStyle(el);
                return rect.width > 0 && rect.height > 0 && style.visibility !== 'hidden' && style.display !== 'none';
            };
            const containers = Array.from(document.querySelectorAll('[role="dialog"], form, [class*="dialog"], [class*="modal"], [class*="trade"], [class*="order"]'))
                .filter(isVisible);
            if (!containers.length) return {clicked: false, bestScore: -1, reason: 'no_trade_container'};
            const positive = sideLower === 'sell'
                ? ['确认卖出', '卖出', 'sell', 'place sell', 'submit sell', 'submit', 'confirm sell', 'confirm', '确认', '确认订单', '提交订单', '提交', '下单', 'review', 'review order', 'place order']
                : ['确认买入', '买入', 'buy', 'place buy', 'submit buy', 'submit', 'confirm buy', 'confirm', '确认', '确认订单', '提交订单', '提交', '下单', 'review', 'review order', 'place order'];
            const negative = ['取消', 'cancel', '关闭', 'close', 'max', '最大', 'full', '100%', '充值', '提现', 'deposit', 'withdraw', 'wallet', '钱包'];
            let best = null;
            let bestScore = -1;
            let bestText = '';
            for (const container of containers) {
                const buttons = Array.from(container.querySelectorAll(
                    'button, [role="button"], input[type="submit"], input[type="button"], div[class*="button"], [tabindex="0"], .cursor-pointer, [data-testid*="submit" i], [data-test*="submit" i], [data-testid*="sell" i], [data-test*="sell" i], [data-testid*="buy" i], [data-test*="buy" i], [id*="submit" i], [id*="sell" i], [id*="buy" i]'
                ));
                for (const btn of buttons) {
                    const cls = (btn.getAttribute('class') || '').toLowerCase();
                    if (
                        !isVisible(btn) ||
                        btn.disabled ||
                        btn.getAttribute('aria-disabled') === 'true' ||
                        btn.getAttribute('data-disabled') === 'true' ||
                        cls.includes('disabled') ||
                        window.getComputedStyle(btn).pointerEvents === 'none'
                    ) continue;
                    // Side/outcome pickers inside the trade dialog (Buy/Sell/Yes/No
                    // toggles) are never the submit button, even when their
                    // data-test contains the side word (e.g. "trade-side-sell").
                    const dataTestAttr = (btn.getAttribute('data-test') || btn.getAttribute('data-testid') || '').toLowerCase();
                    if (dataTestAttr.includes('side') || dataTestAttr.includes('outcome')) continue;
                    const bareLabel = (btn.innerText || btn.textContent || '').trim().toLowerCase();
                    if (['yes', 'no', 'up', 'down', '是', '否'].includes(bareLabel)) continue;
                    const text = textOf(btn).toLowerCase();
                    if (negative.some(word => text.includes(word))) continue;
                    let score = 0;
                    for (const word of positive) {
                        if (text === word.toLowerCase()) score += 10;
                        else if (text.includes(word.toLowerCase())) score += 5;
                    }
                    const tag = btn.tagName;
                    const type = (btn.getAttribute('type') || '').toLowerCase();
                    const idAttrs = [
                        btn.getAttribute('id') || '',
                        btn.getAttribute('name') || '',
                        btn.getAttribute('data-testid') || '',
                        btn.getAttribute('data-test') || '',
                    ].join(' ').toLowerCase();
                    if (tag === 'INPUT' && type === 'submit') score += 5;
                    if (tag === 'BUTTON' && type === 'submit') score += 5;
                    if (idAttrs.includes('submit')) score += 4;
                    if (sideLower === 'sell' && idAttrs.includes('sell')) score += 5;
                    if (sideLower === 'buy' && idAttrs.includes('buy')) score += 5;
                    if (container.getAttribute('role') === 'dialog') score += 4;
                    if (/(order|trade|dialog|modal)/i.test(container.getAttribute('class') || '')) score += 2;
                    if (score > bestScore) {
                        best = btn;
                        bestScore = score;
                        bestText = text;
                    }
                }
            }
            if (!best || bestScore < 4) return {clicked: false, bestScore};
            best.scrollIntoView({block: 'center', inline: 'center'});
            best.click();
            return {clicked: true, text: bestText || textOf(best), bestScore};
        }
        """
        try:
            result = await self.page.evaluate(js, side)
            if result and result.get("clicked"):
                logger.info(
                    f"Clicked {side} submit button via fallback: "
                    f"{result.get('text')} (score={result.get('bestScore')})"
                )
                return True
        except Exception as e:
            logger.debug(f"Trade submit fallback failed: {e}")
        return False

    async def _capture_trade_submit_diagnostics(self, path: str, side: str) -> None:
        """Write candidate submit buttons for the current trade context."""
        try:
            payload = await self._evaluate_with_navigation_retry(
                """
                (side) => {
                    const textOf = (el) => {
                        if (!el) return '';
                        const visibleText = (el.innerText || el.textContent || '').trim();
                        const attrs = [
                            el.getAttribute('aria-label') || '',
                            el.getAttribute('title') || '',
                            el.getAttribute('value') || '',
                            el.getAttribute('data-testid') || '',
                            el.getAttribute('data-test') || '',
                            el.getAttribute('id') || '',
                            el.getAttribute('name') || '',
                            el.getAttribute('type') || '',
                        ].filter(Boolean).join(' ');
                        return (visibleText + ' ' + attrs).trim();
                    };
                    const isVisible = (el) => {
                        const rect = el.getBoundingClientRect();
                        const style = window.getComputedStyle(el);
                        return rect.width > 0 && rect.height > 0 && style.visibility !== 'hidden' && style.display !== 'none';
                    };
                    const buttons = Array.from(document.querySelectorAll(
                        'button, [role="button"], input[type="submit"], input[type="button"], div[class*="button"], [tabindex="0"], .cursor-pointer, [data-testid], [data-test], [id]'
                    )).slice(0, 100);
                    return {
                        side,
                        url: window.location.href,
                        hasDialog: !!document.querySelector('[role="dialog"], [class*="dialog"], [class*="modal"]'),
                        buttons: buttons.map((btn) => {
                            const rect = btn.getBoundingClientRect();
                            const container = btn.closest('[role="dialog"], form, [class*="dialog"], [class*="modal"], [class*="trade"], [class*="order"]');
                            return {
                                tag: btn.tagName,
                                text: textOf(btn).slice(0, 160),
                                id: btn.getAttribute('id'),
                                className: btn.getAttribute('class'),
                                role: btn.getAttribute('role'),
                                type: btn.getAttribute('type'),
                                ariaDisabled: btn.getAttribute('aria-disabled'),
                                disabled: !!btn.disabled,
                                visible: isVisible(btn),
                                rect: {x: rect.x, y: rect.y, width: rect.width, height: rect.height},
                                containerRole: container ? container.getAttribute('role') : null,
                                containerClass: container ? container.getAttribute('class') : null,
                                containerText: container ? (container.innerText || container.textContent || '').trim().slice(0, 240) : null,
                            };
                        }),
                    };
                }
                """,
                side,
                label="submit_diagnostics.evaluate",
            )
            with open(path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            logger.warning(f"Trade submit diagnostics saved: {path}")
        except Exception as e:
            logger.debug(f"Failed to capture trade submit diagnostics: {e}")

    async def _confirm_trade(self, timeout: float = 15.0):
        """Wait for trade confirmation.

        Polymtrade shows a brief toast and/or closes the dialog. We wait for
        either the dialog to disappear or a success/toast text to appear.
        """
        deadline = time.time() + max(0.0, timeout)
        while time.time() < deadline:
            try:
                dialog = await self.page.query_selector("[role='dialog']")
            except Exception as e:
                message = str(e).lower()
                if self._is_navigation_race_error(e) or "target page" in message or "context or browser has been closed" in message:
                    logger.warning(
                        "Trade confirmation page changed after submit; treating as submitted "
                        f"and deferring to post-trade verification: {e}"
                    )
                    return
                raise
            if not dialog:
                logger.info("Trade dialog closed; trade likely confirmed")
                return

            try:
                has_success_text = await self.page.evaluate(
                    """
                    () => {
                        const body = document.body ? (document.body.innerText || '') : '';
                        const markers = [
                            'Order submitted', 'Success', 'Confirmed', 'Order placed',
                            '订单已提交', '成功', '卖出成功', '买入成功'
                        ];
                        return markers.some(marker => body.includes(marker));
                    }
                    """
                )
            except Exception as e:
                message = str(e).lower()
                if self._is_navigation_race_error(e) or "target page" in message or "context or browser has been closed" in message:
                    logger.warning(
                        "Trade confirmation page changed after submit; treating as submitted "
                        f"and deferring to post-trade verification: {e}"
                    )
                    return
                raise
            if has_success_text:
                logger.info("Trade confirmed")
                return

            remaining = deadline - time.time()
            if remaining <= 0:
                break
            await asyncio.sleep(min(0.25, remaining))

        logger.warning("Could not detect explicit confirmation, but trade may have been submitted")


    async def _verify_buy_executed(
        self,
        outcome: str,
        amount_usdc: float,
        baseline: dict,
        market_slug: Optional[str] = None,
        market_title: Optional[str] = None,
        timeout: float = 15.0,
    ) -> bool:
        """Best-effort verification that a BUY order actually affected the account.

        Compares USDC/pUSD balance and event-page position quantity before and after
        the trade. If balance dropped by at least 50% of the intended amount, or the
        position quantity increased, the buy is considered verified.

        If verification fails, the trade is still considered executed, but
        `verified=False` is returned for audit follow-up.
        """
        try:
            pre_balance = baseline.get("balance")
            pre_quantity = baseline.get("position_quantity")

            # Give the page a moment to reflect the new balance/order state.
            await asyncio.sleep(3)

            post_balance = await self._get_usdc_balance()
            post_quantity = await self._get_event_page_position_quantity(
                outcome, market_slug=market_slug, market_title=market_title
            )

            logger.info(
                f"BUY verification: pre_balance={pre_balance}, post_balance={post_balance}, "
                f"pre_qty={pre_quantity}, post_qty={post_quantity}, amount={amount_usdc}"
            )

            # Check 1: balance decreased by a meaningful portion of the trade amount.
            if (
                pre_balance is not None
                and post_balance is not None
                and amount_usdc > 0
                and (pre_balance - post_balance) >= amount_usdc * 0.5
            ):
                logger.info("BUY verified: balance decreased")
                return True

            # Check 2: position quantity increased.
            if post_quantity is not None:
                if pre_quantity is None:
                    # We didn't have a pre-trade quantity, but we now see a position.
                    logger.info("BUY verified: new position detected after trade")
                    return True
                if post_quantity > pre_quantity:
                    logger.info("BUY verified: position quantity increased")
                    return True

            # Check 3: success indicator still visible on the page.
            has_success_text = await self.page.evaluate(
                """
                () => {
                    const body = document.body.innerText || '';
                    const successTexts = ['Order submitted', '订单已提交', 'Success', '成功', '买入成功'];
                    return successTexts.some(t => body.includes(t));
                }
                """
            )
            if has_success_text:
                logger.info("BUY verified: success indicator detected")
                return True

            logger.warning("BUY verification could not confirm account change")
            return False
        except Exception as e:
            logger.warning(f"BUY verification failed with exception: {e}")
            return False

    async def _verify_sell_executed(
        self,
        outcome: str,
        size_shares: Optional[float],
        baseline: dict,
        market_slug: Optional[str] = None,
        market_title: Optional[str] = None,
        timeout: float = 15.0,
    ) -> bool:
        """Best-effort verification that a SELL order actually affected the account.

        Compares USDC/pUSD balance and event-page position quantity before and after
        the trade. If the position quantity decreased, or the balance increased by a
        meaningful amount, the sell is considered verified.

        If verification fails, the trade is still considered executed, but
        `verified=False` is returned for audit follow-up.
        """
        try:
            pre_balance = baseline.get("balance")
            pre_quantity = baseline.get("position_quantity")

            # Give the page a moment to reflect the new balance/order state.
            await asyncio.sleep(3)

            post_balance = await self._get_usdc_balance()
            post_quantity = await self._get_event_page_position_quantity(
                outcome, market_slug=market_slug, market_title=market_title
            )

            logger.info(
                f"SELL verification: pre_balance={pre_balance}, post_balance={post_balance}, "
                f"pre_qty={pre_quantity}, post_qty={post_quantity}, size={size_shares}"
            )

            # Check 1: position quantity decreased.
            if pre_quantity is not None and post_quantity is not None:
                delta = pre_quantity - post_quantity
                if delta > 0.001:
                    logger.info(f"SELL verified: position quantity decreased by {delta}")
                    return True

            # Check 2: balance increased by a meaningful portion of the trade value.
            # SELL releases USDC/pUSD, so a balance bump is a strong signal.
            if (
                pre_balance is not None
                and post_balance is not None
                and post_balance > pre_balance + 0.01
            ):
                logger.info("SELL verified: balance increased")
                return True

            # Check 3: success indicator still visible on the page.
            has_success_text = await self.page.evaluate(
                """
                () => {
                    const body = document.body.innerText || '';
                    const successTexts = ['Order submitted', '订单已提交', 'Success', '成功', '卖出成功', 'Order placed'];
                    return successTexts.some(t => body.includes(t));
                }
                """
            )
            if has_success_text:
                logger.info("SELL verified: success indicator detected")
                return True

            logger.warning("SELL verification could not confirm account change")
            return False
        except Exception as e:
            logger.warning(f"SELL verification failed with exception: {e}")
            return False


def apply_portfolio_position_line_fallback(position: dict) -> None:
    """Recover position fields when Polymtrade splits side, bullet, and quantity lines."""
    lines = [str(line).strip() for line in position.pop("_rawLines", []) if str(line).strip()]
    if not lines:
        return

    if not position.get("side") or not position.get("quantity"):
        for index, line in enumerate(lines):
            if "•" not in line:
                continue
            parts = [part.strip() for part in line.split("•", 1)]
            side = parts[0] or (lines[index - 1] if index > 0 else "")
            quantity_text = parts[1] or (lines[index + 1] if index + 1 < len(lines) else "")
            quantity_match = re.search(r"([0-9]+(?:\.[0-9]+)?)", quantity_text.replace(",", ""))
            if not position.get("side"):
                position["side"] = side
            if not position.get("quantity") and quantity_match:
                position["quantity"] = float(quantity_match.group(1))
            break

    if not position.get("side") or not position.get("quantity"):
        # v2 rows render side ("No") and quantity ("17.4 shares") as separate
        # lines with no bullet separator.
        for line in lines:
            if not position.get("side") and re.fullmatch(r"(?i)yes|no|up|down", line):
                position["side"] = line
                continue
            if not position.get("quantity"):
                qty_match = re.fullmatch(
                    r"([0-9]+(?:\.[0-9]+)?)\s*(?:shares|份)",
                    line.replace(",", ""),
                    re.IGNORECASE,
                )
                if qty_match:
                    position["quantity"] = float(qty_match.group(1))

    if position.get("currentValue") is None:
        value_line = next(
            (line for line in lines if re.fullmatch(r"\$[0-9][0-9,]*(?:\.[0-9]+)?", line)),
            None,
        )
        if value_line:
            position["currentValue"] = float(value_line.replace("$", "").replace(",", ""))

    if position.get("pnl") is None:
        pnl_line = next(
            (line for line in lines if re.fullmatch(r"[+-]\$[0-9][0-9,]*(?:\.[0-9]+)?", line)),
            None,
        )
        if pnl_line:
            position["pnl"] = float(pnl_line.replace("$", "").replace(",", ""))

    if position.get("percentPnl") is None:
        percent_line = next((line for line in lines if "%" in line), None)
        percent_match = re.search(r"(-?[0-9]+(?:\.[0-9]+)?)%", percent_line or "")
        if percent_match:
            position["percentPnl"] = float(percent_match.group(1))
    if (
        position.get("percentPnl") is not None
        and position.get("pnl") is not None
        and position["pnl"] < 0
        and position["percentPnl"] > 0
    ):
        position["percentPnl"] = -position["percentPnl"]


def apply_redeemable_quantity_derivation(position: dict) -> None:
    """Fill quantity for settled (redeemable) rows whose card shows no share count.

    A redeemable row is a resolved market: winning shares redeem at exactly $1.00 each,
    so the displayed value equals the share count. Live positions stay fail-closed —
    this only applies when the page itself marks the row redeemable.
    """
    if position.get("quantity") or not position.get("redeemable"):
        return
    value = position.get("currentValue")
    if isinstance(value, (int, float)) and value > 0:
        position["quantity"] = float(value)
        logger.info(f"Derived quantity from redeem value for {position.get('marketTitle')}: {value}")


DATA_API_POSITIONS_URL = "https://data-api.polymarket.com/v2/positions"


def map_data_api_position(row: dict) -> dict | None:
    """Map one Polymarket data-api v2 position to the scraper shape; None when unusable."""
    title = row.get("title")
    outcome = row.get("outcome")
    size = row.get("current_size")
    if not isinstance(title, str) or not title.strip():
        return None
    if not isinstance(outcome, str) or not outcome.strip():
        return None
    if not isinstance(size, (int, float)) or size <= 0:
        return None

    def num(key):
        value = row.get(key)
        return float(value) if isinstance(value, (int, float)) else None

    return {
        "marketTitle": title,
        "side": outcome,
        "quantity": float(size),
        "currentValue": num("current_value"),
        "pnl": num("unrealized_pnl"),
        "percentPnl": num("percent_pnl"),
        "marketIcon": row.get("icon") if isinstance(row.get("icon"), str) else None,
        "href": None,
        "redeemable": bool(row.get("redeemable")),
        "conditionId": row.get("condition_id") if isinstance(row.get("condition_id"), str) else None,
        "marketSlug": row.get("slug") if isinstance(row.get("slug"), str) else None,
        "eventSlug": row.get("event_slug") if isinstance(row.get("event_slug"), str) else None,
    }


def parse_data_api_positions(payload) -> list[dict] | None:
    """Validate the v2 envelope and map every row. Dust/closed rows (size <= 0) are
    skipped; any other unusable row voids the whole fallback (fail-closed)."""
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        return None
    positions = []
    for row in payload["data"]:
        if not isinstance(row, dict):
            return None
        size = row.get("current_size")
        if isinstance(size, (int, float)) and size <= 0:
            continue
        mapped = map_data_api_position(row)
        if mapped is None:
            return None
        positions.append(mapped)
    return positions


def validate_portfolio_position(position: dict) -> bool:
    """Return True only if a scraped position has the critical fields needed by the backend.

    Bridge scrapes frequently return null/missing values. Passing incomplete rows to the
    backend creates phantom zero-quantity holdings, so we drop them here and log a warning.
    """
    title = position.get("marketTitle")
    side = position.get("side")
    quantity = position.get("quantity")
    if not title or not isinstance(title, str) or not title.strip():
        logger.warning(f"Dropping invalid portfolio position (missing title): {position}")
        return False
    if not side or not isinstance(side, str) or not side.strip():
        logger.warning(f"Dropping invalid portfolio position (missing side): {position}")
        return False
    if not isinstance(quantity, (int, float)) or quantity <= 0:
        logger.warning(f"Dropping invalid portfolio position (bad quantity): {position}")
        return False
    return True
