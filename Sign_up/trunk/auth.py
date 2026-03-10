import json

from rest_framework.response import Response
from rest_framework.authentication import BaseAuthentication

from . import models
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.permissions import BasePermission
from rest_framework.throttling import SimpleRateThrottle
from rest_framework_jwt.settings import api_settings
import requests
from rest_framework.exceptions import PermissionDenied

jwt_decode_handler = api_settings.JWT_DECODE_HANDLER
jwt_get_username_from_payload = api_settings.JWT_PAYLOAD_GET_USERNAME_HANDLER


class InvalidTokenError(Exception):
    pass


# 登录认证
class LoginAuth(BaseAuthentication):
    def authenticate(self, request):
        jwt_value = request.META.get('HTTP_AUTHORIZATION')
        if not jwt_value:
            return None
        try:
            payload = jwt_decode_handler(jwt_value)
            user_data = models.UserProToken.objects.filter(current_token=jwt_value).first()
            if user_data is None:
                raise ValueError("499")
        except Exception:
            raise AuthenticationFailed('499')
            # return Response({"code": 'token错误'})
        user = models.UserInfo.objects.filter(id=payload['user_id']).first()
        # user = models.UserInfo.objects.using('info').filter(id=payload['user_id']).first()
        return user, jwt_value


# 频率认证
class MyThrottling(SimpleRateThrottle):
    scope = 'show_1m_20'

    def get_cache_key(self, request, view):
        return request.user.id


class MyThrottlingIP(SimpleRateThrottle):
    scope = 'show_1m_20'

    def get_cache_key(self, request, view):
        ident = self.get_ident(request)
        return self.cache_format % {
            'scope': self.scope,
            'ident': ident
        }
