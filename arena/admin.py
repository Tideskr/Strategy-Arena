from jwt import PyJWKClient, decode
from jwt.exceptions import InvalidTokenError, PyJWKClientConnectionError, PyJWKClientError


class AdminAccess:
    def __init__(self, issuer, audience, email, origin, password_user):
        self.issuer = issuer.rstrip('/')
        self.audience = audience
        self.email = email.lower()
        self.origin = origin.rstrip('/')
        self.password_user = password_user
        self.keys = PyJWKClient(self.issuer + '/cdn-cgi/access/certs', timeout=5)

    def authenticate(self, token, proxied_user):
        if proxied_user and proxied_user == self.password_user:
            return self.password_user
        if not token:
            raise PermissionError()
        try:
            key = self.keys.get_signing_key_from_jwt(token)
            claims = decode(token, key, algorithms=['RS256'], issuer=self.issuer, audience=self.audience,
                            options={'require': ['exp', 'iat', 'iss', 'aud', 'email']})
        except PyJWKClientConnectionError:
            raise
        except (InvalidTokenError, PyJWKClientError):
            raise PermissionError() from None
        email = claims['email']
        if not isinstance(email, str) or email.lower() != self.email:
            raise PermissionError()
        return self.email
