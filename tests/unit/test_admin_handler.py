import json
from unittest.mock import Mock

from backend.api import admin_handler


def event(action=None, email="new@example.com", **fields):
    return {
        "routeKey": "POST /admin/users" if action else "GET /admin/access",
        "requestContext": {"authorizer": {"jwt": {"claims": {
            "sub": "operator-sub", "token_use": "id", "cognito:username": "operator@example.com",
        }}}},
        "body": json.dumps({"action": action, "email": email, **fields}),
    }


def configure(monkeypatch, *, authorized=True):
    cognito = Mock()
    cognito.admin_list_groups_for_user.return_value = {
        "Groups": [{"GroupName": admin_handler.ADMIN_GROUP}] if authorized else [],
    }
    cognito.admin_get_user.side_effect = lambda Username, **kwargs: {
        "Username": Username, "Enabled": True, "UserStatus": "CONFIRMED",
        "UserAttributes": [{"Name": "sub", "Value": "operator-sub"}],
    }
    dynamodb = Mock()
    monkeypatch.setenv("USER_POOL_ID", "pool")
    monkeypatch.setenv("PROFILES_TABLE", "profiles")
    monkeypatch.setattr(admin_handler.boto3, "client", lambda name: cognito)
    monkeypatch.setattr(admin_handler.boto3, "resource", lambda name: dynamodb)
    return cognito, dynamodb.Table.return_value


def test_ordinary_user_cannot_grant_admin_even_with_a_stale_admin_claim(monkeypatch):
    cognito, _ = configure(monkeypatch, authorized=False)
    request = event("grant")
    request["requestContext"]["authorizer"]["jwt"]["claims"]["cognito:groups"] = admin_handler.ADMIN_GROUP
    assert admin_handler.handler(request, None)["statusCode"] == 403
    cognito.admin_add_user_to_group.assert_not_called()


def test_admin_cannot_revoke_their_own_access(monkeypatch):
    cognito, _ = configure(monkeypatch)
    assert admin_handler.handler(event("revoke", "operator@example.com"), None)["statusCode"] == 409
    cognito.admin_remove_user_from_group.assert_not_called()


def test_admin_grants_and_revokes_only_trustfeed_admin_group(monkeypatch):
    cognito, _ = configure(monkeypatch)
    assert admin_handler.handler(event("grant"), None)["statusCode"] == 200
    assert admin_handler.handler(event("revoke"), None)["statusCode"] == 200
    keys = {"UserPoolId": "pool", "Username": "new@example.com", "GroupName": admin_handler.ADMIN_GROUP}
    cognito.admin_add_user_to_group.assert_called_once_with(**keys)
    cognito.admin_remove_user_from_group.assert_called_once_with(**keys)


def test_profile_is_created_before_invitation_is_sent(monkeypatch):
    cognito, table = configure(monkeypatch)
    timeline = Mock()
    timeline.attach_mock(cognito, "cognito")
    timeline.attach_mock(table, "table")
    cognito.admin_create_user.return_value = {"User": {
        "Enabled": True,
        "Attributes": [{"Name": "sub", "Value": "new-sub"}, {"Name": "email", "Value": "new@example.com"}],
    }}
    assert admin_handler.handler(event("invite", name="Example User"), None)["statusCode"] == 201
    create, profile, resend = timeline.mock_calls[-3:]
    assert create.kwargs["MessageAction"] == "SUPPRESS"
    assert profile.kwargs["Item"]["userId"] == "new-sub"
    assert profile.kwargs["ConditionExpression"] == "attribute_not_exists(userId)"
    assert resend.kwargs["MessageAction"] == "RESEND"
