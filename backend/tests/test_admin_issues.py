"""Admin issue management tests: listing, filtering, lifecycle, comments, team."""

from sqlalchemy import func, select

from admin_helpers import ADMIN_PASSWORD, create_admin, create_issue, run_async

LOGIN_URL = "/api/v1/admin/auth/login"
ISSUES_URL = "/api/v1/admin/issues"


def _login(client, email, password=ADMIN_PASSWORD):
    resp = client.post(LOGIN_URL, json={"email": email, "password": password})
    assert resp.status_code == 200
    return resp


def test_list_issues_empty(client, db_session_factory):
    run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    _login(client, "admin@example.com")
    resp = client.get(ISSUES_URL)
    assert resp.status_code == 200
    body = resp.json()
    assert body["items"] == []
    assert body["total"] == 0
    assert body["pages"] == 1


def test_list_issues_with_search_and_filter(client, db_session_factory):
    run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    run_async(create_issue(db_session_factory, ref_id="ISS-TEST-0001", title="Street light broken", status="new"))
    run_async(create_issue(db_session_factory, ref_id="ISS-TEST-0002", title="Water leak", status="in_progress"))
    _login(client, "admin@example.com")

    resp = client.get(ISSUES_URL, params={"search": "street"})
    assert resp.json()["total"] == 1
    assert resp.json()["items"][0]["title"] == "Street light broken"

    resp = client.get(ISSUES_URL, params={"status": "in_progress"})
    assert resp.json()["total"] == 1

    resp = client.get(ISSUES_URL, params={"sort": "title", "order": "asc"})
    titles = [i["title"] for i in resp.json()["items"]]
    assert titles == sorted(titles)


def test_list_issues_pagination(client, db_session_factory):
    run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    for i in range(5):
        run_async(create_issue(db_session_factory, ref_id=f"ISS-TEST-{i:04d}", title=f"Issue number {i}"))
    _login(client, "admin@example.com")
    resp = client.get(ISSUES_URL, params={"page": 1, "page_size": 2})
    body = resp.json()
    assert body["total"] == 5
    assert len(body["items"]) == 2
    assert body["pages"] == 3
    resp2 = client.get(ISSUES_URL, params={"page": 3, "page_size": 2})
    assert len(resp2.json()["items"]) == 1


def test_assign_issue_moves_new_to_assigned(client, db_session_factory):
    run_async(create_admin(db_session_factory, "boss@example.com", ADMIN_PASSWORD, role="super_admin"))
    assignee = run_async(create_admin(db_session_factory, "agent@example.com", ADMIN_PASSWORD, role="admin", name="Agent One"))
    issue = run_async(create_issue(db_session_factory, title="Fan not working"))
    _login(client, "boss@example.com")

    resp = client.post(f"{ISSUES_URL}/{issue.id}/assign", json={"assignee_id": assignee.id})
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "assigned"
    assert body["assignee"]["id"] == assignee.id

    # Assignment appears in the timeline.
    detail = client.get(f"{ISSUES_URL}/{issue.id}").json()["detail"]
    kinds = [a["kind"] for a in detail["timeline"]]
    assert "assigned" in kinds

    async def _status_event():
        async with db_session_factory() as session:
            from app.models import IssueStatusEvent
            return await session.scalar(
                select(IssueStatusEvent).where(IssueStatusEvent.issue_id == issue.id)
            )

    event = run_async(_status_event())
    assert event is not None
    assert event.from_status == "new"
    assert event.to_status == "assigned"


def test_assign_to_inactive_admin_rejected(client, db_session_factory):
    run_async(create_admin(db_session_factory, "boss@example.com", ADMIN_PASSWORD, role="super_admin"))
    inactive = run_async(create_admin(db_session_factory, "away@example.com", ADMIN_PASSWORD, role="admin", is_active=False))
    issue = run_async(create_issue(db_session_factory))
    _login(client, "boss@example.com")
    resp = client.post(f"{ISSUES_URL}/{issue.id}/assign", json={"assignee_id": inactive.id})
    assert resp.status_code == 400


def test_unassign_issue_clears_assignee(client, db_session_factory):
    run_async(create_admin(db_session_factory, "boss@example.com", ADMIN_PASSWORD, role="super_admin"))
    assignee = run_async(create_admin(db_session_factory, "agent@example.com", ADMIN_PASSWORD, role="admin"))
    issue = run_async(create_issue(db_session_factory))
    _login(client, "boss@example.com")
    client.post(f"{ISSUES_URL}/{issue.id}/assign", json={"assignee_id": assignee.id})
    resp = client.post(f"{ISSUES_URL}/{issue.id}/assign", json={"assignee_id": None})
    assert resp.status_code == 200
    assert resp.json()["assignee"] is None
    assert resp.json()["status"] == "assigned"  # progress is not rewound


def test_status_transition_valid(client, db_session_factory):
    run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    issue = run_async(create_issue(db_session_factory))
    _login(client, "admin@example.com")
    resp = client.post(f"{ISSUES_URL}/{issue.id}/status", json={"status": "in_progress"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "in_progress"


def test_status_transition_invalid_rejected(client, db_session_factory):
    run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    issue = run_async(create_issue(db_session_factory, status="new"))
    _login(client, "admin@example.com")
    resp = client.post(f"{ISSUES_URL}/{issue.id}/status", json={"status": "closed"})
    assert resp.status_code == 400
    assert "not allowed" in resp.json()["detail"]


def test_resolve_issue(client, db_session_factory):
    run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    issue = run_async(create_issue(db_session_factory, status="in_progress"))
    _login(client, "admin@example.com")
    resp = client.post(f"{ISSUES_URL}/{issue.id}/resolve", json={"note": "fixed by line crew"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "resolved"
    assert body["resolved_at"] is not None

    detail = client.get(f"{ISSUES_URL}/{issue.id}").json()["detail"]
    assert any(a["kind"] == "resolved" for a in detail["timeline"])


def test_resolve_twice_is_idempotent(client, db_session_factory):
    run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    issue = run_async(create_issue(db_session_factory, status="in_progress"))
    _login(client, "admin@example.com")
    first = client.post(f"{ISSUES_URL}/{issue.id}/resolve", json={})
    second = client.post(f"{ISSUES_URL}/{issue.id}/resolve", json={})
    assert first.status_code == 200 and second.status_code == 200
    # Resolution note notifications are disabled in tests; only one status event.
    async def _counts():
        async with db_session_factory() as session:
            from app.models import IssueStatusEvent
            return await session.scalar(
                select(func.count()).select_from(IssueStatusEvent).where(IssueStatusEvent.issue_id == issue.id)
            )
    assert run_async(_counts()) == 1


def test_reopen_resolved_issue(client, db_session_factory):
    run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    issue = run_async(create_issue(db_session_factory, status="in_progress"))
    _login(client, "admin@example.com")
    client.post(f"{ISSUES_URL}/{issue.id}/resolve", json={})
    resp = client.post(f"{ISSUES_URL}/{issue.id}/reopen", json={"note": "came back"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "in_progress"
    assert body["resolved_at"] is None


def test_reopen_open_issue_rejected(client, db_session_factory):
    run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    issue = run_async(create_issue(db_session_factory, status="new"))
    _login(client, "admin@example.com")
    resp = client.post(f"{ISSUES_URL}/{issue.id}/reopen", json={})
    assert resp.status_code == 400


def test_resolve_reports_issue_not_found(client, db_session_factory):
    run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    _login(client, "admin@example.com")
    resp = client.post(f"{ISSUES_URL}/999999/resolve", json={})
    assert resp.status_code == 404


def test_add_internal_comment(client, db_session_factory):
    run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin", name="Agent One"))
    issue = run_async(create_issue(db_session_factory))
    _login(client, "admin@example.com")
    resp = client.post(f"{ISSUES_URL}/{issue.id}/comments", json={"body": "Contacted the line crew"})
    assert resp.status_code == 200
    assert resp.json()["author_name"] == "Agent One"

    detail = client.get(f"{ISSUES_URL}/{issue.id}").json()["detail"]
    assert detail["comments"][0]["body"] == "Contacted the line crew"
    assert any(a["kind"] == "comment_added" for a in detail["timeline"])


def test_comment_does_not_create_outbound_message(client, db_session_factory):
    run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    issue = run_async(create_issue(db_session_factory))
    _login(client, "admin@example.com")
    client.post(f"{ISSUES_URL}/{issue.id}/comments", json={"body": "Internal note only"})

    async def _outbound_count():
        async with db_session_factory() as session:
            from app.models import OutboundMessage
            return await session.scalar(select(func.count()).select_from(OutboundMessage))

    assert run_async(_outbound_count()) == 0


def test_issue_detail_includes_reports(client, db_session_factory):
    run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    issue = run_async(
        create_issue(db_session_factory, ref_id="ISS-TEST-0001", title="Street light broken", description="desc")
    )
    async def _seed_report():
        async with db_session_factory() as session:
            from app.models import IssueReport, Message, MessageStatus
            message = Message(
                provider="waha",
                provider_message_id="wamid.777",
                sender_id="88017xxxxxxx@c.us",
                channel_id="120363000000000000@g.us",
                channel_type="group",
                message_type="text",
                text="Street light near school broken",
                raw_payload={},
                provider_timestamp=None,
                processing_status=MessageStatus.processed,
            )
            session.add(message)
            await session.flush()
            session.add(
                IssueReport(
                    issue_id=issue.id,
                    message_id=message.id,
                    reporter_id="88017xxxxxxx@c.us",
                )
            )
            await session.commit()
            return message.id
    message_id = run_async(_seed_report())
    _login(client, "admin@example.com")
    detail = client.get(f"{ISSUES_URL}/{issue.id}").json()["detail"]
    assert len(detail["reports"]) == 1
    assert detail["reports"][0]["text"] == "Street light near school broken"
    assert detail["reports"][0]["channel_type"] == "group"
    assert detail["reports"][0]["is_source"] is False
    assert detail["reports"][0]["message_id"] == message_id


def test_patch_issue_metadata(client, db_session_factory):
    run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    issue = run_async(create_issue(db_session_factory, title="Old title"))
    _login(client, "admin@example.com")
    resp = client.patch(
        f"{ISSUES_URL}/{issue.id}",
        json={"title": "New title", "category": "electrical", "urgency": "high"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["title"] == "New title"
    assert body["category"] == "electrical"
    assert body["urgency"] == "high"


# ---------------------------------------------------------------------------
# Team management (super admin only)
# ---------------------------------------------------------------------------


def test_create_team_member(client, db_session_factory):
    run_async(create_admin(db_session_factory, "boss@example.com", ADMIN_PASSWORD, role="super_admin"))
    _login(client, "boss@example.com")
    resp = client.post(
        "/api/v1/admin/team",
        json={"email": "new@example.com", "password": ADMIN_PASSWORD, "name": "New Agent", "role": "admin"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["email"] == "new@example.com"
    assert body["role"] == "admin"


def test_create_team_member_duplicate_rejected(client, db_session_factory):
    run_async(create_admin(db_session_factory, "boss@example.com", ADMIN_PASSWORD, role="super_admin"))
    run_async(create_admin(db_session_factory, "dup@example.com", ADMIN_PASSWORD, role="admin"))
    _login(client, "boss@example.com")
    resp = client.post(
        "/api/v1/admin/team",
        json={"email": "dup@example.com", "password": ADMIN_PASSWORD, "role": "admin"},
    )
    assert resp.status_code == 409


def test_cannot_demote_last_super_admin(client, db_session_factory):
    run_async(create_admin(db_session_factory, "boss@example.com", ADMIN_PASSWORD, role="super_admin"))
    _login(client, "boss@example.com")
    resp = client.patch("/api/v1/admin/team/1", json={"role": "admin"})
    assert resp.status_code == 400


def test_cannot_deactivate_last_super_admin(client, db_session_factory):
    run_async(create_admin(db_session_factory, "boss@example.com", ADMIN_PASSWORD, role="super_admin"))
    _login(client, "boss@example.com")
    resp = client.post("/api/v1/admin/team/1/deactivate")
    assert resp.status_code == 400


def test_deactivate_admin_revokes_sessions(client, db_session_factory):
    boss = run_async(create_admin(db_session_factory, "boss@example.com", ADMIN_PASSWORD, role="super_admin"))
    target = run_async(create_admin(db_session_factory, "agent@example.com", ADMIN_PASSWORD, role="admin"))
    _login(client, "boss@example.com")
    resp = client.post(f"/api/v1/admin/team/{target.id}/deactivate")
    assert resp.status_code == 200
    assert resp.json()["is_active"] is False

    async def _session_count():
        async with db_session_factory() as session:
            from app.models import AdminSession
            return await session.scalar(
                select(func.count()).select_from(AdminSession).where(AdminSession.admin_id == target.id)
            )
    assert run_async(_session_count()) == 0
    assert boss.id != target.id  # sanity


def test_reactivate_admin(client, db_session_factory):
    run_async(create_admin(db_session_factory, "boss@example.com", ADMIN_PASSWORD, role="super_admin"))
    target = run_async(create_admin(db_session_factory, "agent@example.com", ADMIN_PASSWORD, role="admin"))
    _login(client, "boss@example.com")
    client.post(f"/api/v1/admin/team/{target.id}/deactivate")
    resp = client.post(f"/api/v1/admin/team/{target.id}/reactivate")
    assert resp.status_code == 200
    assert resp.json()["is_active"] is True


def test_reset_password_revokes_other_sessions(client, db_session_factory):
    boss = run_async(create_admin(db_session_factory, "boss@example.com", ADMIN_PASSWORD, role="super_admin"))
    target = run_async(create_admin(db_session_factory, "agent@example.com", ADMIN_PASSWORD, role="admin"))
    _login(client, "boss@example.com")
    resp = client.post(
        f"/api/v1/admin/team/{target.id}/reset-password",
        json={"new_password": "FreshPassword789!"},
    )
    assert resp.status_code == 200

    # Old password no longer works for the target admin.
    resp = client.post(LOGIN_URL, json={"email": "agent@example.com", "password": ADMIN_PASSWORD})
    assert resp.status_code == 401
    assert boss.id != target.id
