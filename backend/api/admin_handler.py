"""App user management. The browser supplies a target, never the acting identity."""
import json
import os
import re

import boto3
from botocore.exceptions import ClientError

from backend.api.profile_handler import _resp

ADMIN_GROUP = "trustfeed-admins"
EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")


def is_admin(cognito, pool, username):
    args = {"UserPoolId": pool, "Username": username}
    while True:
        page = cognito.admin_list_groups_for_user(**args)
        if any(group["GroupName"] == ADMIN_GROUP for group in page["Groups"]):
            return True
        if not page.get("NextToken"):
            return False
        args["NextToken"] = page["NextToken"]


def invite(cognito, pool, table, email, name):
    account = {"UserPoolId": pool, "Username": email}
    try:
        user = cognito.admin_create_user(
            **account, MessageAction="SUPPRESS",
            UserAttributes=[{"Name": "email", "Value": email}],
        )["User"]
    except cognito.exceptions.UsernameExistsException:
        user = cognito.admin_get_user(**account)
        if user["UserStatus"] != "FORCE_CHANGE_PASSWORD":
            return _resp(409, {"error": "account_already_exists"})

    attributes = user.get("Attributes", user.get("UserAttributes", []))
    sub = next((attr["Value"] for attr in attributes if attr["Name"] == "sub"), None)
    stored_email = next((attr["Value"] for attr in attributes if attr["Name"] == "email"), None)
    if not sub or stored_email != email or not user.get("Enabled"):
        return _resp(409, {"error": "account_cannot_be_invited"})

    # Retrying an invitation must never overwrite an existing profile.
    try:
        table.put_item(
            Item={"userId": sub, "allowed_fields": {"display_name": name, "contact_email": email, "facts": []}},
            ConditionExpression="attribute_not_exists(userId)",
        )
    except table.meta.client.exceptions.ConditionalCheckFailedException:
        pass

    cognito.admin_create_user(**account, MessageAction="RESEND", DesiredDeliveryMediums=["EMAIL"])
    return _resp(201, {"status": "invited"})


def handler(event, context):
    claims = event.get("requestContext", {}).get("authorizer", {}).get("jwt", {}).get("claims", {})
    actor = claims.get("cognito:username")
    if claims.get("token_use") != "id" or not actor or not claims.get("sub"):
        return _resp(403, {"error": "admin_access_required"})

    pool = os.environ["USER_POOL_ID"]
    cognito = boto3.client("cognito-idp")
    try:
        if not is_admin(cognito, pool, actor):
            return _resp(403, {"error": "admin_access_required"})
        acting_user = cognito.admin_get_user(UserPoolId=pool, Username=actor)
        if not acting_user["Enabled"] or not any(
            attr["Name"] == "sub" and attr["Value"] == claims["sub"]
            for attr in acting_user.get("UserAttributes", [])
        ):
            return _resp(403, {"error": "admin_access_required"})
        route = event.get("routeKey")
        if route == "GET /admin/access":
            return _resp(200, {"admin": True})
        if route != "POST /admin/users":
            return _resp(404, {"error": "unknown_action"})

        raw = event.get("body")
        if not isinstance(raw, str) or len(raw) > 1024 or event.get("isBase64Encoded"):
            return _resp(400, {"error": "invalid_request"})
        try:
            body = json.loads(raw)
        except (ValueError, RecursionError):
            return _resp(400, {"error": "invalid_request"})
        if not isinstance(body, dict):
            return _resp(400, {"error": "invalid_request"})
        email = body.get("email")
        if not isinstance(email, str) or len(email) > 254 or not EMAIL.fullmatch(email):
            return _resp(400, {"error": "invalid_email"})
        action = body.get("action")
        if action == "invite" and set(body) == {"action", "email", "name"}:
            name = body["name"]
            if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100 or not name.isprintable():
                return _resp(400, {"error": "invalid_name"})
            table = boto3.resource("dynamodb").Table(os.environ["PROFILES_TABLE"])
            return invite(cognito, pool, table, email, name.strip())
        if action in ("grant", "revoke") and set(body) == {"action", "email"}:
            target = cognito.admin_get_user(UserPoolId=pool, Username=email)
            target_name = target["Username"]
            if action == "revoke" and target_name == actor:
                return _resp(409, {"error": "cannot_revoke_own_access"})
            if action == "grant" and (not target["Enabled"] or target["UserStatus"] != "CONFIRMED"):
                return _resp(409, {"error": "user_must_complete_sign_in"})
            operation = cognito.admin_add_user_to_group if action == "grant" else cognito.admin_remove_user_from_group
            operation(UserPoolId=pool, Username=target_name, GroupName=ADMIN_GROUP)
            return _resp(200, {"status": "access_updated"})
        return _resp(400, {"error": "invalid_request"})
    except cognito.exceptions.UserNotFoundException:
        return _resp(404, {"error": "account_not_found"})
    except ClientError:
        return _resp(503, {"error": "user_management_unavailable"})
