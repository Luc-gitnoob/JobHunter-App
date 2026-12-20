"""Generalized local Playwright LinkedIn browser module (no hardcoded user details)."""

import asyncio
import random
import re
from pathlib import Path
from typing import Optional
from urllib.parse import quote_plus

NON_REFERRER_RE = re.compile(
    r"\b(intern|internship|student|apprentice|trainee|undergrad|fresher)\b",
    re.IGNORECASE,
)

SELECTORS = {
    "result_card": ".reusable-search__result-container, li.entity-result",
    "result_name": ".entity-result__title-text a span[aria-hidden='true']",
    "result_headline": ".entity-result__primary-subtitle",
    "result_link": ".entity-result__title-text a",
    "message_button": 'main a[href*="/messaging/compose/"]:visible',
    "message_box": (
        '.msg-overlay-conversation-bubble:not(.msg-overlay-conversation-bubble--is-minimized) '
        'div.msg-form__contenteditable[contenteditable="true"]:visible, '
        'main div.msg-form__contenteditable[contenteditable="true"]:visible'
    ),
    "send_message_button": (
        '.msg-overlay-conversation-bubble:not(.msg-overlay-conversation-bubble--is-minimized) '
        'button.msg-form__send-button:visible, '
        'main button.msg-form__send-button:visible'
    ),
    "chat_sender_name": ".msg-s-message-group__name, .msg-s-event-listitem__name",
    "chat_message_item": ".msg-s-event-listitem, ul.msg-s-message-list-content li",
    "close_overlay_button": '.msg-overlay-conversation-bubble button[aria-label*="Close" i]',
    "connect_button": 'main button:text-is("Connect"):visible, main button[aria-label*="Invite"][aria-label*="connect" i]:visible',
    "send_invite_button": 'button:text-is("Send without a note"):visible, [role="dialog"] button:text-is("Send"):visible',
    "inbox_unread_thread": "li.msg-conversation-listitem--unread",
}


def is_non_referrer(headline: str) -> bool:
    return bool(headline and NON_REFERRER_RE.search(headline))


def headline_mentions_other_company(headline: str, target_company: str) -> bool:
    """Return True if headline explicitly claims employment at a different company ('@ Foo' / 'at Foo')."""
    if not headline or not target_company:
        return False
    hl = headline.lower()
    target = target_company.lower().strip()
    m = re.search(r"(?:@|\bat\b)\s+([a-z0-9][a-z0-9 .&-]{1,40})", hl)
    if not m:
        return False
    mentioned = m.group(1).split("|")[0].split("•")[0].strip()
    if not mentioned or mentioned.startswith(("ex-", "former")):
        return False
    return target not in mentioned and mentioned not in target


class LinkedInBrowser:
    def __init__(
        self,
        candidate_name: str,
        profile_dir: str = "./linkedin_browser",
        daily_message_limit: int = 30,
        daily_connection_limit: int = 30,
    ):
        self.candidate_first = (candidate_name or "Me").strip().split()[0].lower()
        self.profile_dir = str(Path(profile_dir).resolve())
        self.daily_message_limit = daily_message_limit
        self.daily_connection_limit = daily_connection_limit
        self.messages_sent_today = 0
        self.connections_sent_today = 0
        self._pw = None
        self.context = None
        self.page = None

    async def start(self) -> None:
        from playwright.async_api import async_playwright

        self._pw = await async_playwright().start()
        self.context = await self._pw.chromium.launch_persistent_context(
            self.profile_dir,
            headless=False,
            viewport={"width": 1280, "height": 860},
        )
        self.page = self.context.pages[0] if self.context.pages else await self.context.new_page()

    async def close(self) -> None:
        if self.context:
            await self.context.close()
        if self._pw:
            await self._pw.stop()

    async def ensure_logged_in(self) -> bool:
        await self.page.goto("https://www.linkedin.com/feed/", wait_until="domcontentloaded")
        await asyncio.sleep(2)
        if "login" in self.page.url or "checkpoint" in self.page.url:
            print("\nPlease sign in to LinkedIn in the opened Chrome window, then press Enter here...")
            await asyncio.to_thread(input)
            await asyncio.sleep(2)
        return "login" not in self.page.url

    async def _random_delay(self, low: float = 2.0, high: float = 4.5) -> None:
        await asyncio.sleep(random.uniform(low, high))

    async def _close_overlays(self) -> None:
        try:
            btns = self.page.locator(SELECTORS["close_overlay_button"])
            for i in range(await btns.count()):
                await btns.nth(i).click(timeout=1500)
        except Exception:
            pass

    async def search_company_people(self, company_name: str, degree: str = "1st", limit: int = 5) -> list[dict]:
        """Search LinkedIn people at a company (1st or 2nd degree).
        For 2nd degree, runs a single combined boolean query prioritizing 1 recruiter + (limit - 1) engineers.
        """
        from core.outreach.message_templates import is_recruiter_headline

        net_code = '["F"]' if degree == "1st" else '["S"]'
        kw = (
            f'"{company_name}" ("Software Engineer" OR "Engineering Manager" OR "Tech Lead" OR "Technical Recruiter" OR "Talent Acquisition")'
            if degree == "2nd"
            else company_name
        )
        url = (
            f"https://www.linkedin.com/search/results/people/"
            f"?keywords={quote_plus(kw)}&network={quote_plus(net_code)}"
        )
        await self.page.goto(url, wait_until="domcontentloaded")
        await self._random_delay()

        valid = []
        cards = self.page.locator(SELECTORS["result_card"])
        count = min(await cards.count(), max(limit * 2, 10))
        for i in range(count):
            card = cards.nth(i)
            try:
                name_el = card.locator(SELECTORS["result_name"]).first
                link_el = card.locator(SELECTORS["result_link"]).first
                head_el = card.locator(SELECTORS["result_headline"]).first
                name = (await name_el.inner_text()).strip()
                href = (await link_el.get_attribute("href") or "").split("?")[0]
                headline = (await head_el.inner_text()).strip() if await head_el.count() else ""
                if (
                    not name
                    or "/in/" not in href
                    or is_non_referrer(headline)
                    or headline_mentions_other_company(headline, company_name)
                ):
                    continue
                valid.append({"name": name, "profile_url": href, "headline": headline})
            except Exception:
                continue

        if degree == "2nd":
            recruiters = [c for c in valid if is_recruiter_headline(c["headline"])]
            engineers = [c for c in valid if not is_recruiter_headline(c["headline"])]
            return (recruiters[:1] + engineers + recruiters[1:])[:limit]
        return valid[:limit]

    async def inspect_chat_history(self) -> str:
        """Return 'replied', 'no_reply', or 'new' — waits for async history fetch and scans full thread."""
        try:
            active_bubble = self.page.locator(
                ".msg-overlay-conversation-bubble:not(.msg-overlay-conversation-bubble--is-minimized)"
            ).last
            scope = active_bubble if await active_bubble.count() > 0 else self.page.locator("main").first

            try:
                await scope.locator(
                    ".msg-s-message-list-content, .msg-s-event-listitem, .msg-s-message-group__name"
                ).first.wait_for(state="attached", timeout=3500)
                await asyncio.sleep(0.4)
            except Exception:
                pass

            sender_els = scope.locator(SELECTORS["chat_sender_name"])
            sender_count = await sender_els.count()
            if sender_count > 0:
                senders = []
                for i in range(sender_count):
                    txt = (await sender_els.nth(i).inner_text()).strip().lower()
                    if txt:
                        senders.append(txt)
                if any(self.candidate_first not in s for s in senders):
                    return "replied"
                if senders:
                    return "no_reply"

            msg_list = scope.locator(".msg-s-message-list-content").first
            if await msg_list.count() > 0:
                full_text = (await msg_list.inner_text()).lower()
                if any(tok in full_text for tok in ("referral", "drive.google.com/file", "linkedin.com/jobs/view/")):
                    return "no_reply"
        except Exception:
            pass
        return "new"

    async def send_message(
        self,
        profile_url: str,
        message: str,
        warm_message: Optional[str] = None,
        followup_message: Optional[str] = None,
        expected_company: Optional[str] = None,
    ) -> str:
        if self.messages_sent_today >= self.daily_message_limit:
            return "cap_reached"
        await self.page.goto(profile_url, wait_until="domcontentloaded")
        await self._random_delay()
        await self._close_overlays()
        if expected_company:
            try:
                actual_co = (await self.page.evaluate("""() => {
                    const links = Array.from(document.querySelectorAll('main a[href*="/company/"]'));
                    for (const a of links) {
                        const txt = (a.innerText || '').trim();
                        if (!txt || /^\\d+[hdwmy]o?$/i.test(txt)) continue;
                        return txt;
                    }
                    return '';
                }""")).lower().strip()
                verified = False
                exp_l = expected_company.lower().strip()
                if actual_co:
                    verified = True
                    if exp_l not in actual_co and actual_co not in exp_l:
                        return "left_company"
                if not verified:
                    hl_el = self.page.locator("main div.text-body-medium.break-words").first
                    if await hl_el.count() > 0:
                        live_hl = (await hl_el.inner_text()).strip()
                        if live_hl and headline_mentions_other_company(live_hl, expected_company):
                            return "left_company"
            except Exception:
                pass
        try:
            await self.page.locator(SELECTORS["message_button"]).first.click(timeout=8000)
            msg_box = self.page.locator(SELECTORS["message_box"]).last
            await msg_box.wait_for(state="visible", timeout=6000)
        except Exception:
            return "failed"

        state = await self.inspect_chat_history()
        sent_as_followup = False
        if state == "no_reply":
            if followup_message:
                final_msg = followup_message
                sent_as_followup = True
            else:
                await self._close_overlays()
                return "no_reply"
        else:
            final_msg = warm_message if (state == "replied" and warm_message) else message
        try:
            await msg_box.click()
            await msg_box.fill(final_msg)
            await asyncio.sleep(0.5)
            await self.page.locator(SELECTORS["send_message_button"]).last.click(timeout=5000)
            self.messages_sent_today += 1
            await self._close_overlays()
            return "sent_followup" if sent_as_followup else ("sent_warm" if state == "replied" else "sent")
        except Exception:
            await self._close_overlays()
            return "failed"

    async def check_inbox_for_unread(self) -> list[dict]:
        """List unread LinkedIn messaging thread previews for reply syncing."""
        await self.page.goto("https://www.linkedin.com/messaging/", wait_until="domcontentloaded")
        await self._random_delay()
        threads = await self.page.query_selector_all(SELECTORS["inbox_unread_thread"])
        unread = []
        for thread in threads[:15]:
            try:
                text = (await thread.inner_text()).strip()
                if text:
                    unread.append({"preview": text})
            except Exception:
                continue
        return unread

    async def send_connection_request(self, profile_url: str) -> str:
        if self.connections_sent_today >= self.daily_connection_limit:
            return "cap_reached"
        await self.page.goto(profile_url, wait_until="domcontentloaded")
        await self._random_delay()
        try:
            btn = self.page.locator(SELECTORS["connect_button"]).first
            await btn.click(timeout=6000)
            send_btn = self.page.locator(SELECTORS["send_invite_button"]).first
            await send_btn.click(timeout=5000)
            self.connections_sent_today += 1
            return "sent"
        except Exception:
            return "failed"
