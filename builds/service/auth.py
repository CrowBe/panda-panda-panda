"""Verify provider-issued OAuth access tokens; Panda never issues credentials."""

from dataclasses import dataclass
import os
from pathlib import Path
import time
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.serialization import load_pem_public_key
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from fastapi import HTTPException
import jwt


SCOPES = ('read', 'edit', 'share', 'fork', 'export')


def unauthorized():
    return HTTPException(401, 'Sign in again', headers={'WWW-Authenticate': 'Bearer'})


@dataclass(frozen=True)
class Actor:
    issuer: str
    subject: str
    scopes: frozenset[str]
    expires_at: int

    def require(self, issuer, permission):
        if issuer != self.issuer or time.time() >= self.expires_at:
            raise unauthorized()
        if not {'read', permission} <= self.scopes:
            raise HTTPException(403, 'Missing project scope')


@dataclass(frozen=True)
class OAuth:
    issuer: str
    audience: str
    client_id: str
    authorize_url: str
    token_url: str
    redirect_uri: str
    public_key: RSAPublicKey

    def __post_init__(self):
        for url in (self.issuer, self.authorize_url, self.token_url, self.redirect_uri):
            parsed = urlsplit(url)
            if parsed.scheme != 'https' or not parsed.hostname or parsed.fragment or parsed.username:
                raise ValueError('Configure HTTPS provider and callback URLs')
        if urlsplit(self.redirect_uri).path != '/callback' or urlsplit(self.redirect_uri).query:
            raise ValueError('Register /callback on the project origin')
        if not self.audience or not self.client_id or self.audience == self.client_id:
            raise ValueError('Configure a dedicated API audience distinct from the browser client')
        if not isinstance(self.public_key, RSAPublicKey) or self.public_key.key_size < 2048:
            raise ValueError('Configure the provider RSA signing public key')

    @classmethod
    def from_env(cls):
        env = os.environ
        return cls(env['PANDA_ISSUER'], env['PANDA_AUDIENCE'], env['PANDA_CLIENT_ID'],
                   env['PANDA_AUTHORIZE_URL'], env['PANDA_TOKEN_URL'], env['PANDA_REDIRECT_URI'],
                   load_pem_public_key(Path(env['PANDA_PUBLIC_KEY']).read_bytes()))

    def browser_config(self):
        return dict(client_id=self.client_id, audience=self.audience, authorize_url=self.authorize_url,
                    token_url=self.token_url, redirect_uri=self.redirect_uri,
                    scope=' '.join('panda:' + name for name in SCOPES))

    def verify(self, token: str) -> Actor:
        try:
            claims = jwt.decode(token, self.public_key, algorithms=['RS256'], issuer=self.issuer,
                                audience=self.audience, options={'require': ['sub', 'exp', 'scope']})
        except (jwt.InvalidTokenError, TypeError, ValueError, OverflowError):
            raise unauthorized() from None
        if (not claims['sub'] or type(claims['exp']) is not int or not isinstance(claims['scope'], str)):
            raise unauthorized()
        scopes = frozenset(name for name in SCOPES if 'panda:' + name in claims['scope'].split())
        return Actor(self.issuer, claims['sub'], scopes, claims['exp'])
