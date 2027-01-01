"""Authorization codes: a game asks the emulator for a code (command 42), gives it to its maker's own server, and that server asks here whose it is.
No game's server does so with ours by itself: this is for who runs such a server next to this one.

  POST /2.0/oauth/token            the code for an access token, client name and password as HTTP Basic or in the form
  GET  /2.0/oauth/token/<token>    whose token it is, for the same client
  GET  /vl/api/v1/s2s/users/me/info    the same with the token as Bearer"""
import base64
import json
import secrets
import time
import urllib.parse

CODE_SECONDS, TOKEN_SECONDS, MOST_CODES = 300, 3599, 16


def no(status, error, why, code=0):
    return status, "application/json", json.dumps({"error": error, "error_description": why, **({"error_code": code} if code else {})}).encode()


class Codes:
    def __init__(self, net):
        self.net, self.codes, self.tokens = net, {}, {}        # code or token -> (player, client, scope, until)

    def tidy(self):
        now = time.time()
        self.codes, self.tokens = ({k: v for k, v in d.items() if v[3] > now} for d in (self.codes, self.tokens))

    def make(self, base, client, scope):
        """a code, or None when this player has too many that nobody used"""
        self.tidy()
        if sum(v[0] == base for v in self.codes.values()) >= MOST_CODES:
            return None
        code = secrets.token_urlsafe(24)
        self.codes[code] = base, client, scope, time.time() + CODE_SECONDS
        return code

    def forget(self, base):
        self.codes, self.tokens = ({k: v for k, v in d.items() if v[0] != base} for d in (self.codes, self.tokens))

    def client(self, head, form):
        kind, _, value = head.get("authorization", "").partition(" ")
        if kind.lower() == "basic":
            try:
                return base64.b64decode(value.strip()).decode("utf-8").partition(":")[0]
            except ValueError:
                return ""
        return form.get("client_id", "")

    def answer(self, method, target, head, body):
        """(status, kind, body), or None when this address is not one of these"""
        path, _, query = target.partition("?")
        self.tidy()
        if path == "/vl/api/v1/s2s/users/me/info" and method == "GET":
            kind, _, token = head.get("authorization", "").partition(" ")
            got = self.tokens.get(token.strip()) if kind.lower() == "bearer" else None
            if not got:
                return 401, "application/json", b'{"error": {"code": 3174913, "message": "Unauthorized"}}'
            return 201, "application/json", json.dumps({"accountId": got[0], "onlineId": self.net.store.name(got[0]), "language": "en", "region": "us", "communityDomain": "a0",
                                                        "subaccount": False, "parentalControl": {"RestrictChat": False, "RestrictUGM": False, "RestrictStoreContent": False}}).encode()
        if path == "/2.0/oauth/token" and method == "POST":
            return self.redeem(query, head, body)
        if path.startswith("/2.0/oauth/token/") and method == "GET":
            client, got = self.client(head, {}), self.tokens.get(path[17:])
            if not client:
                return no(401, "invalid_client", "Client credentials are missing", 4161)
            if not got or got[1] != client:
                return no(400, "invalid_token", "Token not found")
            return 200, "application/json", json.dumps({
                "scopes": got[2], "expiration": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(got[3])), "user_id": got[0], "client_id": client, "duid": "", "device_type": "PS4",
                "is_sub_account": False, "online_id": self.net.store.name(got[0]), "country_code": "US", "language_code": "en"}).encode()
        return None

    def redeem(self, query, head, body):
        if query:
            return no(400, "invalid_request", "Query parameters not allowed for POST", 4130)
        try:
            form = dict(urllib.parse.parse_qsl(body[:8192].decode("utf-8"), max_num_fields=20))
        except ValueError:
            return no(400, "invalid_request", "Parameter is malformed", 4099)
        if form.get("grant_type") != "authorization_code":
            return no(400, "unsupported_grant_type" if form.get("grant_type") else "invalid_request", "grant_type has to be authorization_code", 4152)
        client = self.client(head, form)
        if not client:
            return no(401, "invalid_client", "Client credentials are missing", 4161)
        for name in ("code", "redirect_uri"):
            if not form.get(name):
                return no(400, "invalid_request", "Mandatory parameter '%s' is missing" % name, 4098)
        if form["redirect_uri"] != "orbis://games":
            return no(400, "redirect_uri_mismatch", "Redirect URI mismatch")
        got = self.codes.pop(form["code"], None)          # works once
        if not got or got[1] != client:
            return no(400, "invalid_grant", "Bad Request")
        token = secrets.token_urlsafe(32)
        self.tokens[token] = got[0], client, got[2], time.time() + TOKEN_SECONDS
        return 200, "application/json", json.dumps({"access_token": token, "token_type": "bearer", "expires_in": TOKEN_SECONDS, "scope": got[2]}).encode()
