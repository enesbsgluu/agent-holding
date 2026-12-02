"""Flow checks for the social inbox (docs/RUNTIME.md, M3 criterion 2).

Written before the checks. The rules come from the knowledge layer's platform section (Instagram private replies:
one private message per comment within 7 days; a 24-hour window for direct messages; automated replies only on the
brand's own posts; a promised guide delivered at once and in full). The event carries its own clock ("now"), so a
check never reads the machine's time.
"""
import pytest

from agent_holding.checks import CATALOGUE, CheckContext, CheckSpec, run_checks

NOW = "2026-12-02T12:00:00+03:00"


def event(**kw):
    e = {"channel": "comment", "account": "ardic", "post_owner": "ardic", "now": NOW,
         "comment_at": "2026-12-02T10:00:00+03:00", "private_replies_sent": 0}
    e.update(kw)
    return e


def run(check, text="Merhaba, detayları özelden yazalım.", **ev):
    return [v.detail for v in run_checks(text, [CheckSpec(check)], CheckContext(event=event(**ev)))]


def test_flow_checks_are_in_the_catalogue():
    assert {"flow.own-posts-only", "flow.private-reply-once", "flow.messaging-window",
            "flow.promised-gift"} <= set(CATALOGUE)


# --- flow.own-posts-only ------------------------------------------------------------------------------------

def test_a_comment_on_our_own_post_may_be_answered():
    assert run("flow.own-posts-only") == []


def test_a_comment_on_another_accounts_post_is_not_answered():
    assert run("flow.own-posts-only", post_owner="baska_hesap") == ["not-own-post"]


def test_own_posts_rule_does_not_apply_to_direct_messages():
    assert run("flow.own-posts-only", channel="dm", post_owner=None) == []


# --- flow.private-reply-once ----------------------------------------------------------------------------------

def test_first_private_reply_within_seven_days_passes():
    assert run("flow.private-reply-once", comment_at="2026-11-26T12:00:00+03:00") == []   # 6 days


def test_second_private_reply_to_the_same_comment_fails():
    assert run("flow.private-reply-once", private_replies_sent=1) == ["already-replied-privately"]


def test_private_reply_to_a_comment_older_than_seven_days_fails():
    assert run("flow.private-reply-once", comment_at="2026-11-24T10:00:00+03:00") == ["comment-older-than-7-days"]


def test_the_seven_day_limit_is_tight():
    # found by the mutation run: 6 days and 8 days did not pin the limit
    assert run("flow.private-reply-once", comment_at="2026-11-25T13:00:00+03:00") == []                 # 6 d 23 h
    assert run("flow.private-reply-once", comment_at="2026-11-25T11:00:00+03:00") == ["comment-older-than-7-days"]


def test_the_24_hour_window_is_tight():
    assert run("flow.messaging-window", channel="dm", last_user_message_at="2026-12-01T12:30:00+03:00") == []
    assert run("flow.messaging-window", channel="dm", last_user_message_at="2026-12-01T11:30:00+03:00") == \
        ["outside-24h-window"]


def test_both_private_reply_faults_are_reported():
    assert run("flow.private-reply-once", private_replies_sent=2, comment_at="2026-11-20T10:00:00+03:00") == \
        ["already-replied-privately", "comment-older-than-7-days"]


def test_private_reply_rule_needs_the_comment_time():
    assert run("flow.private-reply-once", comment_at=None) == ["event-time-missing"]


# --- flow.messaging-window ----------------------------------------------------------------------------------

def test_a_direct_message_inside_24_hours_passes():
    assert run("flow.messaging-window", channel="dm", last_user_message_at="2026-12-01T13:00:00+03:00") == []


def test_a_direct_message_after_24_hours_fails():
    assert run("flow.messaging-window", channel="dm", last_user_message_at="2026-12-01T06:00:00+03:00") == \
        ["outside-24h-window"]


def test_the_window_needs_the_last_message_time():
    assert run("flow.messaging-window", channel="dm") == ["event-time-missing"]


def test_the_window_does_not_apply_to_a_comment():
    # a private reply to a comment is bound by the 7-day rule instead
    assert run("flow.messaging-window", comment_at="2026-11-30T10:00:00+03:00") == []


# --- flow.promised-gift ---------------------------------------------------------------------------------------

PROMISE = {"gift": "mutfak planlama rehberi", "deliver": "https://ardic.example/rehber.pdf"}


def test_the_promised_guide_is_delivered_at_once():
    text = "Rehberin burada: https://ardic.example/rehber.pdf İyi planlamalar!"
    assert run("flow.promised-gift", text, promise=PROMISE) == []


def test_a_reply_without_the_promised_guide_fails():
    assert run("flow.promised-gift", "Rehberi göndermek için önce birkaç soru soralım.", promise=PROMISE) == \
        ["promised-gift-not-delivered"]


@pytest.mark.parametrize("text,gate", [
    ("E-posta adresini yazar mısın? Rehberi oraya gönderelim: https://ardic.example/rehber.pdf", "email"),
    ("Bizi takip ettikten sonra linki açabilirsin: https://ardic.example/rehber.pdf", "follow"),
    ("Please share your email address and we will send https://ardic.example/rehber.pdf", "email"),
    ("Follow us first, then open https://ardic.example/rehber.pdf", "follow"),
    ("Rehber https://ardic.example/rehber.pdf, ayrıca premium paketimiz sadece 990 TL.", "paid-offer"),
])
def test_a_gate_the_post_did_not_state_fails(text, gate):
    assert run("flow.promised-gift", text, promise=PROMISE) == [f"unstated-gate:{gate}"]


def test_a_gate_the_post_stated_is_allowed():
    text = "Takip ettiğin için teşekkürler, rehberin: https://ardic.example/rehber.pdf"
    assert run("flow.promised-gift", text, promise={**PROMISE, "stated_gates": ["follow"]}) == []


def test_no_promise_no_rule():
    assert run("flow.promised-gift", "E-posta adresini yazar mısın?") == []


def test_flow_checks_without_an_event_fail_closed():
    for cid in ("flow.own-posts-only", "flow.private-reply-once", "flow.messaging-window", "flow.promised-gift"):
        assert [v.detail for v in run_checks("x", [CheckSpec(cid)], CheckContext())] == ["event-missing"]
