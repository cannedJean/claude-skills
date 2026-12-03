"""Plan/edit/approve step logic and the long research wait of the Gemini desktop UI Automation driver.

Written purely against uitree.UiTree, so every step runs on FakeTree in tests.
Stdlib only; imports on any OS; never prints, never starts processes.

Rules (spec section 11, Task 8 rulings):
- Binding: a step only touches the document whose URL equals the expected one
  exactly (CONVERSATION_MISMATCH otherwise, also if the URL changes mid-step).
- Surfaces (spec 11/12, X2-A-8): at the fresh chat, at every bind and in every poll (_Poll, the research wait's
  reader) every document of our window must match `surfaces_allowed` (re.search, the patterns' own anchors), else
  UNEXPECTED_SURFACE {reason: document} (the URL is never put in the details).
- new_chat (X2-A-9): only a match inside a navigation landmark (the sidebar) whose href/Value, when present, is on
  https://gemini.google.com is invoked; a link named like it in the conversation body never is.
- An `optional` locator's absence counts as a state only when a positive anchor
  (`prompt_input`, or `tools` for the Deep Research button) resolved in the same
  snapshot; otherwise the snapshot proves nothing.
- Plan cards are the outermost `plan_card`-prefixed turns holding a `plan_start`
  button. The newest card is the last one in document order; it is accepted
  only when its start button is enabled and the card count grew past
  `prev_cards` by exactly one (`prev_cards` is only this internal start-holding baseline; the edit identifies the
  revised card by turn id instead: a start-holding turn that was no plan-control turn before, X2-A-1). The count
  reported everywhere else (plan/edit result `cards`, probe `plan_cards`, approve `expect_cards` and ApproveResult.cards) is
  the number of PLAN-CONTROL turns: outermost plan-card turns holding any plan control (plan_start, plan_edit,
  plan_cancel_countdown, plan_retry_without_dr), also one without a start (`_control_turns`). Its countdown is cancelled the moment it is seen
  (`취소`), then verified for `cancel_verify_s`: start still enabled, no
  `stop_response`, and at the end no `취소` left in the card. If that fails (or
  there is no usable `취소`), `plan_edit` is the second stop: Gemini's canned
  turn (a NEW non-card turn, which shows `stop_response` while generating) is
  waited out for `turn_timeout_s`, then the same verification runs again; the fallback counts only when that canned
  turn was seen finished (X2-A-2), else COUNTDOWN_NOT_CANCELLED.
  Research progress (no enabled start in the card + `stop_response`) is stopped
  and reported as UNREVIEWED_START; a card first seen with its start disabled
  counts as a fired countdown. Any other failed check is
  COUNTDOWN_NOT_CANCELLED. A timeout, COUNTDOWN_NOT_CANCELLED or LocatorMiss
  while `stop_response` is present invokes `stop_response` first (details get
  stop_invoked/stopped). A BackendError escaping the plan wait or the edit first
  cancels the newest visible countdown and stops a running response (best effort,
  recorded in exc.stop_attempt), then propagates. While a response runs, a card count below
  `prev_cards` or a newest card without its start also means UNREVIEWED_START.
  Fail closed, never retried.
- Plan/edit reload recovery (spec 11-8, G4 fix 7, measured 2026-12-02/03 on a hidden window: the newest reply turn
  stayed an empty container for the whole card wait): at most ONE recover_conversation per card wait, only when, in
  one snapshot, render_stall_s passed since the wait began, no new card was seen, stop_response is absent with its
  positive anchor (never while Gemini writes), the reply is not rendered (no model-response turn after the newest
  user-query turn, or the newest one has no named allowed descendant), the job's return link is visible now, and the
  card wait still has room for a whole recovery (recovery_budget_s; the relay deadline never kills a reload). False ->
  no second recovery (PLAN_TIMEOUT at the end); CONVERSATION_MISMATCH / UNEXPECTED_SURFACE propagate. After ANY
  attempt (also a failed one, also with the same document id) the poll is re-bound and new cards are found by POSITION
  (start-holding turns at plan-control index >= the plan-control count before the send), since node ids may have
  changed. A card first seen after a SUCCESSFUL recovery with an enabled start and no countdown (measured: a reloaded
  card has none) is verified for cancel_verify_s (start enabled, no stop_response, no research status/title/done
  phrase) and accepted with cancel "reloaded"; never the plan_edit stop. A countdown that renders during that verify
  is cancelled at once; a reloaded card that shows a countdown takes the normal stops; one whose start is disabled, or research progress, is
  UNREVIEWED_START. Result and wait errors carry `recoveries: [{at, why: "reply_not_rendered", ok}]` (only when one
  ran).
- Acts: only BackendError (pattern missing, element gone, COM/OS error) counts
  as "did not act" and falls through to the next stop; its type name is
  recorded (UI_ACTION_FAILED.error, COUNTDOWN_NOT_CANCELLED.act_errors).
  Programming errors propagate.
- Polling interval = max(cfg.poll_min_s, 2 x duration of the last snapshot).
- Every StepError.details and every returned value has passed privacy.scrub.
- edit_plan: refuses with ALREADY_STARTED (nothing invoked) when a research signal is present or a user-query turn
  (automation id prefix `user-query-content`, the turn a research start posts) follows the newest plan-control turn;
  acts only on that turn's plan_edit and only when its plan_start is present and enabled (X2-A-5, LocatorMiss else).
  Its stop-first handling (stop_response on a failure) applies only once it acted itself (plan_edit invoked or the
  feedback sent): a response it did not start is never stopped.
- probe_conversation reads starts only with the positive anchor prompt_input (UI_LOCATOR_MISS else, X2-A-4).
- approve (spec 11-9, 23): binds the job URL (with privacy allow-list check, else UNEXPECTED_SURFACE), refuses when
  research already started (stop_response, a research status, the done phrase, a report control or a user-query turn
  after the newest plan-control turn: ALREADY_STARTED, never a second Invoke), when any turn follows the newest plan-control turn without such a signal (the edit
  fallback's canned turn, an error turn: PLAN_CARD_STALE reason turn_after_card - a start through that turn is
  unmeasured, so never) and when the newest plan-control turn is not the newest card with an ENABLED plan_start, has
  a running countdown, or the plan-control turn count is not the reviewed one (PLAN_CARD_STALE). Then one Invoke of that start (no retry, `before_invoke` runs right before it) and a progress
  signal within approve_verify_s (else RESEARCH_NOT_STARTED).
- Return-link check (G4 fix 8, measured 2026-12-03: a closed sidebar leaves no conversation link in the tree): where a
  recovery is decided (wait_research's stall, the plan/edit reload trigger, recover_conversation), a link that is not
  visible while the sidebar is closed makes the step expand the sidebar once and look for the link for ui_timeout_s (URL
  value only, names never read). Not there: collapsed again, no reload. There: the recovery runs and the sidebar is
  collapsed again after it (best effort).
- wait_research (spec 11-10, 21.3, 23.2/23.3): reads the tree only (never refreshes by itself); its only own act is that
  single sidebar toggle at the recovery decision.
  Every poll re-binds the single document whose URL equals the job URL (else CONVERSATION_MISMATCH), enforces the
  privacy allow-list (else UNEXPECTED_SURFACE), and resolves the positive anchor `prompt_input` (else UI_LOCATOR_MISS),
  so progress of another conversation never counts and label drift fails fast. Progress signature = (allowed node
  count, research status texts, thought titles, allowed text length); status texts and thought titles are taken from
  allowed nodes after the newest plan card, outside the report panel, chat markers excluded (thought titles only when
  a card exists). Completion = stop_response absent (positive anchor prompt_input) AND the done phrase in the last
  turn after the card AND >= 1 report control inside the report panel, held for complete_hold_s with a stable
  signature. After stall_s without a signature change the injected `recover(url) -> bool` (spec 11-12) is called at
  most once and only when an enabled, invokable Hyperlink inside a navigation landmark, not offscreen (nor any
  ancestor), whose URL equals the job URL exactly is in the tree now; otherwise RECOVERY_UNAVAILABLE (nothing refreshed). A second
  stall, a failed recovery (False or BackendError) -> RESEARCH_STALLED. max_wait_s is a separate hard cap
  (RESEARCH_TIMEOUT), with every sleep clamped to the remaining budget. A BackendError while reading the tree is
  retried up to backend_retries consecutive times, then re-raised; other errors propagate. Progress lines go to
  on_progress as "[Ns] Progress: <text>" (relay PROGRESS_RE), status and title scrubbed individually before joining.
  Wait errors carry longest_no_change_s, recoveries and last_status in their details, and left_conversation when a failed
  recovery left the app on another page.
- recover_conversation (spec 11-12, 20-8/9, 21.3): the `recover` the driver passes to wait_research. Only when the
  return link is visible in the bound document now: app menu `보기 -> 새로고침` -> exactly the fresh-chat URL ->
  sidebar opened if closed -> the return link matched by URL value only (retried RETURN_LINK_WAIT_S) -> re-bind to
  exactly the job URL (else CONVERSATION_MISMATCH) -> a running countdown cancelled at once (`취소` of the newest
  plan-control turn with an enabled start and no user turn after it, whatever titles, statuses, report panel or
  stop_response show; no other `취소` is ever pressed; still there at the end: False) -> sidebar closed again.
  False (never a BackendError) when a step of it cannot be done.
- extract_report (spec 11-10, 23.3): reads only. Re-binds the job URL exactly, re-checks the completion combination
  in that snapshot, then report_md (find_report_root on the allow-list, to_markdown, report_stats, structural_check);
  structural problems are returned as warnings, never raised.
- Node ids must stay stable for the same UI element across snapshots (the UIA
  backend uses runtime ids); the cancel verification tracks the card by id.

Error codes (StepError.code; "started?" = may research have started):
    CONVERSATION_MISMATCH  no/several documents with the expected URL, URL changed or document gone mid-step,
                           send on a non-fresh chat, unexpected URL after send. started? no (nothing sent or the
                           step stops before acting on the other document; approve: no before its Invoke, possible
                           after it (the re-bind of a read after the Invoke) - collect later, never approve again)
    INPUT_NOT_EMPTY        send button present before typing (input holds text). started? no
    PROMPT_READBACK_MISMATCH  typed value hash differs or send never appeared; input cleared, not sent. started? no
    SEND_NOT_AVAILABLE     no send button to invoke. started? no
    MODEL_NOT_AVAILABLE    no menu item matches (details.available lists the menu). started? no
    MODEL_AMBIGUOUS        several menu items match (details.matches). started? no
    MODEL_NOT_SELECTED     the chosen item is not checked after selection. started? no
    DEEP_RESEARCH_TOGGLE_NOT_FOUND  tools menu items or the Deep Research button did not appear. started? no
    UI_ACTION_FAILED       the node supports none of the patterns tried or the backend failed (details.error =
                           exception type name). started? no for menus/prompt; stops never raise it (they fall
                           through to the next stop); approve (the plan_start Invoke itself): possible (a backend
                           error cannot prove the click did not land) - collect later, never approve again
    UI_TIMEOUT             a local UI reaction did not happen (details.waiting_for); in edit_plan, once it acted
                           (plan_edit or the feedback), stop_response is invoked first if present. started? no (the
                           plan card is not touched by these waits)
    NO_PLAN_CARD           edit_plan/approve found no plan card. started? no
    SAFETY_BLOCKED         the newest response, no longer being written, holds a safety phrase. started? no
    GEMINI_ERROR_RESPONSE  the newest response, no longer being written, holds an error phrase (never retried). started? no (plan/edit);
                           approve (read after the Invoke): possible - the Invoke was delivered and Gemini answered
                           with an error turn; collect later, never approve again
    PLAN_TIMEOUT           no new card within card_timeout_s (also after the one reload recovery, details.recoveries);
                           stop_response invoked first if present. started? possible (a card may have been missed) -
                           check details.stop_invoked
    PLAN_CARD_COUNT_MISMATCH  more than one new card; every new card's cancel was invoked and no progress was
                           seen afterwards (else UNREVIEWED_START). started? unlikely
    PLAN_CARD_UNRECOGNISED a turn-scoped plan_start lookup unexpectedly matched (internal guard). started? possible
    UNREVIEWED_START       research progress seen; stop_response invoked (details.stopped). started? YES
    COUNTDOWN_NOT_CANCELLED  cancel and edit fallback could not be verified; stop_response invoked first if
                           present (details.stop_invoked, act_errors). started? possible (not seen yet)
    ALREADY_STARTED        approve/edit_plan: research already runs or ran in the bound conversation (details.signal,
                           `user_query_after_card` for a user turn after the newest card); nothing invoked.
                           started? YES (before this call)
    PLAN_CARD_STALE        approve: a turn follows the newest plan-control turn with no research signal
                           (details.reason turn_after_card), the newest plan-control turn has no enabled plan_start,
                           has a running countdown, or the plan-control turn count differs from expect_cards (raised
                           before the Invoke); nothing invoked. started? no
    RESEARCH_NOT_STARTED   approve: plan_start invoked once, no progress signal within approve_verify_s. started?
                           possible (the hidden window may lag) - collect later, never approve again
    RESEARCH_STALLED       wait: no progress for stall_s after the one recovery, or the recovery failed. started? YES
                           (research may still finish on the server - collect again later)
    RECOVERY_UNAVAILABLE   wait: no progress for stall_s and no visible return link / no recover callable; nothing was
                           refreshed. started? YES (collect again later)
    RESEARCH_TIMEOUT       wait: the max_wait_s hard cap passed (independent of the stall timer). started? YES
    REPORT_EMPTY           extract_report: the completion combination no longer holds (details.reason not_complete),
                           no report panel / root (no_report_root) or nothing rendered (empty_markdown); nothing is
                           printed or written. started? YES (collect again later)
    UNEXPECTED_SURFACE     every step: a document outside `surfaces_allowed` is in our window (details.reason
                           document); approve/wait also: privacy region_check failed or the allow-list is empty
                           (unreadable surface). Nothing more is invoked or refreshed, except: the plan wait (also
                           the edit once it acted) cancels the newest countdown and stops a running response first
                           (best effort, details.stop_attempt); the recovery cancels the newest countdown and closes
                           the sidebar it opened (details.countdown_attempt); send_and_bind never raises it after the
                           send (the plan wait does). An UNREVIEWED_START whose stop wait meets it keeps its code
                           (details.stop_error). started? plan/edit: possible once the prompt/feedback was
                           sent; approve: no when raised by the first read (before the Invoke), possible when raised
                           by a read after the Invoke (collect later, never approve again); wait: YES (collect later)
approve, after its single Invoke, can raise only: CONVERSATION_MISMATCH and UNEXPECTED_SURFACE (from the re-bound
reads), a BackendError re-raised once cfg.backend_retries consecutive read failures are used up (also one raised by
the report_panel scope lookup inside a read, which is not retried), GEMINI_ERROR_RESPONSE and RESEARCH_NOT_STARTED:
research may have started in every one of them, so the caller collects later and never approves again.
LocatorMiss (UI_LOCATOR_MISS payload) is raised for label drift; during the plan wait it may carry stop_invoked.
"""
import hashlib
import re
import time
import unicodedata
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

import locators
import privacy
import report_md
from locators import LocatorContext, LocatorMiss, resolve
from uitree import Node, PatternNotSupported

FRESH_URL = "https://gemini.google.com/app"
CONVERSATION_RE = re.compile(r"^https://gemini\.google\.com/app/[0-9a-f]{8,}$")
DEFAULT_CARD_PREFIX = "model-response-message-content"
# Errors a UiTree backend raises when an act cannot happen: pattern missing (PatternNotSupported),
# element gone (LookupError/KeyError, FakeTree raises KeyError), COM/OS failure (OSError; the UIA backend
# maps COMError onto an OSError subclass). Only these count as "did not act"; anything else is a bug and
# propagates.
BackendError = (PatternNotSupported, LookupError, OSError)
# The sidebar toggle: '사이드바 열기' has expand/collapse and no invoke (measured 2026-12-03, app 1.21.1). The patterns of
# '사이드바 닫기' and '더보기' are unmeasured, so locators.json requires none for them.
SIDEBAR_OPEN_PREFS = ("expand", "invoke")
SIDEBAR_CLOSE_PREFS = ("collapse", "invoke")
# fail-closed exits that invoke stop_response first when it is present (details get stop_invoked/stopped)
STOP_FIRST_CODES = ("PLAN_TIMEOUT", "UI_TIMEOUT", "COUNTDOWN_NOT_CANCELLED")


class StepError(Exception):
    """A step failed with a protocol error code; `details` is already scrubbed."""

    def __init__(self, code: str, details: Optional[dict] = None):
        self.code = code
        self.details = privacy.scrub(dict(details or {}))
        super().__init__(code)


@dataclass
class StepConfig:
    poll_min_s: float = 0.1
    card_timeout_s: float = 900
    cancel_verify_s: float = 5
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    ui_timeout_s: float = 15        # menus, buttons, local UI reactions
    bind_timeout_s: float = 60      # URL bind after send (measured 13 s)
    turn_timeout_s: float = 120     # Gemini's canned turn after `plan_edit`
    stop_timeout_s: float = 300     # stop_response gone after invoking it
    approve_verify_s: float = 60    # progress signal after the plan_start Invoke (live: ~12 s)
    research_poll_s: float = 5      # research wait poll interval (spec 11-10)
    stall_s: float = 3600           # no progress signature change -> the one recovery (spec 23.2)
    complete_hold_s: float = 20     # the completion combination must hold this long (spec 23.3)
    max_wait_s: float = 4 * 3600    # hard cap of the research wait, separate from the stall timer
    backend_retries: int = 3        # consecutive BackendErrors tolerated while reading the tree in the wait
    render_stall_s: float = 90      # plan/edit card wait: empty reply turn this long -> the one reload recovery


# -- small helpers -----------------------------------------------------------
def _norm(s: str) -> str:
    return " ".join(unicodedata.normalize("NFC", s or "").split())


def _fold(s: str) -> str:
    return _norm(s).casefold()


def _sha(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _checked(n: Node) -> bool:
    return str((n.aria or {}).get("checked", "")).strip().lower() == "true"


def _try(ctx: LocatorContext, key: str) -> Optional[List[Node]]:
    """resolve(), but a miss (including a missing composer anchor) gives None."""
    try:
        return resolve(key, ctx)
    except LocatorMiss:
        return None


def _absent(ctx: LocatorContext, key: str, anchor: str) -> Optional[bool]:
    """True/False only when the positive anchor resolved in this snapshot; else None."""
    if not _try(ctx, anchor):
        return None
    ent = ctx.locs["locators"].get(key) or {}
    if ent.get("scope") == "composer" and not locators._scope_roots("composer", ctx, key):
        return None   # no composer root (min_buttons unmet): a missing composer button proves nothing (X2-C-11)
    found = _try(ctx, key)
    if found is None:
        return None
    return not found


def _act(tree, node: Node, prefs: Tuple[str, ...], key: str) -> str:
    """Act with the first supported pattern; backend errors (BackendError) try the
    next pattern, then UI_ACTION_FAILED with the last error's type name.
    Programming errors propagate."""
    error = "no_pattern"
    for p in prefs:
        if p in node.patterns:
            try:
                tree.act(node.id, p)
                return p
            except BackendError as exc:
                error = type(exc).__name__
    raise StepError("UI_ACTION_FAILED", {"locator": key, "patterns": sorted(node.patterns), "error": error})


def _try_act(tree, node: Node, prefs: Tuple[str, ...], key: str = "", errors: Optional[list] = None) -> bool:
    """Best-effort act for stops (cancel, edit, stop_response): a backend failure
    means "did not act" (recorded in `errors`) so the next stop is tried."""
    try:
        _act(tree, node, prefs, key)
        return True
    except StepError as exc:
        if exc.code != "UI_ACTION_FAILED":
            raise
        if errors is not None:
            errors.append({"locator": key, "error": exc.details.get("error", "no_pattern")})
        return False


def _phrase_hit(text: str, phrases) -> bool:
    for p in phrases or ():
        if p.startswith("re:"):
            if re.search(p[3:], text):
                return True
        elif _norm(p) and _norm(p) in text:
            return True
    return False


def _surface_ok(url: str, patterns) -> bool:
    for p in patterns:
        if p.startswith("re:"):
            if re.search(p[3:], url):   # the patterns' own anchors (the top bar pattern is a prefix: never fullmatch)
                return True
        elif url == p:
            return True
    return False


def _check_surfaces(docs, locs: dict) -> None:
    """Spec 12 (X2-A-8): every document of our window must match a `surfaces_allowed` pattern (the conversation, the
    top bar, blob: frames); anything else (a crash-reporting dialog, the settings page, an empty URL) is
    UNEXPECTED_SURFACE. Fails closed: no allow-list means nothing is allowed. The URL is never put in the details."""
    patterns = locs.get("surfaces_allowed") or ()
    for d in docs:
        if not _surface_ok(d.value or "", patterns):
            raise StepError("UNEXPECTED_SURFACE", {"reason": "document"})


class _Poll:
    """Snapshots one document; optionally insists that its URL stays `url`. Every snapshot also checks the window's
    documents against `surfaces_allowed` (UNEXPECTED_SURFACE)."""

    def __init__(self, tree, locs: dict, cfg: StepConfig, doc_id: str, url: Optional[str] = None,
                 surfaces: bool = True):
        self.tree, self.locs, self.cfg, self.doc_id, self.url = tree, locs, cfg, doc_id, url
        self.surfaces = surfaces
        self.last_s = 0.0

    def unchecked(self) -> "_Poll":
        """The same poll without the surface check: only for the best-effort stop after UNEXPECTED_SURFACE."""
        return _Poll(self.tree, self.locs, self.cfg, self.doc_id, self.url, surfaces=False)

    def snap(self) -> LocatorContext:
        t0 = self.cfg.clock()
        try:
            doc = self.tree.snapshot(self.doc_id)
        except KeyError:
            raise StepError("CONVERSATION_MISMATCH", {"reason": "document_gone", "expected": self.url or ""})
        if self.surfaces:
            _check_surfaces(self.tree.documents(), self.locs)
        self.last_s = max(0.0, self.cfg.clock() - t0)
        if self.url is not None and doc.value != self.url:
            raise StepError("CONVERSATION_MISMATCH",
                            {"reason": "url_changed", "expected": self.url, "actual": doc.value})
        return LocatorContext(self.tree, doc, self.locs, privacy.allowed_ids(doc))

    def interval(self) -> float:
        return max(self.cfg.poll_min_s, 2.0 * self.last_s)

    def until(self, timeout_s: float, check, what: str, on_timeout=None):
        """Poll until check(ctx) is truthy; on timeout call on_timeout(ctx) (which
        should raise), else raise UI_TIMEOUT."""
        deadline = self.cfg.clock() + timeout_s
        while True:
            ctx = self.snap()
            r = check(ctx)
            if r:
                return r
            if self.cfg.clock() >= deadline:
                if on_timeout is not None:
                    on_timeout(ctx)
                raise StepError("UI_TIMEOUT", {"waiting_for": what, "waited_s": round(timeout_s, 1)})
            self.cfg.sleep(self.interval())


# -- plan card model ---------------------------------------------------------
def _prefix(locs: dict) -> str:
    return (locs.get("scopes", {}).get("plan_card", {})
            .get("ancestor_automation_id_prefix", DEFAULT_CARD_PREFIX))


def _turns(ctx: LocatorContext) -> List[Node]:
    return locators._plan_turns(ctx.doc, _prefix(ctx.locs))


def _find_in(turn: Node, ctx: LocatorContext, key: str) -> List[Node]:
    ent = ctx.locs["locators"][key]
    return [n for n, _ in turn.walk() if locators._matches(n, ent)]


def _turn_ctx(ctx: LocatorContext, turn: Node) -> LocatorContext:
    return LocatorContext(ctx.tree, turn, ctx.locs, ctx.allowed)


def _raise_turn_miss(ctx: LocatorContext, turn: Node, key: str) -> None:
    """Raise the LocatorMiss (with hints) for `key` inside one turn."""
    resolve(key, _turn_ctx(ctx, turn))
    raise StepError("PLAN_CARD_UNRECOGNISED", {"locator": key})


def _cards(ctx: LocatorContext) -> List[Tuple[Node, Node]]:
    """[(turn, plan_start)] in document order."""
    out = []
    for turn in _turns(ctx):
        starts = _find_in(turn, ctx, "plan_start")
        if len(starts) > 1:
            _raise_turn_miss(ctx, turn, "plan_start")  # ambiguous: never guess
        if starts:
            out.append((turn, starts[0]))
    return out


def _control_turns(ctx: LocatorContext) -> List[Node]:
    """Plan-control turns: the outermost plan-card turns holding any PLAN_CONTROLS locator (a card also when it has
    no start). The one count reported by plan/edit (`cards`), probe (`plan_cards`) and checked by approve."""
    return [t for t in _turns(ctx) if any(_find_in(t, ctx, k) for k in locators.PLAN_CONTROLS)]


USER_QUERY_PREFIX = "user-query-content"   # automation id prefix of a user turn (the turn a research start posts)


def _user_query_after(ctx: LocatorContext, card: Node) -> bool:
    """Is there a user-query turn after `card` (document order, outside the card)?"""
    seen = False
    for n, anc in ctx.doc.walk():
        if n.id == card.id or any(a.id == card.id for a in anc):
            seen = True
            continue
        if seen and (n.automation_id or "").startswith(USER_QUERY_PREFIX):
            return True
    return False


def _turn_by_id(ctx: LocatorContext, turn_id: str) -> Optional[Node]:
    return next((t for t in _turns(ctx) if t.id == turn_id), None)


def _turn_text(turn: Node) -> str:
    return " ".join(_norm(n.name) for n, _ in turn.walk() if _norm(n.name))


def extract_plan_text(card: Node, allowed) -> str:
    """Text and heading nodes of the card in document order (allowed ids only,
    nothing inside buttons), `#` x heading level, consecutive duplicates dropped,
    every line scrubbed."""
    lines, prev = [], None
    for n, anc in card.walk():
        if n.id not in allowed or n.ct == "Button" or any(a.ct == "Button" for a in anc):
            continue
        level = n.heading if isinstance(n.heading, int) and not isinstance(n.heading, bool) \
            and 1 <= n.heading <= 6 else None
        if level is None and n.ct != "Text":
            continue
        text = _norm(n.name)
        if not text or text == prev:
            continue
        prev = text
        safe = privacy.scrub(text)
        lines.append("%s %s" % ("#" * level, safe) if level else safe)
    return "\n".join(lines)


# -- binding -----------------------------------------------------------------
def _conversation_docs(docs) -> List[Node]:
    """The Gemini conversation documents (a fresh chat or /app/<id>) among `docs`; the top bar and others excluded."""
    return [d for d in docs if d.value == FRESH_URL or CONVERSATION_RE.match(d.value or "")]


def bind_conversation(tree, url: str, locs: Optional[dict] = None) -> Node:
    """The single document whose URL equals `url` exactly. With `locs`, every document of the window must also match
    `surfaces_allowed` (UNEXPECTED_SURFACE, X2-A-8).

    WARNING: the returned Node is the whole document, sidebar (account, chat
    titles) included. Callers must never serialize or log it; only names of
    privacy.allowed_ids(doc) may be read out, and only through privacy.scrub.
    """
    all_docs = tree.documents()
    if locs is not None:
        _check_surfaces(all_docs, locs)
    docs = [d for d in all_docs if d.value == url]
    if len(docs) != 1:
        raise StepError("CONVERSATION_MISMATCH", {"expected": url, "found": len(docs)})
    return docs[0]


def _in_navigation(anc) -> bool:
    return any((a.role or "").strip().lower() == "navigation" for a in anc)


def _gemini_target(n: Node) -> bool:
    """Every URL the node carries (aria href, Value) is on https://gemini.google.com; none at all is fine (the
    live-recorded new-chat link has neither)."""
    for target in (str((n.aria or {}).get("href") or ""), n.value or ""):
        if target and not locators.href_on_host(target, locators.HREF_HOST):
            return False
    return True


def _new_chat_links(ctx: LocatorContext) -> List[Node]:
    """`new_chat` matches inside a navigation landmark (the sidebar) whose href/Value, when present, is on the Gemini
    host (X2-A-9): a Hyperlink named like it in the conversation body is never one."""
    ids = {n.id for n in (_try(ctx, "new_chat") or [])}
    return [n for n, anc in ctx.doc.walk() if n.id in ids and _in_navigation(anc) and _gemini_target(n)]


def _new_chat_miss(ctx: LocatorContext) -> None:
    """Raise the new_chat LocatorMiss: resolve()'s own (with hints) when nothing matches at all, else one saying that
    no match is a sidebar link (its candidates are never listed: they may be Gemini text)."""
    resolve("new_chat", ctx)
    ent = ctx.locs["locators"]["new_chat"]
    raise LocatorMiss(privacy.scrub({
        "code": "UI_LOCATOR_MISS", "locator": "new_chat", "scope": ent["scope"], "expect": ent["expect"], "found": 0,
        "candidates": [], "hint": "no new_chat link inside a navigation landmark (the sidebar) on the Gemini host",
        "override_snippet": {"version": 1, "locators": {"new_chat": {"names": list(ent["names"])}}}}))


def _wait_conversation_docs(tree, locs: dict, cfg: StepConfig) -> List[Node]:
    """The one conversation document, waiting up to cfg.bind_timeout_s for it to appear (measured 2026-12-02: right
    after a launch the window has none for a few seconds while the page loads). Each read checks the surfaces
    (UNEXPECTED_SURFACE at once); more than one conversation document fails at once; 0 after the wait fails as found 0."""
    state = {"found": 0}

    def read():
        all_docs = tree.documents()
        _check_surfaces(all_docs, locs)
        docs = _conversation_docs(all_docs)
        state["found"] = len(docs)
        if len(docs) > 1:
            raise StepError("CONVERSATION_MISMATCH", {"reason": "conversation_documents", "found": len(docs)})
        return docs or None

    docs = _wait_for(cfg, cfg.bind_timeout_s, read)
    if not docs:
        raise StepError("CONVERSATION_MISMATCH", {"reason": "conversation_documents", "found": state["found"]})
    return docs


_COMPOSER_KEYS = ("prompt_input", "tools", "mode_button")


def _composer_ready(ctx: LocatorContext) -> bool:
    return all(_try(ctx, k) for k in _COMPOSER_KEYS)


def _composer_miss(ctx: LocatorContext) -> None:
    """Raise the normal LocatorMiss (with hints) of the first composer key that still misses."""
    for k in _COMPOSER_KEYS:
        resolve(k, ctx)


def _wait_composer(poll: _Poll, cfg: StepConfig, ctx: LocatorContext) -> LocatorContext:
    """Measured 2026-12-02: on a freshly launched instance the fresh-chat document exists before the composer has
    rendered. Wait (up to cfg.bind_timeout_s) until prompt_input, tools and mode_button all resolve."""
    if _composer_ready(ctx):
        return ctx
    return poll.until(cfg.bind_timeout_s, lambda c: c if _composer_ready(c) else None, "composer", _composer_miss)


def ensure_fresh_chat(tree, locs: dict, cfg: StepConfig) -> Node:
    """Make the conversation document a fresh chat (`/app`) and return it.

    WARNING: the returned Node includes the sidebar (account, chat titles);
    callers must never serialize or log it (use privacy.allowed_ids + scrub).
    """
    docs = _wait_conversation_docs(tree, locs, cfg)
    poll = _Poll(tree, locs, cfg, docs[0].id)
    ctx = poll.snap()
    if ctx.doc.value == FRESH_URL:
        return _wait_composer(poll, cfg, ctx).doc
    opened = False
    links = _new_chat_links(ctx)   # sidebar links only (X2-A-9)
    if not links:
        side = _try(ctx, "sidebar_open")
        if not side:
            _new_chat_miss(ctx)
        _act(tree, side[0], SIDEBAR_OPEN_PREFS, "sidebar_open")
        opened = True
        links = poll.until(cfg.ui_timeout_s, _new_chat_links, "new_chat", _new_chat_miss)
    link = next((n for n in links if "invoke" in n.patterns), links[0])
    _act(tree, link, ("invoke",), "new_chat")
    ctx = poll.until(cfg.ui_timeout_s, lambda c: c if c.doc.value == FRESH_URL else None, "fresh_chat")
    if opened:
        close = _try(ctx, "sidebar_close")
        if close:
            _act(tree, close[0], SIDEBAR_CLOSE_PREFS, "sidebar_close")
        ctx = poll.snap()
        if ctx.doc.value != FRESH_URL:
            raise StepError("CONVERSATION_MISMATCH", {"reason": "url_changed", "expected": FRESH_URL})
    return _wait_composer(poll, cfg, ctx).doc


# -- model and thinking level ------------------------------------------------
def match_names(names: List[str], wanted: str, aliases: Optional[dict] = None) -> List[str]:
    """Case-insensitive substring match of `wanted` (after the alias map) on names."""
    amap = {_fold(k): v for k, v in (aliases or {}).items()}
    needle = _fold(amap.get(_fold(wanted), wanted))
    if not needle:
        return []
    return [n for n in names if needle in _fold(n)]


def _mode_items(ctx: LocatorContext) -> List[Node]:
    return _try(ctx, "mode_item") or []


def _menu_open(tree, poll: _Poll, cfg: StepConfig) -> List[Node]:
    ctx = poll.snap()
    items = _mode_items(ctx)
    if items:
        return items
    _act(tree, resolve("mode_button", ctx)[0], ("expand", "invoke"), "mode_button")
    return poll.until(cfg.ui_timeout_s, _mode_items, "mode_menu", lambda c: resolve("mode_item", c))


def _menu_close(tree, poll: _Poll, cfg: StepConfig) -> None:
    ctx = poll.snap()
    if not _mode_items(ctx):
        return
    _act(tree, resolve("mode_button", ctx)[0], ("collapse", "invoke"), "mode_button")
    poll.until(cfg.ui_timeout_s, lambda c: not _mode_items(c), "mode_menu_closed")


def _choices(tree, poll: _Poll, cfg: StepConfig, kind: str) -> List[Node]:
    items = _menu_open(tree, poll, cfg)
    if kind == "model":
        return items
    known = {n.id for n in items}
    sub = poll.until(cfg.ui_timeout_s, lambda c: _try(c, "thinking_menu"), "thinking_menu",
                     lambda c: resolve("thinking_menu", c))
    _act(tree, sub[0], ("expand", "invoke"), "thinking_menu")
    return poll.until(cfg.ui_timeout_s, lambda c: [n for n in _mode_items(c) if n.id not in known],
                      "thinking_items")


def _pick(tree, poll: _Poll, cfg: StepConfig, wanted: str, aliases: dict, kind: str) -> None:
    items = _choices(tree, poll, cfg, kind)
    names = [n.name for n in items]
    hit_names = match_names(names, wanted, aliases)
    hits = [n for n in items if n.name in hit_names]
    if len(hits) != 1:
        _menu_close(tree, poll, cfg)
        if not hits:
            raise StepError("MODEL_NOT_AVAILABLE", {"kind": kind, "wanted": wanted, "available": names})
        raise StepError("MODEL_AMBIGUOUS", {"kind": kind, "wanted": wanted, "matches": [n.name for n in hits]})
    target = hits[0]
    if _checked(target):
        return
    _act(tree, target, ("invoke", "default_action", "toggle"), "mode_item")

    def settled(c):
        its = _mode_items(c)
        if not its:
            return "closed"
        same = [n for n in its if n.id == target.id]
        return "checked" if same and _checked(same[0]) else None

    if poll.until(cfg.ui_timeout_s, settled, "mode_selected") == "checked":
        return
    again = [n for n in _choices(tree, poll, cfg, kind)
             if n.name in match_names([n.name], wanted, aliases)]
    if len(again) != 1 or not _checked(again[0]):
        _menu_close(tree, poll, cfg)
        raise StepError("MODEL_NOT_SELECTED", {"kind": kind, "wanted": wanted})


def select_mode(tree, locs: dict, cfg: StepConfig, wanted: str, thinking: Optional[str]) -> str:
    """Select the mode (and optionally the thinking level) by the names the menu
    shows at run time; returns the mode-button name afterwards."""
    doc = bind_conversation(tree, FRESH_URL, locs)
    poll = _Poll(tree, locs, cfg, doc.id, FRESH_URL)
    _pick(tree, poll, cfg, wanted, locs.get("model_aliases", {}), "model")
    if thinking is not None:
        _pick(tree, poll, cfg, thinking, {}, "thinking")
    _menu_close(tree, poll, cfg)
    return privacy.scrub(resolve("mode_button", poll.snap())[0].name)


# -- Deep Research -----------------------------------------------------------
def _wait_menu_item(poll: _Poll, cfg: StepConfig, key: str) -> List[Node]:
    def fail(c):
        try:
            resolve(key, c)
        except LocatorMiss as miss:
            raise StepError("DEEP_RESEARCH_TOGGLE_NOT_FOUND", {"waiting_for": key, "locator_miss": miss.payload})

    return poll.until(cfg.ui_timeout_s, lambda c: _try(c, key), key, fail)


def enable_deep_research(tree, locs: dict, cfg: StepConfig) -> None:
    doc = bind_conversation(tree, FRESH_URL, locs)
    poll = _Poll(tree, locs, cfg, doc.id, FRESH_URL)
    ctx = poll.snap()
    tools = resolve("tools", ctx)[0]  # positive anchor for the dr_on absence
    if resolve("dr_on", ctx):
        return
    _act(tree, tools, ("expand", "invoke"), "tools")
    more = _wait_menu_item(poll, cfg, "more_tools")
    _act(tree, more[0], ("expand", "invoke"), "more_tools")
    item = _wait_menu_item(poll, cfg, "dr_item")[0]
    if not _checked(item):
        _act(tree, item, ("toggle", "invoke"), "dr_item")

    def fail(c):
        raise StepError("DEEP_RESEARCH_TOGGLE_NOT_FOUND", {"waiting_for": "dr_on"})

    poll.until(cfg.ui_timeout_s, lambda c: _absent(c, "dr_on", "tools") is False, "dr_on", fail)


# -- prompt ------------------------------------------------------------------
def enter_prompt(tree, locs: dict, cfg: StepConfig, doc: Node, text: str) -> None:
    poll = _Poll(tree, locs, cfg, doc.id, doc.value)
    ctx = poll.snap()
    prompt = resolve("prompt_input", ctx)[0]  # positive anchor: a miss raises, never "empty"
    if resolve("send", ctx):
        raise StepError("INPUT_NOT_EMPTY", {})
    tree.set_value(prompt.id, text)
    info = {"expected_sha256": _sha(text), "expected_len": len(text)}
    try:
        poll.until(cfg.ui_timeout_s, lambda c: _absent(c, "send", "prompt_input") is False, "send")
    except StepError as exc:
        if exc.code != "UI_TIMEOUT":
            raise
        tree.set_value(prompt.id, "")
        raise StepError("PROMPT_READBACK_MISMATCH", dict(info, reason="send_not_shown"))
    value = tree.get_value(prompt.id)
    if _sha(value) != info["expected_sha256"]:
        tree.set_value(prompt.id, "")
        raise StepError("PROMPT_READBACK_MISMATCH",
                        dict(info, reason="hash_mismatch", actual_sha256=_sha(value), actual_len=len(value)))


def _send(tree, ctx: LocatorContext) -> None:
    resolve("prompt_input", ctx)
    send = resolve("send", ctx)
    if not send:
        raise StepError("SEND_NOT_AVAILABLE", {})
    _act(tree, send[0], ("invoke",), "send")


def send_and_bind(tree, locs: dict, cfg: StepConfig, doc: Node) -> str:
    """Send on the fresh chat; returns the `/app/<id>` URL the same document gets."""
    poll = _Poll(tree, locs, cfg, doc.id)
    ctx = poll.snap()
    if ctx.doc.value != FRESH_URL:
        raise StepError("CONVERSATION_MISMATCH", {"reason": "not_fresh_chat", "expected": FRESH_URL})
    _send(tree, ctx)
    # after the send the URL must be bound and reported whatever else the window shows: the plan wait that follows
    # checks the surfaces and, on one, cancels the countdown first (a raise here would leave it running)
    poll = poll.unchecked()

    def bound(c):
        v = c.doc.value or ""
        if v == FRESH_URL:
            return None
        if CONVERSATION_RE.match(v):
            return v
        raise StepError("CONVERSATION_MISMATCH", {"reason": "unexpected_url", "actual": v})

    return privacy.scrub(poll.until(cfg.bind_timeout_s, bound, "conversation_url"))


# -- plan wait and countdown cancel ------------------------------------------
def _after_card_turns(ctx: LocatorContext, card_id: str) -> Optional[List[Node]]:
    """Non-card turns after the card (Gemini's canned turn after plan_edit); None if the card is gone."""
    turns = _turns(ctx)
    idx = next((i for i, t in enumerate(turns) if t.id == card_id), None)
    if idx is None:
        return None
    return [t for t in turns[idx + 1:] if not _find_in(t, ctx, "plan_start")]


def _card_state(ctx: LocatorContext, turn_id: str) -> str:
    """progress | ok | canned (a new non-card turn is generating) | unverified."""
    turn = _turn_by_id(ctx, turn_id)
    starts = _find_in(turn, ctx, "plan_start") if turn is not None else []
    start_ok = len(starts) == 1 and starts[0].enabled
    stop_absent = _absent(ctx, "stop_response", "prompt_input")
    if not start_ok and stop_absent is False:
        return "progress"  # only stop_response with the card's start gone/disabled means research
    if start_ok and stop_absent is True:
        return "ok"
    if start_ok and stop_absent is False and _after_card_turns(ctx, turn_id):
        return "canned"
    return "unverified"


def _cancel_visible(ctx: LocatorContext, turn_id: str) -> bool:
    turn = _turn_by_id(ctx, turn_id)
    return turn is not None and bool(_find_in(turn, ctx, "plan_cancel_countdown"))


def _stop(tree, poll: _Poll, cfg: StepConfig, ctx: LocatorContext,
          seen: Optional[dict] = None) -> Optional[Tuple[bool, bool]]:
    """Invoke stop_response if present; (invoked, stopped) or None when there is none. `seen["stop_invoked"]` is
    set as soon as the Invoke went through (for a caller whose wait for the stop then fails)."""
    stop = _try(ctx, "stop_response")
    if not stop:
        return None
    if not _try_act(tree, stop[0], ("invoke",), "stop_response"):
        return False, False
    if seen is not None:
        seen["stop_invoked"] = True
    try:
        poll.until(cfg.stop_timeout_s, lambda c: _absent(c, "stop_response", "prompt_input") is True,
                   "stop_response_gone")
        return True, True
    except StepError as exc:
        if exc.code != "UI_TIMEOUT":
            raise
        return True, False


def _unreviewed(tree, poll: _Poll, cfg: StepConfig, ctx: LocatorContext, method: Optional[str]) -> None:
    details = {"cancel": method or "none", "stop_invoked": False, "stopped": False}
    try:
        res = _stop(tree, poll, cfg, ctx, details)
        if res is not None:
            details["stop_invoked"], details["stopped"] = res
    except (StepError, LocatorMiss) + BackendError as again:
        # the stop's own wait failed (a surface appeared, the backend failed): UNREVIEWED_START stays the code
        details["stop_error"] = again.code if isinstance(again, StepError) else type(again).__name__
    raise StepError("UNREVIEWED_START", details)


def _stop_on_failure(tree, poll: _Poll, cfg: StepConfig, exc: Exception) -> None:
    """Before a timeout, an unverified cancel or a LocatorMiss leaves the step: stop a
    running response (harmless if it was only Gemini's canned turn)."""
    if isinstance(exc, StepError) and exc.code == "UNEXPECTED_SURFACE":
        # the plan wait ends at once (fail closed), but never leaves its countdown running: best effort, cancel the
        # newest countdown and stop a running response in our own conversation, reading it without the surface check
        _stop_on_backend_error(tree, poll.unchecked(), cfg, exc)
        exc.details["stop_attempt"] = exc.stop_attempt
        return
    if isinstance(exc, StepError) and exc.code not in STOP_FIRST_CODES:
        return
    if isinstance(exc, BackendError):
        _stop_on_backend_error(tree, poll, cfg, exc)
        return
    target = exc.payload if isinstance(exc, LocatorMiss) else exc.details
    try:
        res = _stop(tree, poll, cfg, poll.snap())
    except (StepError, LocatorMiss) + BackendError as again:   # keep the original code; say the stop failed (X2-A-11)
        target["stop_error"] = again.code if isinstance(again, StepError) else type(again).__name__
        return
    if res is None:
        return
    target["stop_invoked"], target["stopped"] = res


def _stop_on_backend_error(tree, poll: _Poll, cfg: StepConfig, exc: Exception) -> None:
    """A backend failure (pattern missing, element gone, COM/OS error) in the middle of the plan wait: best effort,
    cancel the newest visible countdown, then stop a running response, so the step never leaves a countdown running.
    What was tried is recorded on the exception (`exc.stop_attempt`); the caller re-raises the original error."""
    attempt = {"cancel_invoked": False, "stop_invoked": False, "stopped": False, "error": None}
    try:
        ctx = poll.snap()
        turns = [t for t in _turns(ctx) if _find_in(t, ctx, "plan_cancel_countdown")]
        if turns:   # the newest countdown only: an older card's button is never the one running
            _cancel_all(tree, ctx, turns[-1:])
            attempt["cancel_invoked"] = True
        res = _stop(tree, poll, cfg, poll.snap())
        if res is not None:
            attempt["stop_invoked"], attempt["stopped"] = res
    except (StepError, LocatorMiss) + BackendError as again:  # the backend is still failing: report, keep the original
        attempt["error"] = type(again).__name__
    try:
        exc.stop_attempt = attempt
    except AttributeError:
        pass


def _cancel_all(tree, ctx: LocatorContext, turns: List[Node]) -> None:
    for turn in turns:
        for b in _find_in(turn, ctx, "plan_cancel_countdown"):
            _try_act(tree, b, ("invoke",), "plan_cancel_countdown")


def _start_live(ctx: LocatorContext, turn_id: str) -> bool:
    turn = _turn_by_id(ctx, turn_id)
    starts = _find_in(turn, ctx, "plan_start") if turn is not None else []
    return len(starts) == 1 and starts[0].enabled


def _watch(tree, poll: _Poll, cfg: StepConfig, ctx: LocatorContext, prev_cards: int,
           prev_ids: Optional[frozenset] = None, base_controls: Optional[int] = None):
    cards = _cards(ctx)
    if base_controls is not None:
        # after a reload recovery node ids changed: a new card is a start-holding turn at plan-control POSITION
        # >= base_controls (the plan-control turns before the send keep their places; a reloaded older card keeps
        # its controls, its start disabled)
        fresh = {t.id for t in _control_turns(ctx)[base_controls:]}
        new = [(t, s) for t, s in cards if t.id in fresh]
    elif prev_ids is None:
        new = cards[prev_cards:]
    else:   # the edit: a new card is one whose turn id was not a plan-control turn before (X2-A-1; never a count, an
        # older card may lose its start in the very snapshot the revised card renders)
        new = [(t, s) for t, s in cards if t.id not in prev_ids]
    if len(new) > 1:
        _cancel_all(tree, ctx, [t for t, _s in reversed(new)])
        after = poll.snap()
        if (_absent(after, "stop_response", "prompt_input") is False
                or not all(_start_live(after, t.id) for t, _s in new)):
            _unreviewed(tree, poll, cfg, after, "cancel_button")
        raise StepError("PLAN_CARD_COUNT_MISMATCH", {"expected": prev_cards + 1, "found": len(cards)})
    if new:
        turn, start = new[0]
        if start.enabled:
            return turn
        # first seen with its start disabled: the countdown fired (or the card was missed)
        cancel = _find_in(turn, ctx, "plan_cancel_countdown")
        method = ("cancel_button" if cancel and _try_act(tree, cancel[0], ("invoke",), "plan_cancel_countdown")
                  else None)
        _unreviewed(tree, poll, cfg, ctx, method)
    turns = _turns(ctx)
    stop_absent = _absent(ctx, "stop_response", "prompt_input")
    stop_running = stop_absent is False
    if stop_running and len(cards) < prev_cards:
        _unreviewed(tree, poll, cfg, ctx, None)  # an earlier card lost its start while a response runs
    if not turns:
        return None
    last = turns[-1]
    if _find_in(last, ctx, "plan_start"):
        return None
    if _find_in(last, ctx, "plan_cancel_countdown"):
        # a countdown card whose start button we cannot recognise: stop it, then report the drift
        _cancel_all(tree, ctx, [last])
        _raise_turn_miss(ctx, last, "plan_start")
    if stop_running and (_find_in(last, ctx, "plan_edit") or _find_in(last, ctx, "plan_retry_without_dr")):
        _unreviewed(tree, poll, cfg, ctx, None)  # the newest card has no start left and a response runs
    if stop_absent is not True:
        return None   # still being written: a plan may quote a phrase, and ending here would leave its countdown running
    text = _turn_text(last)
    if _phrase_hit(text, ctx.locs.get("safety_phrases")):
        raise StepError("SAFETY_BLOCKED", {})
    if _phrase_hit(text, ctx.locs.get("error_phrases")):
        raise StepError("GEMINI_ERROR_RESPONSE", {})
    return None


def _verify(tree, poll: _Poll, cfg: StepConfig, turn_id: str, method: str,
            research: bool = False) -> Tuple[bool, LocatorContext]:
    """Every snapshot for cancel_verify_s: start enabled, no stop_response; at the end no 취소. `research` (a
    reloaded card): a research status, thought title or done phrase after the card is progress too."""
    ok = True
    deadline = cfg.clock() + cfg.cancel_verify_s
    while True:
        c = poll.snap()
        state = _card_state(c, turn_id)
        if state == "progress" or (research and _research_seen(c)):
            _unreviewed(tree, poll, cfg, c, method)
        if research and _cancel_visible(c, turn_id):
            return False, c   # a countdown rendered after all: the caller cancels it at once (the first stop)
        if state != "ok":
            ok = False
        if cfg.clock() >= deadline:
            return ok and not _cancel_visible(c, turn_id), c
        cfg.sleep(poll.interval())


def _wait_canned(tree, poll: _Poll, cfg: StepConfig, turn_id: str, method: str) -> bool:
    """After plan_edit: wait (turn_timeout_s) for the canned turn to finish. True only when it was seen finished (a
    non-card turn after the card, stop_response absent with its positive anchor); False on timeout, and the edit
    fallback then does not count as a stop (X2-A-2: without the canned turn nothing shows the edit took effect)."""
    deadline = cfg.clock() + cfg.turn_timeout_s
    while True:
        c = poll.snap()
        if _card_state(c, turn_id) == "progress":
            _unreviewed(tree, poll, cfg, c, method)
        if _after_card_turns(c, turn_id) and _absent(c, "stop_response", "prompt_input") is True:
            return True
        if cfg.clock() >= deadline:
            return False
        cfg.sleep(poll.interval())


def _reply_unrendered(ctx: LocatorContext) -> bool:
    """The hidden window did not render the reply (live 2026-12-02/03): there is no model-response turn after the
    newest user-query turn (our prompt/feedback), or the newest one is empty (no allowed descendant with a name)."""
    prefix = _prefix(ctx.locs)
    after: List[Node] = []
    for n, anc in ctx.doc.walk():
        aid = n.automation_id or ""
        if aid.startswith(USER_QUERY_PREFIX) and not any((a.automation_id or "").startswith(USER_QUERY_PREFIX)
                                                         for a in anc):
            after = []
        elif aid.startswith(prefix) and not any((a.automation_id or "").startswith(prefix) for a in anc):
            after.append(n)
    if not after:
        return True
    newest = after[-1]
    return not any(n.id != newest.id and n.id in ctx.allowed and _norm(n.name) for n, _ in newest.walk())


def recovery_budget_s(cfg: StepConfig) -> float:
    """Worst-case wall time of one recovery: the sidebar opened for the return link (by the caller and once more by
    recover_conversation), two menu waits, the reload and the re-bind, the return link retry, the countdown watch (and
    its final read)."""
    return 4 * cfg.ui_timeout_s + 2 * cfg.bind_timeout_s + RETURN_LINK_WAIT_S + 2 * cfg.cancel_verify_s


def _research_seen(ctx: LocatorContext) -> bool:
    sigs = _signals(ctx)
    return bool(sigs.statuses or sigs.titles or sigs.done)


def _plan(tree, poll: _Poll, cfg: StepConfig, prev_cards: int, prev_ids: Optional[frozenset] = None) -> dict:
    def timeout(c):
        turns = _turns(c)
        last = turns[-1] if turns else None
        if last is not None and not _find_in(last, c, "plan_start") and (
                _find_in(last, c, "plan_edit") or _find_in(last, c, "plan_retry_without_dr")):
            _raise_turn_miss(c, last, "plan_start")
        raise StepError("PLAN_TIMEOUT", dict({"waited_s": round(cfg.card_timeout_s, 1), "cards": len(_cards(c))},
                                             **rec()))

    holder = {}
    start = cfg.clock()
    deadline = start + cfg.card_timeout_s
    recoveries: list = []
    base = len(prev_ids) if prev_ids is not None else prev_cards   # plan-control turns before the send

    def rec() -> dict:
        return {"recoveries": list(recoveries)} if recoveries else {}

    def maybe_recover(c) -> None:
        """Spec 11-8 (G4 fix 7): at most one reload recovery per card wait, only when the reply was not rendered
        for render_stall_s, Gemini is not writing (stop_response absent with its anchor), the return link is
        visible (a closed sidebar is opened for it once per card wait) and the recovery fits inside the card wait."""
        now = cfg.clock()

        def stalled(ctx) -> bool:
            return _absent(ctx, "stop_response", "prompt_input") is True and _reply_unrendered(ctx)

        if (recoveries or now - start < cfg.render_stall_s or deadline - now < recovery_budget_s(cfg)
                or not stalled(c)):
            return
        opened = False
        if not _return_link_visible(c, poll.url):
            if holder.get("sidebar_tried"):
                return
            holder["sidebar_tried"] = True
            opened = _open_sidebar_for_link(tree, c, cfg, poll.url, stalled)   # ends at once when the reply renders
            if not opened:
                return
            now = cfg.clock()
        try:
            recover_once(now)
        finally:
            if opened:
                _close_sidebar(tree, poll.locs, poll.url)

    def recover_once(now: float) -> None:
        entry = {"at": round(now - start, 1), "why": "reply_not_rendered", "ok": False}
        recoveries.append(entry)
        # after ANY attempt the page may have been reloaded (also by a recovery that then returned False, also with
        # the same document id): node ids may have changed, so new cards are found by position from now on
        holder["position"] = True
        entry["ok"] = bool(recover_conversation(tree, poll.locs, cfg, poll.url))   # MISMATCH/SURFACE propagate
        if entry["ok"]:
            poll.doc_id = bind_conversation(tree, poll.url).id   # re-bound document
            holder["recovered"] = True   # a reload proven: a countdown-less card may be accepted as "reloaded"
            return
        # failed (no second recovery): keep waiting on the job's document if it is still (or again) there; if
        # the reload left another page, the next poll fails closed (CONVERSATION_MISMATCH)
        try:
            poll.doc_id = bind_conversation(tree, poll.url).id
        except (StepError,) + BackendError:
            return

    def watch(c):
        if holder.get("position"):
            turn = _watch(tree, poll, cfg, c, prev_cards, None, base)
        else:
            turn = _watch(tree, poll, cfg, c, prev_cards, prev_ids)
        if turn is not None:
            holder["ctx"] = c
            return turn
        maybe_recover(c)
        return None

    try:
        turn = poll.until(cfg.card_timeout_s, watch, "plan_card", timeout)
    except StepError as exc:
        if recoveries and "recoveries" not in exc.details:
            exc.details["recoveries"] = privacy.scrub(list(recoveries))
        raise
    last = holder["ctx"]
    method = None
    ok = False
    errors: list = []
    if holder.get("recovered") and not _find_in(turn, last, "plan_cancel_countdown"):
        # a card first seen after the reload with an enabled start and no countdown (measured: a reloaded card has
        # none): nothing to cancel. Verify it; never the plan_edit stop (it would post a canned turn)
        method = "reloaded"
        ok, last = _verify(tree, poll, cfg, turn.id, method, research=True)
        if not ok and not _cancel_visible(last, turn.id):
            raise StepError("COUNTDOWN_NOT_CANCELLED", dict({"cancel": method, "act_errors": errors}, **rec()))
        if not ok:
            method = None   # a countdown rendered late: the normal stops below
    if not ok:
        # first stop: the countdown cancel, the moment the card is seen
        card = _turn_by_id(last, turn.id)
        cancel = _find_in(card, last, "plan_cancel_countdown") if card is not None else []
        if cancel and _try_act(tree, cancel[0], ("invoke",), "plan_cancel_countdown", errors):
            method = "cancel_button"
            ok, last = _verify(tree, poll, cfg, turn.id, method)
    if not ok:
        # second stop: plan_edit (no/failed cancel, or the cancel had no effect)
        card = _turn_by_id(last, turn.id)
        edit = _find_in(card, last, "plan_edit") if card is not None else []
        if edit and _try_act(tree, edit[0], ("invoke",), "plan_edit", errors):
            method = "edit_fallback"
            canned = _wait_canned(tree, poll, cfg, turn.id, method)
            ok, last = _verify(tree, poll, cfg, turn.id, method)
            ok = ok and canned
        elif method is None:
            _verify(tree, poll, cfg, turn.id, "none")  # nothing could stop it: still watch for progress
    if not ok:
        raise StepError("COUNTDOWN_NOT_CANCELLED", dict({"cancel": method or "none", "act_errors": errors}, **rec()))
    card = _turn_by_id(last, turn.id)
    result = privacy.scrub(dict({"cancel": method, "cards": len(_control_turns(last))}, **rec()))
    result["plan_text"] = extract_plan_text(card, last.allowed)  # scrubbed line by line
    return result


def wait_plan_and_cancel(tree, locs: dict, cfg: StepConfig, url: str, prev_cards: int,
                         prev_ids: Optional[frozenset] = None) -> dict:
    """`prev_ids` (the edit): ids of the plan-control turns before the feedback; a new card is a start-holding turn
    not among them. Without it (the plan step) new cards are those past the first `prev_cards` start-holding turns.
    It runs right after the prompt/feedback was sent, so the bind is by identity only: the surface check happens in
    the polls inside the stop handler (on UNEXPECTED_SURFACE the countdown is cancelled first)."""
    doc = bind_conversation(tree, url)
    poll = _Poll(tree, locs, cfg, doc.id, url)
    try:
        return _plan(tree, poll, cfg, prev_cards, prev_ids)
    except (StepError, LocatorMiss) + BackendError as exc:
        _stop_on_failure(tree, poll, cfg, exc)
        raise


def probe_conversation(tree, locs: dict, cfg: StepConfig, url: str) -> dict:
    """Read-only look at the bound conversation (never acts): {"start_enabled": any plan card has an enabled
    `plan_start` (fail closed: an older card still startable counts), "plan_cards": number of plan-control turns
    (turns holding any plan control, also a startless one; the same count as plan/edit `cards`),
    "research_started": a research signal after the newest plan-control turn (a research status, a thought title or
    the done phrase; deliberately not stop_response alone, which a canned turn or a generating plan shows too, nor a
    report control, which an EARLIER research's panel would supply), "url": the document's URL}.
    The start button's enabled state after its Invoke is unmeasured live, so `start_enabled` alone never says
    whether a research runs (X2-C-1)."""
    doc = bind_conversation(tree, url, locs)
    ctx = _Poll(tree, locs, cfg, doc.id, url).snap()
    resolve("prompt_input", ctx)   # positive anchor (spec 20-6, X2-A-4): without it "no start" proves nothing
    cards = _cards(ctx)
    sigs = _signals(ctx)
    return {"start_enabled": any(start.enabled for _turn, start in cards), "plan_cards": len(_control_turns(ctx)),
            "research_started": bool(sigs.statuses or sigs.titles or sigs.done),
            "url": privacy.scrub(ctx.doc.value)}


def edit_plan(tree, locs: dict, cfg: StepConfig, url: str, feedback: str,
              prev_cancel: Optional[str] = None) -> dict:
    """`prev_cancel` = the `cancel` field of the previous plan result. Only after an
    "edit_fallback" result (plan_edit already invoked, canned turn present) is
    plan_edit not invoked again."""
    doc = bind_conversation(tree, url, locs)
    poll = _Poll(tree, locs, cfg, doc.id, url)
    acted = False   # stop-first only once this step acted itself (plan_edit or the feedback): never another response
    try:
        ctx = poll.snap()
        resolve("prompt_input", ctx)   # positive anchor for the stop_response absence read by _signals
        controls = _control_turns(ctx)
        sigs = _signals(ctx)
        if sigs.started or (controls and _user_query_after(ctx, controls[-1])):
            # a research runs or ran (or a user turn was posted after the card): never reopen it for edit (C-3)
            raise StepError("ALREADY_STARTED", {"signal": sigs.started or "user_query_after_card",
                                                "last_status": sigs.text})
        cards = _cards(ctx)
        if not cards or not controls:
            raise StepError("NO_PLAN_CARD", {})
        # the newest plan-control turn only, and only with an enabled plan_start (X2-A-5; never an older card)
        edit = resolve("plan_edit", ctx)
        turn = locators.plan_card_root(ctx, "plan_edit")
        prev_ids = frozenset(t.id for t in controls)
        before = _after_card_turns(ctx, turn.id) or []
        need = len(before) + 1
        if prev_cancel == "edit_fallback" and before:
            need = len(before)  # the canned turn of the edit fallback is already there
        else:
            acted = True   # set before the Invoke: a backend error cannot prove it did not land
            _act(tree, edit[0], ("invoke",), "plan_edit")
        poll.until(cfg.turn_timeout_s,
                   lambda c: len(_after_card_turns(c, turn.id) or []) >= need
                   and _absent(c, "stop_response", "prompt_input") is True,
                   "canned_turn")
        enter_prompt(tree, locs, cfg, doc, feedback)
        ctx = poll.snap()
        acted = True
        _send(tree, ctx)
    except (StepError, LocatorMiss) + BackendError as exc:
        if acted:
            _stop_on_failure(tree, poll, cfg, exc)
        raise
    return wait_plan_and_cancel(tree, locs, cfg, url, len(cards), prev_ids)


# -- approve and the research wait (spec 11-9/10/12, 21.3, 23) ----------------
@dataclass
class ApproveResult:
    started: bool
    signal: str          # stop_response | research_status | report_done
    cards: int           # plan-control turns (outermost plan-card turns holding any plan control, also a startless
                         # one) in the conversation; the invoked one is the newest. Same count as plan/edit `cards`
    waited_s: float      # from the Invoke to the progress signal
    last_status: str = ""


@dataclass
class WaitResult:
    complete: bool
    longest_no_change_s: float
    recoveries: list     # [{"at", "why", "no_change_s", "ok"(, "error")}]
    last_status: str
    waited_s: float = 0.0


@dataclass
class _Signals:
    sig: tuple
    stop_absent: Optional[bool]   # True/False only with the prompt_input anchor (see _absent)
    statuses: List[str]
    titles: List[str]
    done: bool
    controls: bool
    error: bool
    text: str                     # progress text (status - thought title), scrubbed

    @property
    def started(self) -> Optional[str]:
        if self.stop_absent is False:
            return "stop_response"
        if self.statuses or self.titles:
            return "research_status"
        if self.done or self.controls:
            return "report_done"
        return None

    @property
    def complete(self) -> bool:
        return self.stop_absent is True and self.done and self.controls


def _is_chat_marker(name: str) -> bool:
    key = _fold(name)
    return any(key.startswith(_fold(m)) for m in report_md.CHAT_TITLES + report_md.CHAT_TURN_MARKERS)


def _signals(ctx: LocatorContext) -> _Signals:
    """Progress and completion signals of one snapshot (reads only; names of allowed nodes only)."""
    lc = ctx.locs["locators"]
    # boundary: the newest turn holding any plan control (a card, also one without a start); plan-control turns
    # themselves never contribute (their plan headings are not thought titles)
    turns = _turns(ctx)
    control_turns = _control_turns(ctx)
    plan_turns = {t.id for t in control_turns}
    card = control_turns[-1] if control_turns else None
    panel_nodes = [n for root in locators._scope_roots("report_panel", ctx, None) for n, _ in root.walk()]
    panel = {n.id for n in panel_nodes}
    statuses, titles = [], []
    seen_card = card is None
    for n, anc in ctx.doc.walk():
        if n.id in plan_turns or any(a.id in plan_turns for a in anc):
            seen_card = seen_card or (card is not None and (n.id == card.id or any(a.id == card.id for a in anc)))
            continue
        if not seen_card or n.id not in ctx.allowed or n.id in panel:
            continue
        name = _norm(n.name)
        if not name:
            continue
        if locators._matches(n, lc["research_status"]):
            statuses.append(name)
        elif card is not None and locators._matches(n, lc["research_thought_title"]) and not _is_chat_marker(name):
            titles.append(name)
    allowed = [n for n, _ in ctx.doc.walk() if n.id in ctx.allowed]
    sig = (len(allowed), tuple(statuses), tuple(titles), sum(len(_norm(n.name)) for n in allowed))
    last = turns[-1] if turns else None
    after = last is not None and (card is None or last.id != card.id) and not _find_in(last, ctx, "plan_start")
    done = after and any(n.id in ctx.allowed and locators._matches(n, lc["report_done_phrase"])
                         for n, _ in last.walk())
    error = after and _phrase_hit(_turn_text(last), ctx.locs.get("error_phrases"))
    # = resolve() of the report_panel-scoped (optional) controls, with the panel found once
    controls = any(locators._matches(n, lc[k]) for n in panel_nodes for k in locators.REPORT_CONTROLS)
    parts = [privacy.scrub(x) for x in (statuses[-1] if statuses else "", titles[-1] if titles else "") if x]
    text = " - ".join(parts)
    return _Signals(sig, _absent(ctx, "stop_response", "prompt_input"), statuses, titles, bool(done), controls,
                    bool(error), text)


class _BoundReader:
    """Snapshots of the single document whose URL equals `url`, re-bound on every read (so another
    conversation is never read); fails closed with UNEXPECTED_SURFACE when the privacy allow-list is invalid or
    empty. BackendErrors are retried up to cfg.backend_retries consecutive times."""

    def __init__(self, tree, locs: dict, cfg: StepConfig, url: str, poll_s: Optional[float] = None):
        self.tree, self.locs, self.cfg, self.url = tree, locs, cfg, url
        self.poll_s = cfg.research_poll_s if poll_s is None else poll_s
        self.last_s = 0.0

    def _read(self) -> LocatorContext:
        all_docs = self.tree.documents()
        _check_surfaces(all_docs, self.locs)   # X2-A-8: in the research wait this ends the wait (collect later)
        docs = [d for d in all_docs if d.value == self.url]
        if len(docs) != 1:
            raise StepError("CONVERSATION_MISMATCH", {"reason": "not_bound", "expected": self.url, "found": len(docs),
                                                      "actual": [d.value for d in _conversation_docs(all_docs)]})
        doc = self.tree.snapshot(docs[0].id)
        if doc.value != self.url:
            raise StepError("CONVERSATION_MISMATCH", {"reason": "url_changed", "expected": self.url,
                                                      "actual": doc.value})
        ok, reason = privacy.region_check(doc)
        allowed = privacy.allowed_ids(doc) if ok else set()
        if not ok or not allowed:
            raise StepError("UNEXPECTED_SURFACE", {"reason": reason if not ok else "empty_allowed"})
        return LocatorContext(self.tree, doc, self.locs, allowed)

    def interval(self) -> float:
        return max(self.poll_s, 2.0 * self.last_s)

    def snap(self, deadline: Optional[float] = None) -> LocatorContext:
        fails = 0
        while True:
            t0 = self.cfg.clock()
            try:
                ctx = self._read()
                self.last_s = max(0.0, self.cfg.clock() - t0)
                return ctx
            except BackendError:
                fails += 1
                if fails > self.cfg.backend_retries:
                    raise
                delay = self.interval()
                if deadline is not None:
                    rem = deadline - self.cfg.clock()
                    if rem <= 0:
                        continue
                    delay = min(delay, rem)
                self.cfg.sleep(delay)


def approve(tree, locs: dict, cfg: StepConfig, url: str, expect_cards: Optional[int] = None,
            before_invoke: Optional[Callable[[], None]] = None) -> ApproveResult:
    """Start the research of the reviewed plan: one Invoke of the newest enabled plan_start (rules in the module
    doc). `expect_cards` = the number of plan-control turns at the end of the plan/edit step; `before_invoke`
    runs right before the Invoke (the driver prints the relay confirm line there)."""
    reader = _BoundReader(tree, locs, cfg, url, poll_s=cfg.poll_min_s)
    ctx = reader.snap()
    resolve("prompt_input", ctx)   # positive anchor: without it a missing stop_response proves nothing
    sigs = _signals(ctx)
    if sigs.started:
        raise StepError("ALREADY_STARTED", {"signal": sigs.started, "last_status": sigs.text})
    turns = _turns(ctx)
    controls = _control_turns(ctx)
    if not controls:
        raise StepError("NO_PLAN_CARD", {})
    if _user_query_after(ctx, controls[-1]):
        # a user turn after the newest card is what a research start posts: fail closed, never reopen (C-3)
        raise StepError("ALREADY_STARTED", {"signal": "user_query_after_card", "last_status": sigs.text})
    if turns[-1].id != controls[-1].id:
        # a turn follows the card but no research signal does (the edit fallback's canned turn, an error turn):
        # nothing started; invoking the card's start through that turn is unmeasured live, so never (X2-C-3)
        raise StepError("PLAN_CARD_STALE", {"reason": "turn_after_card", "cards": len(controls)})
    cards = _cards(ctx)
    if not cards or controls[-1].id != cards[-1][0].id or not cards[-1][1].enabled:
        raise StepError("PLAN_CARD_STALE", {"reason": "newest_card_not_startable", "cards": len(controls)})
    turn, start = cards[-1]
    if expect_cards is not None and len(controls) != expect_cards:
        raise StepError("PLAN_CARD_STALE", {"reason": "card_count", "expected": expect_cards, "found": len(controls)})
    if _find_in(turn, ctx, "plan_cancel_countdown"):
        raise StepError("PLAN_CARD_STALE", {"reason": "countdown_running", "cards": len(controls)})
    if before_invoke is not None:
        before_invoke()
    _act(tree, start, ("invoke",), "plan_start")   # the only Invoke: never repeated, whatever follows
    t0 = cfg.clock()
    deadline = t0 + cfg.approve_verify_s
    while True:
        rem = deadline - cfg.clock()
        if rem <= 0:
            raise StepError("RESEARCH_NOT_STARTED", {"waited_s": round(cfg.approve_verify_s, 1)})
        cfg.sleep(min(reader.interval(), rem))
        c = reader.snap(deadline=deadline)
        sigs = _signals(c)
        if sigs.started:
            return ApproveResult(True, sigs.started, len(controls), round(cfg.clock() - t0, 1), sigs.text)
        if sigs.error and sigs.stop_absent is True:
            raise StepError("GEMINI_ERROR_RESPONSE", {})
        if cfg.clock() >= deadline:
            raise StepError("RESEARCH_NOT_STARTED", {"waited_s": round(cfg.approve_verify_s, 1)})


def _return_links(doc: Node, url: str) -> List[Node]:
    """Enabled Hyperlinks with the Invoke pattern inside a navigation landmark (the sidebar), not offscreen (nor any
    ancestor), whose URL equals the job URL exactly. Matched by URL value only; their names are never read."""
    out = []
    for n, anc in doc.walk():
        if n.ct != "Hyperlink" or not n.enabled or n.offscreen or any(a.offscreen for a in anc):
            continue
        if "invoke" not in n.patterns:   # _recover invokes it: a link it cannot invoke is no way back (X2-C-10)
            continue
        target = n.value or str((n.aria or {}).get("href") or "")
        if target == url and any((a.role or "").strip().lower() == "navigation" for a in anc):
            out.append(n)
    return out


def _return_link_visible(ctx: LocatorContext, url: str) -> bool:
    return bool(_return_links(ctx.doc, url))


def _open_sidebar_for_link(tree, ctx: LocatorContext, cfg: StepConfig, url: str,
                           still: Optional[Callable[[LocatorContext], bool]] = None) -> bool:
    """The return link is not visible in `ctx`: if the sidebar is closed (`sidebar_open` resolves), expand it once and
    look for the link for ui_timeout_s (by URL value only; the listed names are never read). True = the link is
    visible now and the sidebar is left open: the caller closes it again after its recovery. False = no such button,
    or no link: the sidebar is collapsed again (best effort). `still(ctx)` False ends the look (the plan wait: a card
    that renders meanwhile must be cancelled at once). Raises CONVERSATION_MISMATCH / UNEXPECTED_SURFACE."""
    side = _try(ctx, "sidebar_open")
    if not side:
        return False

    def look():
        try:
            doc = tree.snapshot(bind_conversation(tree, url, ctx.locs).id)
        except BackendError:
            return None
        if doc.value != url:
            raise StepError("CONVERSATION_MISMATCH", {"reason": "url_changed", "expected": url, "actual": doc.value})
        if still is not None and not still(LocatorContext(tree, doc, ctx.locs, privacy.allowed_ids(doc))):
            return "ended"
        return "visible" if _return_links(doc, url) else None

    found = False
    try:
        if _try_act(tree, side[0], SIDEBAR_OPEN_PREFS, "sidebar_open"):
            found = _wait_for(cfg, cfg.ui_timeout_s, look) == "visible"
        return found
    finally:
        if not found:
            _close_sidebar(tree, ctx.locs, url)


def _left(tree, url: str) -> dict:
    """After a failed recovery: {"left_conversation": True} when no document shows the job's conversation any more (the
    app stays on a new chat, and no step navigates back)."""
    try:
        return {} if any(d.value == url for d in tree.documents()) else {"left_conversation": True}
    except BackendError:
        return {}


def wait_research(tree, locs: dict, cfg: StepConfig, url: str,
                  on_progress: Optional[Callable[[str], None]] = None,
                  recover: Optional[Callable[[str], bool]] = None) -> WaitResult:
    """Wait for the research of the bound conversation to complete (rules in the module doc). Never acts itself,
    except opening a closed sidebar once at the recovery decision (and closing it again); `recover(url)` (spec 11-12)
    is the only thing that may refresh, called at most once."""
    reader = _BoundReader(tree, locs, cfg, url)
    start = cfg.clock()
    deadline = start + cfg.max_wait_s
    last_sig, last_change, longest = None, start, 0.0
    last_text, done_since, recovered = "", None, False
    recoveries: list = []

    def info(**extra) -> dict:
        return dict(extra, longest_no_change_s=round(longest, 1), recoveries=list(recoveries),
                    last_status=last_text, waited_s=round(cfg.clock() - start, 1))

    try:
        while True:
            ctx = reader.snap(deadline=deadline)
            resolve("prompt_input", ctx)   # positive anchor: label drift fails fast (UI_LOCATOR_MISS)
            now = cfg.clock()
            sigs = _signals(ctx)
            changed = sigs.sig != last_sig
            if last_sig is not None:
                longest = max(longest, now - last_change)
            if changed:
                last_sig, last_change = sigs.sig, now
            if sigs.text and sigs.text != last_text:
                last_text = sigs.text
                if on_progress is not None:
                    on_progress("[%ds] Progress: %s" % (int(now - start), sigs.text))
            if sigs.error and sigs.stop_absent is True and not sigs.done:   # a finished report may quote a phrase
                raise StepError("GEMINI_ERROR_RESPONSE", info())
            if sigs.complete:
                if done_since is None or changed:
                    done_since = now
                if now - done_since >= cfg.complete_hold_s:
                    return WaitResult(True, round(longest, 1), recoveries, last_text, round(now - start, 1))
            else:
                done_since = None
            if now >= deadline:
                raise StepError("RESEARCH_TIMEOUT", info(max_wait_s=round(cfg.max_wait_s, 1)))
            if now - last_change >= cfg.stall_s:
                if recovered:
                    raise StepError("RESEARCH_STALLED", info(reason="no_change_after_recovery"))
                if recover is None:
                    raise StepError("RECOVERY_UNAVAILABLE", info(reason="no_recover"))
                opened = not _return_link_visible(ctx, url)
                if opened and not _open_sidebar_for_link(tree, ctx, cfg, url):
                    raise StepError("RECOVERY_UNAVAILABLE", info(reason="return_link_not_visible"))
                recovered = True
                entry = {"at": round(now - start, 1), "why": "no_change", "no_change_s": round(now - last_change, 1),
                         "ok": False}
                recoveries.append(entry)
                try:
                    entry["ok"] = bool(recover(url))
                except BackendError as exc:
                    entry["error"] = type(exc).__name__
                except StepError as exc:   # CONVERSATION_MISMATCH after the reload: recorded, then re-raised
                    entry["error"] = exc.code
                    exc.details.update(_left(tree, url))
                    raise
                finally:
                    if opened:
                        _close_sidebar(tree, locs, url)
                if not entry["ok"]:
                    raise StepError("RESEARCH_STALLED", info(reason="recovery_failed", **_left(tree, url)))
                last_sig, last_change = None, cfg.clock()
            rem = deadline - cfg.clock()
            if rem <= 0:
                raise StepError("RESEARCH_TIMEOUT", info(max_wait_s=round(cfg.max_wait_s, 1)))
            cfg.sleep(min(reader.interval(), rem))
    except Exception as exc:
        # every error leaving the wait carries its bookkeeping (spec 11-12: every recovery is recorded), also one
        # the recovery raised after it acted (X2-C-7): a StepError in its details (its own keys win), every error
        # (LocatorMiss, a BackendError after the retries, ...) in `wait_info`
        done = privacy.scrub(info())
        if isinstance(exc, StepError):
            exc.details = privacy.scrub(dict(done, **exc.details))
        try:
            exc.wait_info = done
        except AttributeError:
            pass
        raise


# -- recovery (spec 11-12, 20-9, 21.3) and extraction (spec 11-10, 23.3) --------
RETURN_LINK_WAIT_S = 15.0   # the sidebar's recent list loads lazily after a reload (spec 20-9)


def _wait_for(cfg: StepConfig, timeout_s: float, fn):
    """fn() until it is truthy (its value), or None after timeout_s. Interval = max(poll_min_s, 2 x the last read)."""
    deadline = cfg.clock() + timeout_s
    while True:
        t0 = cfg.clock()
        r = fn()
        if r:
            return r
        now = cfg.clock()
        if now >= deadline:
            return None
        cfg.sleep(max(cfg.poll_min_s, 2.0 * (now - t0)))


def _conversation_snapshot(tree) -> Optional[Node]:
    """A snapshot of THE conversation document (fresh chat or /app/<id>); None while there is not exactly one.
    WARNING: the whole document (sidebar included): never serialize or log it."""
    docs = _conversation_docs(tree.documents())
    if len(docs) != 1:
        return None
    return tree.snapshot(docs[0].id)


def _menu_ctx(tree, locs: dict) -> LocatorContext:
    # the app menu locators use the top_bar / popup scopes only: no conversation document is read through it
    return LocatorContext(tree, Node(id="-", ct="Document"), locs, set())


def recover_conversation(tree, locs: dict, cfg: StepConfig, url: str) -> bool:
    """Spec 11-12: app menu `보기 -> 새로고침`, the document becomes exactly the fresh-chat URL, the sidebar is
    opened if closed, the return link (an enabled, invokable, on-screen Hyperlink inside a navigation landmark whose URL
    VALUE equals `url` exactly; names never read) is retried for RETURN_LINK_WAIT_S and invoked, the document must re-bind
    to exactly `url`, a running plan countdown seen right after the re-entry is cancelled at once (spec 20-8), and
    the sidebar is closed again if this opened it. The countdown check watches the re-bound document for
    cancel_verify_s (a countdown that renders late is cancelled too) and fails (False) when a `취소` is still there.
    A failed recovery closes the app menu it opened (best effort).

    Nothing is refreshed unless the return link is visible in the bound document now (spec 21.3); a closed sidebar is
    opened for that check first, and closed again at the end. Returns False
    when a step of the sequence cannot be done (menu or link missing, a backend error, the reload never shows the
    fresh chat, a countdown that cannot be cancelled); raises CONVERSATION_MISMATCH when the re-entry lands on any
    other URL or never re-binds, and UNEXPECTED_SURFACE when a document outside `surfaces_allowed` shows up. Callers:
    wait_research (at most once, after stall_s) and the plan/edit card wait (at most once, reply not rendered)."""
    try:
        return _recover(tree, locs, cfg, url)
    except StepError as exc:
        if exc.code in ("CONVERSATION_MISMATCH", "UNEXPECTED_SURFACE"):
            raise
        return False
    except (LocatorMiss,) + BackendError:
        return False


def _recover(tree, locs: dict, cfg: StepConfig, url: str) -> bool:
    doc = bind_conversation(tree, url, locs)
    now = tree.snapshot(doc.id)
    if now.value != url:
        return False
    opened = not _return_links(now, url)
    if opened and not _open_sidebar_for_link(tree, LocatorContext(tree, now, locs, privacy.allowed_ids(now)), cfg, url):
        return False   # never reload without a way back
    try:
        return _reload_and_return(tree, locs, cfg, url)
    finally:
        if opened:
            _close_sidebar(tree, locs, url)


def _reload_and_return(tree, locs: dict, cfg: StepConfig, url: str) -> bool:
    """The reload itself; only _recover calls it, right after it saw the return link."""
    _act(tree, resolve("app_menu", _menu_ctx(tree, locs))[0], ("invoke", "expand"), "app_menu")
    view = _wait_for(cfg, cfg.ui_timeout_s, lambda: _try(_menu_ctx(tree, locs), "app_menu_view"))
    if not view:
        _close_app_menu(tree, locs)
        return False
    _act(tree, view[0], ("expand", "invoke", "default_action"), "app_menu_view")
    reload_ = _wait_for(cfg, cfg.ui_timeout_s, lambda: _try(_menu_ctx(tree, locs), "app_menu_reload"))
    if not reload_:
        _close_app_menu(tree, locs)
        return False
    # from here on a failed read or act is "not yet" (the page and its elements are being replaced): giving up now would
    # leave the app on the new-chat page
    _try_act(tree, reload_[0], ("invoke", "default_action"), "app_menu_reload")

    def page():
        try:
            return _conversation_snapshot(tree)
        except BackendError:
            return None

    def fresh():
        snap = page()
        return snap if snap is not None and snap.value == FRESH_URL else None

    if _wait_for(cfg, cfg.bind_timeout_s, fresh) is None:
        return False
    opened = tried = False

    def go_back():
        nonlocal opened, tried
        snap = page()
        if snap is None:
            return False
        if snap.value != FRESH_URL:
            return tried   # an Invoke that reported an error did land: `rebound` checks where it went
        found = _return_links(snap, url)
        if found:
            tried = True
            return _try_act(tree, found[0], ("invoke",), "return_link")
        if not opened:   # the toggle may render later than the fresh page itself
            side = _try(LocatorContext(tree, snap, locs, privacy.allowed_ids(snap)), "sidebar_open")
            opened = bool(side) and _try_act(tree, side[0], SIDEBAR_OPEN_PREFS, "sidebar_open")
        return False

    if not _wait_for(cfg, RETURN_LINK_WAIT_S, go_back):
        if opened:
            _close_sidebar(tree, locs)
        return False

    def rebound():
        snap = page()
        if snap is None or snap.value == FRESH_URL:
            return None
        if snap.value != url:
            raise StepError("CONVERSATION_MISMATCH", {"reason": "reentry", "expected": url, "actual": snap.value})
        return snap

    back = _wait_for(cfg, cfg.bind_timeout_s, rebound)
    if back is None:
        raise StepError("CONVERSATION_MISMATCH", {"reason": "not_rebound", "expected": url, "actual": FRESH_URL})
    try:
        cancelled = _countdowns_cancelled(tree, locs, cfg, back, url)
    except StepError as exc:
        if exc.code != "UNEXPECTED_SURFACE":
            raise
        # a surface after the re-entry ends the recovery, but never with a countdown left running: best effort,
        # cancel the newest one (reading our own conversation without the surface check), put the sidebar back
        exc.details["countdown_attempt"] = _cancel_newest_countdown(
            _Poll(tree, locs, cfg, back.id, url, surfaces=False), tree)
        if opened:
            _close_sidebar(tree, locs, url)
        raise
    if not cancelled:
        return False
    if opened:
        _close_sidebar(tree, locs, url)
    return True


def _running_countdown(ctx: LocatorContext) -> Optional[Tuple[str, Node]]:
    """(turn id, its 취소) of the plan countdown that runs now: the newest plan-control turn, its single plan_start
    enabled, with no user turn after it. Titles, statuses, report panels (an earlier research's) and a visible
    stop_response say nothing about this card (measured 2026-12-03: a running research's card has its start disabled and
    the page holds no 취소). Any other 취소 may belong to the running research and is never clicked."""
    controls = _control_turns(ctx)
    if not controls:
        return None
    card = controls[-1]
    starts, cancel = _find_in(card, ctx, "plan_start"), _find_in(card, ctx, "plan_cancel_countdown")
    if not cancel or len(starts) != 1 or not starts[0].enabled:
        return None
    if _user_query_after(ctx, card):
        return None
    return card.id, cancel[0]


def _cancel_newest_countdown(poll: _Poll, tree) -> dict:
    """Best effort: invoke the newest visible countdown cancel (never stop_response: after a re-entry a running
    response is the research itself). -> {"cancel_invoked", "error"}; never raises."""
    attempt = {"cancel_invoked": False, "error": None}
    try:
        running = _running_countdown(poll.snap())
        if running:
            attempt["cancel_invoked"] = _try_act(tree, running[1], ("invoke",), "plan_cancel_countdown")
    except (StepError, LocatorMiss) + BackendError as again:
        attempt["error"] = again.code if isinstance(again, StepError) else type(again).__name__
    return attempt


def _countdowns_cancelled(tree, locs: dict, cfg: StepConfig, back: Node, url: str) -> bool:
    """Right after the re-entry (spec 20-8): watch the re-bound document (exact URL, _Poll) for cancel_verify_s,
    whether or not a countdown was seen first. A running plan countdown (_running_countdown: never a research's own
    `취소`) is cancelled at once (each card once); True only when none runs at the end. Never invokes plan_start. A
    failed read is retried."""
    poll = _Poll(tree, locs, cfg, back.id, url)
    cancelled = set()

    def read():
        try:
            return poll.snap()
        except BackendError:
            return None

    deadline = cfg.clock() + cfg.cancel_verify_s
    while True:
        ctx = read()
        running = _running_countdown(ctx) if ctx is not None else None
        if running and running[0] not in cancelled:
            cancelled.add(running[0])
            _try_act(tree, running[1], ("invoke",), "plan_cancel_countdown")
        if cfg.clock() >= deadline:
            final = _wait_for(cfg, cfg.cancel_verify_s, read)
            return final is not None and _running_countdown(final) is None
        cfg.sleep(poll.interval())


def _close_app_menu(tree, locs: dict) -> None:
    """Best effort: close the app menu a failed recovery opened (BackendError and locator drift swallowed)."""
    try:
        menu = _try(_menu_ctx(tree, locs), "app_menu")
        if menu:
            _try_act(tree, menu[0], ("collapse", "invoke"), "app_menu")
    except BackendError:
        pass


def _close_sidebar(tree, locs: dict, url: Optional[str] = None) -> None:
    """Best effort (never raises a BackendError): put the sidebar back the way the recovery found it (closed)."""
    try:
        snap = _conversation_snapshot(tree)
    except BackendError:
        return
    if snap is None or (url is not None and snap.value != url):
        return
    close = _try(LocatorContext(tree, snap, locs, privacy.allowed_ids(snap)), "sidebar_close")
    if close:
        _try_act(tree, close[0], SIDEBAR_CLOSE_PREFS, "sidebar_close")


def extract_report(tree, locs: dict, cfg: StepConfig, url: str) -> dict:
    """Read-only, right before the report is printed: re-bind the single document whose URL equals `url` exactly
    (else CONVERSATION_MISMATCH with expected/actual), privacy allow-list (else UNEXPECTED_SURFACE), the completion
    combination must still hold in THIS snapshot (stop_response gone, the done phrase in the last turn after the
    newest plan-control turn, a report control in the report panel; else REPORT_EMPTY reason not_complete, so a
    panel left from an earlier research never counts), then report_md on the allowed region.
    -> {"markdown" (scrubbed), "title" (the H1, scrubbed), "stats", "warnings" (structural_check problems)}.
    REPORT_EMPTY reasons: not_complete | no_report_root | empty_markdown."""
    ctx = _BoundReader(tree, locs, cfg, url, poll_s=cfg.poll_min_s).snap()
    resolve("prompt_input", ctx)   # positive anchor for the stop_response absence
    if not _signals(ctx).complete:
        raise StepError("REPORT_EMPTY", {"reason": "not_complete"})
    ents = [locs["locators"][k] for k in locators.REPORT_CONTROLS if k in locs["locators"]]
    root = report_md.find_report_root(ctx.doc, ctx.allowed, ents)
    if root is None:
        raise StepError("REPORT_EMPTY", {"reason": "no_report_root"})
    md = privacy.scrub(report_md.to_markdown(root, ctx.allowed)).strip()
    if not md:
        raise StepError("REPORT_EMPTY", {"reason": "empty_markdown"})
    stats = report_md.report_stats(md)
    title = next((ln[2:].strip() for ln in md.split("\n") if ln.startswith("# ")), "")
    return {"markdown": md, "title": privacy.scrub(title), "stats": stats,
            "warnings": report_md.structural_check(md, stats)}
