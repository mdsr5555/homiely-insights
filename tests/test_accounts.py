"""Invites, set-password links, roles, disabling, forgot password and rate limits."""
import re
from html import unescape
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.models import Notification, User, UserToken
from app.services import ratelimit

from .conftest import PASSWORD, log_in, make_user, new_client

LINK = re.compile(r"https://inventory\.example\.com/set-password\?token=[\w-]+")
NEW_PASSWORD = "a-brand-new-password"


def _link(html):
    match = LINK.search(html)
    assert match, "no set-password link on the page"
    return match.group(0)


def _path(link):
    return link.replace("https://inventory.example.com", "")


def _user(db, email):
    db.expire_all()
    return db.scalar(select(User).where(User.email == email))


def _set_password(link, password=NEW_PASSWORD, confirm=None):
    client = new_client()
    token = link.split("token=")[1]
    return client.post(
        "/set-password",
        data={"token": token, "password": password, "confirm": confirm or password},
        follow_redirects=False,
    )


# ---------------------------------------------------------------- invites


def test_invite_without_email_shows_the_link_and_it_works_once(logged_in, db):
    html = logged_in.post(
        "/access/users/invite", data={"name": "Ivy Invitee", "email": "Ivy@Example.com", "role": "admin"}
    ).text
    assert "Email isn't set up" in unescape(html) and "valid for 72 hours" in html
    link = _link(html)

    ivy = _user(db, "ivy@example.com")  # stored lower-case
    assert (ivy.name, ivy.role, ivy.status) == ("Ivy Invitee", "admin", "invited")
    assert "Invited" in logged_in.get("/access/users").text

    # Invited users can't log in yet.
    assert new_client().post("/login", data={"email": "ivy@example.com", "password": "x" * 12}).status_code == 400

    page = new_client().get(_path(link))
    assert page.status_code == 200 and "Welcome, Ivy Invitee" in page.text

    assert _set_password(link).headers["location"] == "/login"
    assert _user(db, "ivy@example.com").status == "active"
    log_in(new_client(), "ivy@example.com", NEW_PASSWORD)

    # Single use.
    assert new_client().get(_path(link)).status_code == 400
    assert _set_password(link, "another-password-1").status_code == 400


def test_invite_by_email(logged_in, db, mailbox):
    html = logged_in.post(
        "/access/users/invite", data={"name": "Ivy", "email": "ivy@example.com", "role": "inventory_manager"}
    ).text
    assert "We've emailed ivy@example.com" in unescape(html)
    assert not LINK.search(html)  # not shown when it was emailed
    (msg,) = mailbox
    assert msg["To"] == "ivy@example.com"
    assert msg["Subject"] == "You're invited to Homiely Insights"
    text = msg.get_body(("plain",)).get_content()
    html_part = msg.get_body(("html",)).get_content()
    assert LINK.search(text) and LINK.search(html_part)
    assert "inventory manager" in text and "72 hours" in text


def test_email_failure_falls_back_to_showing_the_link(logged_in, db, mailbox, monkeypatch):
    from app.services import email

    def broken(msg):
        raise email.EmailError("nope")

    monkeypatch.setattr(email, "send", broken)
    html = logged_in.post(
        "/access/users/invite", data={"name": "Ivy", "email": "ivy@example.com", "role": "admin"}
    ).text
    assert "the email couldn't be sent" in html.replace("&#39;", "'")
    assert LINK.search(html)


def test_uploaded_logo_is_attached_to_emails(logged_in, db, mailbox):
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 50
    logged_in.post("/settings/logo", files={"logo": ("logo.png", png, "image/png")})
    logged_in.post("/access/users/invite", data={"name": "Ivy", "email": "ivy@example.com", "role": "admin"})
    (msg,) = mailbox
    html_part = msg.get_body(("html",))
    assert 'src="cid:' in html_part.get_content()
    images = [p for p in msg.walk() if p.get_content_type() == "image/png"]
    assert images and images[0].get_payload(decode=True) == png


def test_invite_checks(logged_in, db):
    make_user(db, "taken@example.com")
    for data, error in [
        ({"name": "", "email": "a@example.com", "role": "admin"}, "Please enter a name."),
        ({"name": "A", "email": "not-an-email", "role": "admin"}, "valid email"),
        ({"name": "A", "email": "TAKEN@example.com", "role": "admin"}, "already has an account"),
        ({"name": "A", "email": "a@example.com", "role": "boss"}, "Please choose a role."),
    ]:
        assert error in logged_in.post("/access/users/invite", data=data).text


def test_links_are_stored_hashed_and_expire(logged_in, db):
    link = _link(logged_in.post(
        "/access/users/invite", data={"name": "Ivy", "email": "ivy@example.com", "role": "admin"}
    ).text)
    raw = link.split("token=")[1]
    token = db.scalar(select(UserToken))
    assert token.token_hash != raw and raw not in token.token_hash
    assert len(token.token_hash) == 64
    expires = token.expires_at.replace(tzinfo=UTC) if token.expires_at.tzinfo is None else token.expires_at
    assert timedelta(hours=71) < expires - datetime.now(UTC) <= timedelta(hours=72)

    token.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db.commit()
    assert "doesn't work" in new_client().get(_path(link)).text.replace("&#39;", "'")


def test_set_password_checks(logged_in, db):
    link = _link(logged_in.post(
        "/access/users/invite", data={"name": "Ivy", "email": "ivy@example.com", "role": "admin"}
    ).text)
    assert "at least 10 characters" in _set_password(link, "short").text
    assert "match" in _set_password(link, NEW_PASSWORD, "something-else-123").text
    assert _set_password(link).status_code == 303  # still usable after mistakes


def test_resend_invite_replaces_the_old_link(logged_in, db):
    old = _link(logged_in.post(
        "/access/users/invite", data={"name": "Ivy", "email": "ivy@example.com", "role": "admin"}
    ).text)
    ivy = _user(db, "ivy@example.com")
    new = _link(logged_in.post(f"/access/users/{ivy.id}/resend").text)
    assert new != old
    assert _set_password(old).status_code == 400
    assert _set_password(new).status_code == 303


# ---------------------------------------------------------------- roles and disabling


def test_admin_cannot_touch_super_admins(as_admin, db):
    owner = make_user(db, "boss@example.com", role="super_admin")
    worker = make_user(db, "worker@example.com", role="inventory_manager")

    html = as_admin.post(
        "/access/users/invite", data={"name": "S", "email": "s@example.com", "role": "super_admin"}
    ).text
    assert "Only a super admin can make someone a super admin." in html
    assert "Only a super admin can change a super admin." in as_admin.post(
        f"/access/users/{owner.id}/role", data={"role": "admin"}
    ).text
    assert "Only a super admin can change a super admin." in as_admin.post(f"/access/users/{owner.id}/disable").text
    assert "Only a super admin can make someone a super admin." in as_admin.post(
        f"/access/users/{worker.id}/role", data={"role": "super_admin"}
    ).text
    assert _user(db, "boss@example.com").role == "super_admin" and _user(db, "boss@example.com").is_active

    # Admins can manage everyone else.
    as_admin.post(f"/access/users/{worker.id}/role", data={"role": "admin"})
    assert _user(db, "worker@example.com").role == "admin"
    # The Settings page doesn't offer the super admin role to admins.
    assert 'value="super_admin"' not in as_admin.get("/access/users").text


def test_cannot_lock_yourself_out(logged_in, db):
    me = _user(db, "owner@example.com")
    assert "can't disable your own account" in logged_in.post(f"/access/users/{me.id}/disable").text.replace("&#39;", "'")
    assert "can't change your own role" in logged_in.post(
        f"/access/users/{me.id}/role", data={"role": "admin"}
    ).text.replace("&#39;", "'")


def test_always_one_super_admin(logged_in, db):
    other = make_user(db, "second@example.com", role="super_admin")
    logged_in.post(f"/access/users/{other.id}/role", data={"role": "admin"})
    assert _user(db, "second@example.com").role == "admin"  # fine: the owner is still one


def test_disable_logs_the_user_out_and_blocks_login(logged_in, db):
    make_user(db, "worker@example.com")
    worker_client = log_in(new_client(), "worker@example.com")
    assert worker_client.get("/stock").status_code == 200

    worker = _user(db, "worker@example.com")
    logged_in.post(f"/access/users/{worker.id}/disable")
    assert _user(db, "worker@example.com").status == "disabled"
    assert worker_client.get("/stock", follow_redirects=False).status_code == 303
    assert new_client().post("/login", data={"email": "worker@example.com", "password": PASSWORD}).status_code == 400

    logged_in.post(f"/access/users/{worker.id}/enable")
    log_in(new_client(), "worker@example.com")


def test_users_list_rows_and_gear_menu(logged_in, db):
    wendy = make_user(db, "worker@example.com", name="Wendy Worker")
    make_user(db, "invited@example.com", name="Ian Invited", password=None)
    html = unescape(logged_in.get("/access/users").text)

    # Row: name, then the role in small grey text; the email only inside the gear menu.
    row = html.split("Wendy Worker", 1)[1].split("<details", 1)[0]
    assert "Inventory manager" in row
    assert "worker@example.com" not in row and "–" not in row
    assert ">Invited<" in html
    menu = html.split(f'aria-label="Options for Wendy Worker"')[1].split("</details>")[0]
    assert "worker@example.com" in menu
    for item in ["Rename", "Change role", "Disable", "Delete"]:
        assert item in menu, item
    assert "Resend invite" in html.split('aria-label="Options for Ian Invited"')[1].split("</details>")[0]

    # Change role and delete open small windows.
    assert f'<dialog id="role-{wendy.id}"' in html and "Wendy Worker is currently <strong>inventory manager</strong>" in html
    assert f'<dialog id="delete-{wendy.id}"' in html and "Delete Wendy Worker? This can't be undone." in html
    # No visible buttons on the row itself any more.
    assert "Change role" not in row and "Disable" not in row


def test_own_row_only_offers_rename(logged_in, db):
    me = _user(db, "owner@example.com")
    html = logged_in.get("/access/users").text
    menu = html.split('aria-label="Options for Olivia Owner"')[1].split("</details>")[0]
    assert "Rename" in menu and "Delete" not in menu and "Change role" not in menu
    assert f'<dialog id="delete-{me.id}"' not in html


def test_admin_sees_no_gear_on_super_admin_rows(as_admin, db):
    make_user(db, "boss@example.com", role="super_admin", name="Bea Boss")
    assert 'aria-label="Options for Bea Boss"' not in as_admin.get("/access/users").text


def test_rename(logged_in, db):
    wendy = make_user(db, "worker@example.com", name="Wendy")
    html = logged_in.post(f"/access/users/{wendy.id}/rename", data={"name": "  Wendy Worker "}).text
    assert "Renamed to Wendy Worker." in html
    assert _user(db, "worker@example.com").name == "Wendy Worker"
    assert "Please enter a name." in logged_in.post(f"/access/users/{wendy.id}/rename", data={"name": " "}).text


def test_admin_cannot_rename_or_delete_super_admins(as_admin, db):
    boss = make_user(db, "boss@example.com", role="super_admin", name="Bea")
    assert "Only a super admin can change a super admin." in as_admin.post(
        f"/access/users/{boss.id}/rename", data={"name": "X"}
    ).text
    assert "Only a super admin can change a super admin." in as_admin.post(f"/access/users/{boss.id}/delete").text
    assert _user(db, "boss@example.com").name == "Bea"


def test_delete_user_removes_them_and_their_links(logged_in, db):
    link = _link(logged_in.post(
        "/access/users/invite", data={"name": "Ivy", "email": "ivy@example.com", "role": "admin"}
    ).text)
    ivy = _user(db, "ivy@example.com")
    _forgot("ivy@example.com")  # leaves a notification about Ivy

    html = logged_in.post(f"/access/users/{ivy.id}/delete").text
    assert "Deleted Ivy." in html
    assert _user(db, "ivy@example.com") is None
    assert db.scalars(select(UserToken)).all() == []
    assert db.scalars(select(Notification)).all() == []
    assert _set_password(link).status_code == 400


def test_cannot_delete_yourself(logged_in, db):
    me = _user(db, "owner@example.com")
    assert "can't delete your own account" in unescape(logged_in.post(f"/access/users/{me.id}/delete").text)
    assert _user(db, "owner@example.com") is not None


def test_last_active_super_admin_cannot_be_deleted(db):
    """A safety net: through the app the person deleting is always an active super admin."""
    from app.services.accounts import AccountError, delete_user

    actor = make_user(db, "a@example.com", role="super_admin")
    target = make_user(db, "b@example.com", role="super_admin")
    actor.is_active = False
    db.commit()
    with pytest.raises(AccountError, match="last super admin"):
        delete_user(db, actor, target)




# ---------------------------------------------------------------- forgot password


def _forgot(email, client=None):
    return (client or new_client()).post("/forgot-password", data={"email": email})


def test_forgot_password_answer_is_the_same_whether_or_not_the_email_exists(logged_in, db):
    make_user(db, "worker@example.com", name="Wendy")
    known, unknown = _forgot("worker@example.com"), _forgot("nobody@example.com")
    assert known.status_code == unknown.status_code == 200
    assert known.text == unknown.text
    # Only the real request creates notifications.
    notes = db.scalars(select(Notification)).all()
    assert len(notes) == 1 and notes[0].subject_user.email == "worker@example.com"


def test_reset_request_flow(logged_in, db, mailbox):
    make_user(db, "worker@example.com", name="Wendy Worker")
    make_user(db, "admin@example.com", role="admin")
    _forgot("Worker@example.com")

    # Super admins are emailed (admins aren't), and see it in the bell.
    assert [m["To"] for m in mailbox] == ["owner@example.com"]
    assert mailbox[0]["Subject"] == "Password reset requested"
    html = logged_in.get("/stock").text
    assert "Notifications (1 unread)" in html

    page = logged_in.get("/notifications").text
    assert "Wendy Worker" in page and "asked to reset their password" in page
    assert "Notifications (1 unread)" not in logged_in.get("/stock").text  # now read

    worker = _user(db, "worker@example.com")
    # The Reset button posts to the real address (it once pointed at a retired one).
    button = re.search(r'action="([^"]+/send-reset)"', page).group(1)
    assert button == f"/access/users/{worker.id}/send-reset"
    mailbox.clear()
    html = logged_in.post(button).text
    assert "Reset approved for Wendy Worker" in html and "valid for 24 hours" in html
    (reset_email,) = mailbox
    assert reset_email["To"] == "worker@example.com"
    link = LINK.search(reset_email.get_body(("plain",)).get_content()).group(0)
    assert "reset link sent" in logged_in.get("/notifications").text

    token = db.scalar(select(UserToken).where(UserToken.purpose == "reset"))
    expires = token.expires_at.replace(tzinfo=UTC) if token.expires_at.tzinfo is None else token.expires_at
    assert timedelta(hours=23) < expires - datetime.now(UTC) <= timedelta(hours=24)

    mailbox.clear()
    assert _set_password(link).status_code == 303
    (confirmation,) = mailbox
    assert confirmation["To"] == "worker@example.com"
    assert confirmation["Subject"] == "Your password was changed"
    log_in(new_client(), "worker@example.com", NEW_PASSWORD)


def test_reset_without_email_shows_the_link(logged_in, db):
    make_user(db, "worker@example.com")
    _forgot("worker@example.com")
    worker = _user(db, "worker@example.com")
    html = logged_in.post(f"/access/users/{worker.id}/send-reset").text
    assert "Email isn't set up" in unescape(html)
    assert _set_password(_link(html)).status_code == 303


def test_password_reset_logs_out_old_sessions(logged_in, db):
    make_user(db, "worker@example.com")
    old_session = log_in(new_client(), "worker@example.com")
    worker = _user(db, "worker@example.com")
    link = _link(logged_in.post(f"/access/users/{worker.id}/send-reset").text)
    _set_password(link)
    assert old_session.get("/stock", follow_redirects=False).status_code == 303


def test_only_super_admins_handle_resets(as_admin, db):
    worker = make_user(db, "worker@example.com")
    assert as_admin.post(f"/access/users/{worker.id}/send-reset").status_code == 403


def test_login_page_links_to_forgot_password(client):
    assert 'href="/forgot-password"' in client.get("/login").text


# ---------------------------------------------------------------- rate limits


def test_login_is_rate_limited_per_email(client, db):
    make_user(db, "worker@example.com")
    for _ in range(5):
        assert client.post("/login", data={"email": "worker@example.com", "password": "wrong-password"}).status_code == 400
    blocked = client.post("/login", data={"email": "worker@example.com", "password": PASSWORD})
    assert blocked.status_code == 429 and "Too many attempts" in blocked.text
    ratelimit.reset_all()
    log_in(client, "worker@example.com")


def test_login_is_rate_limited_per_ip(client, db):
    for i in range(10):
        client.post("/login", data={"email": f"guess{i}@example.com", "password": "x"})
    assert client.post("/login", data={"email": "other@example.com", "password": "x"}).status_code == 429


def test_forgot_password_is_rate_limited(client, db):
    make_user(db, "worker@example.com")
    for _ in range(3):
        _forgot("worker@example.com", client)
    _forgot("worker@example.com", client)  # 4th for this email: same message, no new request
    assert len(db.scalars(select(Notification)).all()) == 0  # no super admins exist here
    _forgot("someone@example.com", client)
    assert _forgot("someone@example.com", client).status_code == 429  # 6th from this IP


def test_rate_limiter_window():
    now = [0.0]
    limiter = ratelimit.RateLimiter(2, 60, clock=lambda: now[0])
    limiter.hit("k")
    limiter.hit("k")
    assert limiter.blocked("k") and limiter.retry_after_minutes("k") == 1
    now[0] = 61
    assert not limiter.blocked("k")


# ---------------------------------------------------------------- command line


def test_set_role_command(db):
    from scripts.set_role import set_role

    make_user(db, "only@example.com", role="super_admin")
    make_user(db, "worker@example.com")
    assert set_role("Worker@example.com", "admin") == "worker@example.com: inventory_manager -> admin"
    with pytest.raises(SystemExit):
        set_role("only@example.com", "admin")  # the only super admin
    with pytest.raises(SystemExit):
        set_role("nobody@example.com", "admin")
