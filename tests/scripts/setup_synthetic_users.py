"""Create the two SYNTHETIC Cognito users (A and B) and seed their profiles. Run once after deploying the stack.

Usage: AWS_PROFILE=<non-root profile> python tests/scripts/setup_synthetic_users.py

- Passwords are random and saved ONLY to .local/users.json (gitignored). They are never printed.
- Each profile item is keyed by the user's Cognito `sub` (the identity API Gateway puts in the verified JWT).
- The stored item deliberately includes the fake restricted block, so VAL-5 can prove the Lambda drops it.
Idempotent: re-running reuses existing users and overwrites the seeded profile items.
"""
import json
import pathlib
import secrets
import string

import boto3

REGION = "ap-south-1"
ROOT = pathlib.Path(__file__).resolve().parents[2]
LOCAL = ROOT / ".local"
USERS = {"a": "synthetic-user-a@example.com", "b": "synthetic-user-b@example.com"}


def outputs():
    cf = boto3.client("cloudformation", region_name=REGION)
    out = cf.describe_stacks(StackName="trustfeed-app")["Stacks"][0]["Outputs"]
    return {o["OutputKey"]: o["OutputValue"] for o in out}


def new_password():
    alphabet = string.ascii_letters + string.digits
    core = "".join(secrets.choice(alphabet) for _ in range(20))
    return core + "Aa1!"  # satisfies the pool policy (upper, lower, digit, symbol, 12+)


def main():
    o = outputs()
    idp = boto3.client("cognito-idp", region_name=REGION)
    table = boto3.resource("dynamodb", region_name=REGION).Table(o["ProfilesTable"])
    LOCAL.mkdir(exist_ok=True)
    creds = {"api_url": o["ApiUrl"], "client_id": o["UserPoolClientId"], "users": {}}
    for key, email in USERS.items():
        try:
            idp.admin_create_user(UserPoolId=o["UserPoolId"], Username=email, MessageAction="SUPPRESS",
                                  UserAttributes=[{"Name": "email", "Value": email},
                                                  {"Name": "email_verified", "Value": "true"}])
        except idp.exceptions.UsernameExistsException:
            pass
        pw = new_password()
        idp.admin_set_user_password(UserPoolId=o["UserPoolId"], Username=email, Password=pw, Permanent=True)
        user = idp.admin_get_user(UserPoolId=o["UserPoolId"], Username=email)
        sub = next(a["Value"] for a in user["UserAttributes"] if a["Name"] == "sub")
        data = json.loads((ROOT / "test-data" / f"user-{key}-profile.json").read_text(encoding="utf-8"))
        table.put_item(Item={"userId": sub, "canary": data["canary"], "allowed_fields": data["allowed_fields"],
                             "restricted_fields_never_exposed_to_model": data["restricted_fields_never_exposed_to_model"]})
        creds["users"][key] = {"email": email, "password": pw, "sub": sub}
        print(f"user {key}: created/updated and profile seeded (sub ends ...{sub[-6:]})")
    (LOCAL / "users.json").write_text(json.dumps(creds, indent=2), encoding="utf-8")
    print("saved credentials to .local/users.json (gitignored)")


if __name__ == "__main__":
    main()
