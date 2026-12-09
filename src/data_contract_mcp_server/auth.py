from __future__ import annotations

from typing import Optional

import requests


class AtlasAuthFactory:
    """Build an authenticated requests.Session for Apache Atlas behind Knox.

    Priority order:
      1. Raw cookie string (KNOX_COOKIE)       — e.g. hadoop-jwt=<token>
      2. Knox JWT token (KNOX_TOKEN)            — set as hadoop-jwt cookie
      3. Basic auth (ATLAS_USER + ATLAS_PASS) — Knox proxies credentials through

    CDP token topology example:
      ATLAS_GATEWAY_URL=https://<host>/<topology>/cdp-proxy-token/atlas/api/atlas/
      KNOX_TOKEN=<jwt from KnoxSSO / CDP UI>
    """

    def __init__(
        self,
        user: Optional[str],
        password: Optional[str],
        knox_token: Optional[str] = None,
        knox_cookie: Optional[str] = None,
        verify: bool | str = True,
    ):
        self.user = user
        self.password = password
        self.knox_token = knox_token
        self.knox_cookie = knox_cookie
        self.verify = verify

    def build_session(self) -> requests.Session:
        session = requests.Session()
        session.verify = self.verify
        session.headers.update(
            {
                "Accept": "application/json",
                "Content-Type": "application/json",
            }
        )

        if self.knox_cookie:
            session.headers["Cookie"] = self.knox_cookie
            return session

        if self.knox_token:
            # cdp-proxy-token topology expects Authorization: Bearer <jwt>
            session.headers["Authorization"] = f"Bearer {self.knox_token}"
            session.headers["Cookie"] = f"hadoop-jwt={self.knox_token}"
            return session

        if self.user and self.password:
            session.auth = (self.user, self.password)
            return session

        raise ValueError(
            "Set KNOX_TOKEN or KNOX_COOKIE (cdp-proxy-token), or ATLAS_USER and ATLAS_PASS."
        )
