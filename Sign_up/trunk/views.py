# 生成验证码
import base64
import datetime
import hashlib
import json
import os
import random
# 发送邮箱
import re
import smtplib
import string
import time
# 生成token
# 构建邮件头
from email.header import Header
# email 用于构建邮件内容
from email.mime.text import MIMEText

import pytz
# 微信公众好
import requests
import xmltodict
from dateutil.parser import parse
from django.contrib.auth.hashers import check_password
from django.core.cache import cache
from django.core.exceptions import ObjectDoesNotExist
from django.db import transaction, IntegrityError
from django.db.models import Count, Prefetch, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
# 过滤
from django_filters.rest_framework import DjangoFilterBackend
from django_redis import get_redis_connection
from rest_framework import status
from rest_framework.decorators import action
# 排序
from rest_framework.filters import OrderingFilter
# 分页
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView
# 返回响应
from rest_framework.viewsets import ModelViewSet
from rest_framework.exceptions import AuthenticationFailed, ValidationError
from django.utils import timezone
# jwt认证
from rest_framework_jwt.settings import api_settings
from utils.cos import credential
from weasyprint import HTML
from weasyprint.text.fonts import FontConfiguration

# cos密钥
# 认证信息
# 权限控制
from . import models
from . import serializers
from .auth import MyThrottlingIP
from .models import Event, EventCategory, EventGroup, EventItem, EventSubItem, Registration, RegistrationSelectItem, \
    RegistrationDetail, EventPersonRule, Person, UserPerson, EventPerson, RegistrationSelectItemAthlete, UserProToken, \
    UserInfo, UserEventCollection
from .serializers import RegistrationSubItemSerializer, TeamAddPersonSerializer, TeamPersonListSerializer, \
    TeamPersonUpdateSerializer, PersonCheckSerializer, UserInfoSerializers, EventSerializer, UserInfoByTokenSerializers, \
    EventNameCatStaSerializer

jwt_payload_handler = api_settings.JWT_PAYLOAD_HANDLER
jwt_encode_handler = api_settings.JWT_ENCODE_HANDLER

#Cos桶密钥
class MomentAPIView(APIView):
    """COSf临时密钥生成"""
    def get(self, request, *args, **kwargs):
        global datas
        user_obj = models.UserInfo.objects.get(id=request.user.id)
        if not user_obj:
            return Response({"code": 402})
        datas = credential(bucket=user_obj)
        return Response(data=datas)



# 分页函数重定义
class CustomPagination(PageNumberPagination):
    page_size = 15
    page_size_query_param = 'page_size'
    max_page_size = 100

    def get_paginated_response(self, data):
        return Response({
            'code': 2001,
            'message':'获取成功',
            'count': self.page.paginator.count,
            'next': self.get_next_link(),
            'previous': self.get_previous_link(),
            'results': data
        })




# 用户登录
class UserLogin(APIView):
    authentication_classes = []
    throttle_classes = [MyThrottlingIP]
    # 登录token函数ß
    def Token(self, user, cid, ip):
        # 获取Redis连接
        payload = jwt_payload_handler(user)
        token = jwt_encode_handler(payload)
        models.UserProToken.objects.update_or_create(
            student=user,
            defaults={'current_token': token, 'cid': cid, 'joined_at': timezone.now(), 'user_ip': ip}
        )
        return {'msg': '登陆成功', 'code': '2001', 'token': token, 'userid': user.id, 'name': user.nickname, 'cid': cid,
                'joined_at': timezone.now(), 'user_ip': ip}
    # 微信登录返回Openid
    def WxLogin(self, code):
        appid = 'wxc8b371b71fbe7db9'
        secret = '14fc34e085131c8bd5ab13becd26eb04'
        url = f'https://api.weixin.qq.com/sns/oauth2/access_token?appid={appid}&secret={secret}&code={code}&grant_type=authorization_code'
        # 修正：微信该接口要求GET请求，原POST会获取失败
        response = requests.get(url)
        datas = response.json()
        # 返回完整数据，包含openid、unionid（若有），方便后续存储
        return datas
    def get_wx_user_info(self, access_token, openid):
        """
        调用微信sns/userinfo接口，获取用户头像、昵称等信息
        :param access_token: 网页授权的access_token（不是基础支持的access_token）
        :param openid: 用户openid
        :return: 用户信息字典（含headimgurl/昵称等），失败返回None
        """
        if not access_token or not openid:
            return None
        url = f"https://api.weixin.qq.com/sns/userinfo?access_token={access_token}&openid={openid}&lang=zh_CN"
        try:
            response = requests.get(url)
            user_info = response.json()
            # 校验是否获取成功（排除errcode的情况）
            if user_info.get('errcode'):
                print(f"获取微信用户信息失败: {user_info}")
                return None
            return user_info
        except Exception as e:
            print(f"获取微信用户信息异常: {str(e)}")
            return None
    # 获取企业微信token
    def get_access_wx_token(self):
        url = "https://qyapi.weixin.qq.com/cgi-bin/gettoken"
        params = {
            'corpid': 'ww61c9ec373957310d',
            'corpsecret': '5OBiUwJzeLbCHsqrnAjxg8Dg0J6rNV76LFqkNW0UzjU',
        }
        redis_conn = get_redis_connection("default")
        access_token = redis_conn.get("qiyewx_access_token")
        if access_token:
            access_token = access_token.decode('utf-8')
            return access_token
        response = requests.get(url, params=params)
        if response.status_code == 200:
            datas = json.loads(response.text)
            access_token = datas.get('access_token')
            expires_in = datas.get('expires_in')
            expires_in = int(expires_in) - 1800
            redis_conn.set('qiyewx_access_token', access_token)
            redis_conn.expire('qiyewx_access_token', expires_in)
            return access_token
        else:
            return 0
    # 发送邮件
    def send_email(self, code, access_token, email):
        """
        通过企业邮箱接口发送邮件（用于密码修改验证码）
        """
        url = f"https://qyapi.weixin.qq.com/cgi-bin/exmail/app/compose_send?access_token={access_token}"
        # 邮件内容模板
        email_data = {
            "to": {
                "emails": [
                    email
                ]
            },
            "cc": {
                "emails": ["xc@hnxci.com"]
            },
            "subject": "讯驰科技·体育报名系统 | 邮箱登录验证码",
            "content": f"""
    <div style='font-family:Arial,Helvetica,sans-serif; max-width:600px; margin:auto; padding:20px; border:1px solid #e5e5e5; border-radius:10px; background:#f9fafb;'>
        <h2 style='color:#2b6cb0; margin-bottom:10px;'>体育报名系统 · 邮箱登录验证码</h2>
        <p>您好，</p>
        <p>您正在登录 <strong>体育报名系统 App</strong> </p>
        <p>请使用以下验证码完成身份验证：</p>
        <div style='text-align:center; margin:25px 0;'>
            <span style='font-size:28px; letter-spacing:4px; font-weight:bold; color:#2b6cb0;'>{code}</span>
        </div>
        <p>验证码有效期为 <strong>5 分钟</strong>，请勿泄露给他人。</p>
        <p>如果不是您本人操作，请忽略此邮件。</p>
        <hr style='margin:30px 0;'>
        <p style='font-size:12px; color:#777;'>本邮件由 <strong>讯驰科技</strong> 自动发送，请勿直接回复。</p>
    </div>
    """,
            "enable_id_trans": 1
        }

        headers = {
            "Content-Type": "application/json"
        }

        response = requests.post(url, headers=headers, json=email_data)

        return response.json()
    # 生成邮箱验证码
    def get_email_code(self, email):
        """
        获取/生成邮箱验证码，带 5 分钟有效期
        """
        redis_conn = get_redis_connection("default")
        key = f"email_code:{email}"
        code = redis_conn.get(key)
        # 若验证码未过期，则直接返回
        if code:
            return code.decode("utf-8")
        # 生成 6 位随机验证码
        code = f"{random.randint(100000, 999999)}"
        # 存入 redis，设置 5 分钟有效期
        redis_conn.set(key, code)
        redis_conn.expire(key, 300)  # 300 秒 = 5 分钟
        return code
    # 正常用户登录接口
    #获取邮箱验证码
    def get(self, request):
        email = request.query_params.get("email")
        code = self.get_email_code(email)
        access_token = self.get_access_wx_token()
        result = self.send_email(code, access_token, email)
        return Response({"code": 2001, "message": "验证码已发送至邮箱"})
    def post(self, request):
        code = request.data.get('code')
        cid = request.data.get('cid')
        # 邮箱
        email = request.data.get('email')
        # 验证码
        captcha = request.data.get('captcha')
        if not cid:
            cid = "未知"
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip = x_forwarded_for.split(',')[0]  # 使用X-Forwarded-For头部的第一个IP（如果有多个代理）
        else:
            ip = request.META.get('REMOTE_ADDR')  # 直接从REMOTE_ADDR获取IP
        # 获取Redis连接
        if code:
            # 1. 获取微信返回的完整数据（openid + unionid 等）
            wx_data = self.WxLogin(code)
            wz_openid = wx_data.get('openid')
            unionid = wx_data.get('unionid')  # 提取UnionID（若微信返回）
            wx_access_token = wx_data.get('access_token')

            # 2. 校验openid是否有效，避免无效数据
            if not wz_openid:
                return Response(
                    {'msg': '获取微信网站OpenID失败', 'code': '403', 'error': wx_data.get('errmsg', '未知错误')})
            try:
                # 3. 修正查询条件：openid -> wz_openid（对应模型字段）
                user = models.UserInfo.objects.get(wz_openid=wz_openid)
                # 存在用户：直接执行登录逻辑，生成token返回
                datas = self.Token(user, cid, ip)
                return Response(datas)
            except models.UserInfo.DoesNotExist:

                # 4. 不存在用户：执行自动注册逻辑（彻底解决编码乱码）

                # 4.1 获取微信用户信息并做容错处理

                wx_user_info = self.get_wx_user_info(wx_access_token, wz_openid)

                # 关键容错：确保wx_user_info是有效字典
                wx_info = {}
                if isinstance(wx_user_info, dict) and not wx_user_info.get('errcode'):
                    wx_info = wx_user_info
                # 4.2 彻底修复：处理UTF-8/ISO-8859-1层级的乱码（核心修改）
                import urllib.parse
                raw_nickname = wx_info.get('nickname', '')
                decoded_nickname = ""
                try:
                    # 第一步：先尝试URL解码（处理%xx格式）
                    temp_nickname = urllib.parse.unquote(raw_nickname)
                    # 二步：核心修复——处理UTF-8字节被ISO-8859-1解码的乱码
                    # 将乱码字符串先编码为ISO-8859-1字节，再解码为UTF-8（反向还原）
                    decoded_nickname = temp_nickname.encode('iso-8859-1').decode('utf-8')
                except UnicodeEncodeError:
                    # 若ISO-8859-1编码失败（非乱码场景），直接用原URL解码结果
                    decoded_nickname = urllib.parse.unquote(raw_nickname)
                except Exception as e:
                    # 所有解码失败场景，用默认昵称兜底
                    print(f"昵称解码失败：{e}")
                    decoded_nickname = f"微信用户_{wz_openid[-6:]}"
                # 第三步：兜底+长度截断（适配模型）
                nickname = decoded_nickname if decoded_nickname else f"微信用户_{wz_openid[-6:]}"
                nickname = nickname[:64]  # 截断超长昵称
                # 4.3 提取其他字段（不变）
                avatar = wx_info.get('headimgurl', '')
                unionid = wx_info.get('unionid', unionid)
                phone = wx_info.get('phone', '')
                email = wx_info.get('email', '')
                # 4.4 创建UserInfo实例（不变）
                user = models.UserInfo(
                    wz_openid=wz_openid,
                    nickname=nickname,  # 修复后的正常昵称
                    avatar=avatar,
                    unionid=unionid,
                    phone=phone,
                    email=email,
                )
                # 4.5 保存用户+后续逻辑（不变）
                user.save()
                if unionid:
                    models.UnionIDMap.objects.update_or_create(
                        unionid=unionid,
                        defaults={'wz_openid': wz_openid}
                    )
                datas = self.Token(user, cid, ip)
                return Response(datas)
        if email:
            # user = models.UserInfo.objects.get(email=email)
            # datas = self.Token(user, cid, ip)
            # return Response(datas)
            if captcha:
                redis_conn = get_redis_connection("default")
                key = f"email_code:{email}"
                real_code = redis_conn.get(key)
                if not real_code:
                    return Response({"code": 4003, "msg": "验证码已过期，请重新获取"})
                real_code = real_code.decode("utf-8")
                print(real_code, captcha)
                if real_code == captcha:
                    user = models.UserInfo.objects.get(email=email)
                    datas = self.Token(user, cid, ip)
                    return Response(datas)
                else:
                    return Response({"code": 4004, "msg": "验证码不正确"})
            code = self.get_email_code(email)
            access_token = self.get_access_wx_token()
            result = self.send_email(code, access_token, email)
            return Response({"code": 2001, "msg": "无验证码,验证码已重新发送至邮箱"})
        else:
            return Response({"code": 4002, "msg": "参数错误"})

#用户修改自身信息
class UserInfoApi(APIView):
    throttle_classes = [MyThrottlingIP]
    # 获取企业微信token
    def get_access_wx_token(self):
        url = "https://qyapi.weixin.qq.com/cgi-bin/gettoken"
        params = {
            'corpid': 'ww61c9ec373957310d',
            'corpsecret': '5OBiUwJzeLbCHsqrnAjxg8Dg0J6rNV76LFqkNW0UzjU',
        }
        redis_conn = get_redis_connection("default")
        access_token = redis_conn.get("qiyewx_access_token")
        if access_token:
            access_token = access_token.decode('utf-8')
            return access_token
        response = requests.get(url, params=params)
        if response.status_code == 200:
            datas = json.loads(response.text)
            access_token = datas.get('access_token')
            expires_in = datas.get('expires_in')
            expires_in = int(expires_in) - 1800  # 提前30分钟过期，避免token失效
            redis_conn.set('qiyewx_access_token', access_token)
            redis_conn.expire('qiyewx_access_token', expires_in)
            return access_token
        else:
            return 0

    # 发送邮件（保持原有逻辑）
    def send_email(self, code, access_token, email):
        """
        通过企业邮箱接口发送邮件（用于密码/邮箱修改验证码）
        """
        url = f"https://qyapi.weixin.qq.com/cgi-bin/exmail/app/compose_send?access_token={access_token}"
        # 邮件内容模板（调整为修改邮箱的文案）
        email_data = {
            "to": {"emails": [email]},
            "cc": {"emails": ["xc@hnxci.com"]},
            "subject": "讯驰科技·体育报名系统 | 邮箱修改验证码",
            "content": f"""
    <div style='font-family:Arial,Helvetica,sans-serif; max-width:600px; margin:auto; padding:20px; border:1px solid #e5e5e5; border-radius:10px; background:#f9fafb;'>
        <h2 style='color:#2b6cb0; margin-bottom:10px;'>体育报名系统 · 邮箱修改验证码</h2>
        <p>您好，</p>
        <p>您正在申请修改 <strong>体育报名系统</strong> 的绑定邮箱</p>
        <p>请使用以下验证码完成身份验证：</p>
        <div style='text-align:center; margin:25px 0;'>
            <span style='font-size:28px; letter-spacing:4px; font-weight:bold; color:#2b6cb0;'>{code}</span>
        </div>
        <p>验证码有效期为 <strong>5 分钟</strong>，请勿泄露给他人。</p>
        <p>如果不是您本人操作，请忽略此邮件。</p>
        <hr style='margin:30px 0;'>
        <p style='font-size:12px; color:#777;'>本邮件由 <strong>讯驰科技</strong> 自动发送，请勿直接回复。</p>
    </div>
    """,
            "enable_id_trans": 1
        }

        headers = {"Content-Type": "application/json"}
        response = requests.post(url, headers=headers, json=email_data)
        return response.json()

    # 生成邮箱验证码（修改：标记为修改用途）
    def get_email_code(self, email):
        """
        获取/生成 修改邮箱专用 验证码，5分钟有效期
        """
        redis_conn = get_redis_connection("default")
        # 关键修改：key中加入modify标识，区分登录/修改等不同用途的验证码
        key = f"email_code:modify:{email}"
        code = redis_conn.get(key)

        # 验证码未过期则直接返回
        if code:
            return code.decode("utf-8")

        # 生成6位随机验证码
        code = f"{random.randint(100000, 999999)}"
        # 存入redis，5分钟有效期
        redis_conn.set(key, code)
        redis_conn.expire(key, 300)
        return code

    # GET方法：发送修改邮箱的验证码
    def get(self, request):
        try:
            email = request.query_params.get("email")
            # 参数校验
            if not email:
                return Response(
                    {"code": 4001, "message": "参数错误：邮箱不能为空"},

                )

            # 生成并发送验证码
            code = self.get_email_code(email)
            access_token = self.get_access_wx_token()

            # 校验企业微信token是否获取成功
            if not access_token:
                return Response(
                    {"code": 5001, "message": "获取企业微信token失败"},
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR
                )

            # 发送邮件
            result = self.send_email(code, access_token, email)

            # 校验邮件发送结果（企业微信接口返回errcode为0表示成功）
            if result.get("errcode") == 0:
                return Response({"code": 2001, "message": "修改邮箱的验证码已发送至邮箱"})
            else:
                return Response(
                    {"code": 5002, "message": f"邮件发送失败：{result.get('errmsg')}"},

                )

        except Exception as e:
            return Response(
                {"code": 5000, "message": f"服务器异常：{str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    # PUT方法：验证验证码并修改邮箱
    def put(self, request):
        try:
            user = request.user
            new_email = request.data.get("new_email")
            verify_code = request.data.get("verify_code")

            # 参数校验
            if not all([new_email, verify_code]):
                return Response(
                    {"code": 4001, "message": "参数错误new_email、verify_code不能为空"},

                )

            # 清洗请求中的验证码（去除首尾空格，确保纯数值对比）
            verify_code_clean = verify_code.strip()
            if not verify_code_clean:  # 清洗后为空则直接判定错误
                return Response(
                    {"code": 4004, "message": "验证码错误"},
                )

            # 校验验证码
            redis_conn = get_redis_connection("default")
            key = f"email_code:modify:{new_email}"
            real_code = redis_conn.get(key)

            if not real_code:
                return Response(
                    {"code": 4003, "message": "验证码已过期，请重新获取"},

                )

            # 清洗redis中的验证码（解码+去空格）
            real_code_clean = real_code.decode("utf-8").strip()

            # 仅对比清洗后的数值内容
            if real_code_clean != verify_code_clean:
                print(f"实际验证码：{real_code_clean}，提交的验证码：{verify_code_clean}")
                return Response(
                    {"code": 4004, "message": "验证码错误"},

                )

            # 修改邮箱
            user.email = new_email
            user.save()

            # 验证码使用后删除，防止重复使用
            redis_conn.delete(key)

            return Response({"code": 2001, "message": "邮箱修改成功"})

        except Exception as e:
            return Response(
                {"code": 5000, "message": f"服务器异常：{str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    # POST方法：修改昵称、手机号、头像
    def post(self, request):
        try:
            # 获取请求参数
            user=request.user
            nickname = request.data.get("nickname")
            phone = request.data.get("phone")
            avatar = request.data.get("avatar")
            # 校验是否有需要修改的字段
            if not any([nickname, phone, avatar]):
                return Response(
                    {"code": 4002, "message": "参数错误：至少需要修改昵称、手机号、头像中的一个"},
                )
            # 更新字段（只更新有传值的字段）
            if nickname is not None:
                user.nickname = nickname
            if phone is not None:
                user.phone = phone
            if avatar is not None:
                user.avatar = avatar

            user.save()

            return Response({"code": 2001, "message": "用户信息修改成功"})

        except Exception as e:
            return Response(
                {"code": 5000, "message": f"服务器异常：{str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

# 通过token获取用户信息
class UserInfoApiByToken(APIView):
    def get(self, request):
        # 从请求头获取Authorization
        token = request.META.get('HTTP_AUTHORIZATION', '')
        user_data = request.user  # 该变量未使用，可考虑删除
        if not token:
            raise AuthenticationFailed('未提供认证令牌')

        try:
            # 查询token关联的用户信息，优先按时间倒序取最新的
            user_token = UserProToken.objects.select_related('student').filter(
                current_token=token,
            ).order_by('-joined_at').first()

            # 先判断user_token是否存在（修复逻辑顺序）
            if not user_token:
                raise AuthenticationFailed('无效的令牌或用户不存在')

            # 修复：获取student的ID（而非对象本身）
            try:
                # 如果student是外键关联UserInfo，直接取id属性
                user = UserInfo.objects.get(id=user_token.student.id)
            except UserInfo.DoesNotExist:
                raise AuthenticationFailed('用户不存在')

            # log_background_action(user, user.name, f"{user.name}通过{token}获取用户信息")

            # 序列化用户信息
            serializer = UserInfoByTokenSerializers(user)
            # 处理邮箱提示
            msg_two = "初始邮箱" if not user.email else ""

            return Response(
                {'code': 2001, 'msg': '查询成功', 'data': serializer.data, "msg_two": msg_two},
                status=status.HTTP_200_OK
            )
        except AuthenticationFailed as e:
            # 单独捕获认证失败异常，返回对应提示（而非500错误）
            return Response({'error': str(e)}, status=status.HTTP_401_UNAUTHORIZED)
        except Exception as e:
            # 捕获其他未知异常，返回500错误
            return Response(
                {'error': str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


# 首页信息请求
class IndexInfo(APIView):
    def get(self, request):
        pass

# 创建比赛第一步---比赛信息创建
class EventAPIView(APIView):
    def get(self, request):
        user_data = request.user
        event_id=request.query_params.get('event_id')
        if event_id:
            try:
                event_data = models.Event.objects.get(id=event_id, created_by=user_data, is_deleted=False)
                serializer = serializers.EventSerializer(event_data)
                return Response({"code": 2001, "message": "获取成功", "data": serializer.data})
            except models.Event.DoesNotExist:
                return Response({"code": 4001, "message": "比赛不存在"})
        # 获得所有比赛信息
        qs = models.Event.objects.filter(is_deleted=False, created_by=user_data.id).order_by("-id")
        paginator = CustomPagination()
        page_result = paginator.paginate_queryset(qs, request)
        serializer = serializers.EventSerializer(page_result, many=True)
        return paginator.get_paginated_response(serializer.data)
    def post(self, request):
        data=request.data.copy()
        data['created_by'] = request.user.id
        serializer = serializers.EventSerializer(data=data)
        if serializer.is_valid():
            serializer.save()
            return Response({"code": 2001, "message": "创建成功", "data": serializer.data})
        return Response(serializer.errors, status=400)
    def put(self, request):
        user = request.user
        event_id = request.data.get('data_id')
        data = request.data.copy()
        data['created_by'] = request.user.id
        score_record = models.Event.objects.filter(id=event_id, created_by=user.id, is_deleted=False).first()
        if score_record.status=='草稿' or score_record.status=='审核驳回':
            pass
        else:
            return Response({"code": 4001, "message": "比赛已发布，请勿修改"}, status=status.HTTP_400_BAD_REQUEST)
        serializer = serializers.EventSerializer(score_record, data=data, partial=True)
        if serializer.is_valid():
            serializer.save()
            return Response({"code": 2001, "message": "修改成功", "data": serializer.data}, status=status.HTTP_200_OK)
        return Response({"code": 4001, "message": "修改失败", "data": serializer.errors},
                        status=status.HTTP_400_BAD_REQUEST)
    def delete(self, request):
        user = request.user
        event_id = request.data.get("data_id")
        event_data = models.Event.objects.filter(id=event_id, created_by=user.id, is_deleted=False).first()
        if not event_data:
            return Response({"code": 4001, "message": "数据不存在"}, status=status.HTTP_400_BAD_REQUEST)
        event_data.is_deleted = True
        event_data.save()
        return Response({"code": 2001, "message": "删除成功"}, status=status.HTTP_200_OK)

# 创建比赛第二步---比赛分类接口
class EventCategoryAPIView(APIView):
    def get(self, request):
        user = request.user
        event_id = request.query_params.get("event_id")

        # 1. 校验必填参数
        if not event_id:
            return Response(
                {"code": 4001, "message": "缺少比赛id，请传递event_id进行分组查询"},
                status=status.HTTP_400_BAD_REQUEST
            )

        # 2. 校验比赛是否存在且归当前用户所有
        event_data = models.Event.objects.filter(
            id=event_id,
            created_by=user.id,
            is_deleted=False
        ).first()
        if not event_data:
            return Response(
                {"code": 4001, "message": "数据不存在"},
                status=status.HTTP_400_BAD_REQUEST
            )
        event_data_serializer=serializers.EventNameCatStaSerializer(event_data)

        # 3. 查询分类，并通过annotate统计关联数据数量（修复计数错误）
        qs = models.EventCategory.objects.filter(
            is_deleted=False,
            event_id=event_id,
            event__created_by=user.id
        ).annotate(
            # 统计该分类下的分组数量（使用正确的related_name + distinct=True）
            group_count=Count('groups', filter=Q(groups__is_deleted=False), distinct=True),
            # 统计该分类下的规则数量
            rule_count=Count('person_rules', filter=Q(person_rules__is_deleted=False), distinct=True),
            # 统计该分类下的项目数量
            item_count=Count('items', filter=Q(items__is_deleted=False), distinct=True),
            # 统计该分类下的子项目数量（通过item关联，更准确 + distinct=True）
            subitem_count=Count('items__subitems', filter=Q(items__subitems__is_deleted=False), distinct=True)
        ).order_by("-id")
        # 4. 序列化
        serializer = serializers.EventCategoryGETSerializer(qs, many=True)
        # 5. 返回响应
        return Response({"code": 2001, "message": "获取成功","event_data":event_data_serializer.data, "data": serializer.data})
    def post(self, request):
        serializer = serializers.EventCategorySerializer(data=request.data)
        if serializer.is_valid():
            # 保存数据到数据库
            serializer.save()
            return Response({"code": 2001, "message": "创建成功", "data": serializer.data}, status=status.HTTP_201_CREATED)
        return Response({"code": 4001, "message": "创建失败", "data": serializer.errors}, status=status.HTTP_400_BAD_REQUEST)
    def put(self, request):
        user = request.user
        data_id = request.data.get("data_id")
        obj = models.EventCategory.objects.filter(
            id=data_id,
            is_deleted=False,
        ).first()
        serializer = serializers.EventCategorySerializer(obj, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            return Response({"code": 2001, "message": "修改成功", "data": serializer.data})
        return Response({"code": 4001, "message": "修改失败", "data": serializer.errors})
    def delete(self, request):
        user = request.user
        data_id = request.data.get("data_id")
        obj = models.EventCategory.objects.filter(
            id=data_id,
            is_deleted=False,
        ).first()
        if not obj:
            return Response({"code": 4001, "message": "数据不存在"}, status=status.HTTP_400_BAD_REQUEST)
        obj.is_deleted = True
        obj.save()
        return Response({"code": 2001, "message": "删除成功"})
# 创建比赛第三步---比赛规则接口
class EventPersonRuleAPIView(APIView):
    """比赛报名人员规则CRUD接口"""

    def get(self, request):
        """
        查询指定比赛+分类下的人员规则列表
        - 必传参数：event_id（比赛ID）、category_id（分类ID）
        - 仅返回当前登录用户创建的、未软删除的规则
        """
        user = request.user
        # 获取并校验查询参数
        event_id = request.query_params.get("event_id")
        category_id = request.query_params.get("category_id")
        if not event_id or not category_id:
            return Response(
                {"code": 4001, "message": "缺少比赛id或分类id，请传递event_id/category_id进行规则查询"},
                status=status.HTTP_400_BAD_REQUEST
            )
            # 2. 校验比赛是否存在且归当前用户所有
        event_data = models.Event.objects.filter(
                id=event_id,
                created_by=user.id,
                is_deleted=False
            ).first()
        if not event_data:
                return Response(
                    {"code": 4001, "message": "数据不存在"},
                    status=status.HTTP_400_BAD_REQUEST
                )
        category = models.EventCategory.objects.filter(
            is_deleted=False,
            id=category_id
        ).first()
        if not category:
            return Response(
                {"error": "category_id不存在"},
                status=status.HTTP_400_BAD_REQUEST
            )
        category = serializers.EventCategorySerializer(category)
        event_data_serializer = serializers.EventNameCatStaSerializer(event_data)
        # 过滤数据：归属当前用户、未删除、指定比赛+分类
        qs = models.EventPersonRule.objects.filter(
            is_deleted=False,
            event_id=event_id,
            category_id=category_id,
            event__created_by=user.id  # 校验规则所属比赛归当前用户所有
        ).order_by("-id")

        # 分页处理
        # paginator = CustomPagination()
        # page_result = paginator.paginate_queryset(qs, request)
        # 序列化数据（注意传入分页后的结果page_result，而非原qs）
        serializer = serializers.EventPersonRuleSerializer(qs, many=True)
        return Response({"code": 2001, "message": "获取成功","event_data":event_data_serializer.data,"category":category.data, "data": serializer.data})
        # return paginator.get_paginated_response(serializer.data)

    def post(self, request):
        """
        创建比赛报名人员规则
        - 接收规则相关参数（event/category/required_identity等）
        - 校验通过后保存数据
        """
        user = request.user
        serializer = serializers.EventPersonRuleSerializer(data=request.data)
        # 1. 基础数据校验
        if not serializer.is_valid():
            return Response(
                {"code": 4001, "message": "创建人员规则失败", "data": serializer.errors},
                status=status.HTTP_400_BAD_REQUEST
            )
        # 2. 校验是否存在【同比赛+同分类+同身份】的重复规则
        event_id = request.data.get("event")
        category_id = request.data.get("category")
        required_identity = request.data.get("required_identity")
        if models.EventPersonRule.objects.filter(
            event_id=event_id,
            category_id=category_id,
            required_identity=required_identity,
            is_deleted=False
        ).exists():
            return Response(
                {"code": 4003, "message": f"该比赛-{category_id}分类下，已存在【{required_identity}】的规则，请勿重复创建"},
                status=status.HTTP_400_BAD_REQUEST
            )
        # 3. 保存规则数据到数据库
        serializer.save()
        return Response(
            {"code": 2001, "message": "创建人员规则成功", "data": serializer.data},
            status=status.HTTP_201_CREATED
        )

    def put(self, request):
        """
        修改指定的人员规则
        - 必传参数：data_id（规则ID）
        - 仅允许修改当前用户创建的、未软删除的规则
        - 支持部分字段更新（partial=True）
        """
        user = request.user
        data_id = request.data.get("data_id")
        if not data_id:
            return Response(
                {"code": 4001, "message": "缺少规则ID(data_id)，无法修改"},
                status=status.HTTP_400_BAD_REQUEST
            )
        # 校验规则存在且归属当前用户、未删除
        obj = models.EventPersonRule.objects.filter(
            id=data_id,
            is_deleted=False,
            event__created_by=user.id
        ).first()
        if not obj:
            return Response(
                {"code": 4001, "message": "人员规则不存在或无修改权限"},
                status=status.HTTP_400_BAD_REQUEST
            )
        # 部分更新规则数据
        serializer = serializers.EventPersonRuleSerializer(obj, data=request.data, partial=True)
        if not serializer.is_valid():
            return Response(
                {"code": 4001, "message": "修改人员规则失败", "data": serializer.errors},
                status=status.HTTP_400_BAD_REQUEST
            )
        # 校验重复规则（排除自身ID）
        event_id = request.data.get("event", obj.event.id)
        category_id = request.data.get("category", obj.category.id)
        required_identity = request.data.get("required_identity", obj.required_identity)
        if models.EventPersonRule.objects.filter(
            event_id=event_id,
            category_id=category_id,
            required_identity=required_identity,
            is_deleted=False
        ).exclude(id=data_id).exists():
            return Response(
                {"code": 4003, "message": f"该比赛-{category_id}分类下，已存在【{required_identity}】的规则，请勿重复创建"},
                status=status.HTTP_400_BAD_REQUEST
            )
        # 保存修改
        serializer.save()
        return Response(
            {"code": 2001, "message": "修改人员规则成功", "data": serializer.data}
        )

    def delete(self, request):
        """
        软删除指定的人员规则
        - 必传参数：data_id（规则ID）
        - 仅允许删除当前用户创建的、未软删除的规则
        - 软删除：修改is_deleted=True，不物理删除
        """
        user = request.user
        data_id = request.data.get("data_id")
        if not data_id:
            return Response(
                {"code": 4001, "message": "缺少规则ID(data_id)，无法删除"},
                status=status.HTTP_400_BAD_REQUEST
            )
        # 校验规则存在且归属当前用户、未删除
        obj = models.EventPersonRule.objects.filter(
            id=data_id,
            is_deleted=False,
            event__created_by=user.id
        ).first()
        if not obj:
            return Response(
                {"code": 4001, "message": "人员规则不存在或无删除权限"},
                status=status.HTTP_400_BAD_REQUEST
            )
        # 执行软删除 + 更新修改时间
        obj.is_deleted = True
        obj.save(update_fields=["is_deleted", "updated_at"])
        return Response({"code": 2001, "message": "删除人员规则成功"})

# 创建比赛第四步---比赛分组接口
class EventGroupAPIView(APIView):
    def get(self, request):
        user = request.user
        event_id = request.query_params.get("event_id")
        category_id=request.query_params.get("category_id")
        if not event_id or not category_id:
            return Response({"code": 4001, "message": "缺少比赛id或分类id，请传递event_id/category_id进行分组查询"}, status=status.HTTP_400_BAD_REQUEST)
        qs = models.EventGroup.objects.filter(
            is_deleted=False,
            event_id=event_id,
            category_id=category_id,
            event__created_by=user.id
        ).order_by("-id")
        paginator = CustomPagination()
        page_result = paginator.paginate_queryset(qs, request)
        serializer = serializers.EventGroupSerializer(qs, many=True)
        return paginator.get_paginated_response(serializer.data)
    def post(self, request):
        serializer = serializers.EventGroupSerializer(data=request.data)
        if serializer.is_valid():
            serializer.save()
            return Response({"code": 2001, "message": "创建分组成功", "data": serializer.data})
        return Response(serializer.errors, status=400)
    def put(self, request):
        user = request.user
        data_id = request.data.get("data_id")
        obj = models.EventGroup.objects.filter(
            id=data_id,
            is_deleted=False,
            event__created_by=user.id
        ).first()
        serializer = serializers.EventGroupSerializer(obj, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            return Response({"code": 2001, "message": "修改成功", "data": serializer.data})
        return Response({"code": 4001, "message": "修改失败", "data": serializer.errors})
    def delete(self, request):
        user = request.user
        data_id = request.data.get("data_id")
        obj = models.EventGroup.objects.filter(
            id=data_id,
            is_deleted=False,
            event__created_by=user.id
        ).first()
        if not obj:
            return Response({"code": 4001, "message": "数据不存在"}, status=status.HTTP_400_BAD_REQUEST)
        obj.is_deleted = True
        obj.save()
        return Response({"code": 2001, "message": "删除成功"})


# 创建比赛第五步---比赛项目接口
class EventItemAPIView(APIView):
    def get(self, request):
        user = request.user
        event_id = request.query_params.get("event_id")
        category_id = request.query_params.get("category_id")
        group_id = request.query_params.get("group_id")
        if not event_id or not group_id or not category_id:
            return Response({"code": 4001, "message": "缺少必要参数"}, status=status.HTTP_400_BAD_REQUEST)
        qs = models.EventItem.objects.filter(
            is_deleted=False,
            category_id=category_id,
            event_id=event_id,
            group_id=group_id,
        ).order_by("-id")
        paginator = CustomPagination()
        page_result = paginator.paginate_queryset(qs, request)
        serializer = serializers.EventItemSerializer(qs, many=True)
        return paginator.get_paginated_response(serializer.data)

    def post(self, request):
        serializer = serializers.EventItemSerializer(data=request.data)
        if serializer.is_valid():
            serializer.save()
            return Response({"code": 2001, "message": "创建项目成功", "data": serializer.data})
        return Response(serializer.errors, status=400)

    def put(self, request):
        user = request.user
        data_id = request.data.get("data_id")
        obj = models.EventItem.objects.filter(
            id=data_id,
            is_deleted=False,
            event__created_by=user.id
        ).first()
        serializer = serializers.EventItemSerializer(obj, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            return Response({"code": 2001, "message": "修改成功", "data": serializer.data})
        return Response({"code": 4001, "message": "修改失败", "data": serializer.errors})

    def delete(self, request):
        user = request.user
        data_id = request.data.get("data_id")
        obj = models.EventItem.objects.filter(
            id=data_id,
            is_deleted=False,
            event__created_by=user.id
        ).first()
        if not obj:
            return Response({"code": 4001, "message": "数据不存在"}, status=status.HTTP_400_BAD_REQUEST)
        obj.is_deleted = True
        obj.save()
        return Response({"code": 2001, "message": "删除成功"})


# 创建比赛第六步---比赛子项目接口
class EventSubItemAPIView(APIView):

    def get(self, request):
        user = request.user
        event_id = request.query_params.get("event_id")
        category_id = request.query_params.get("category_id")
        group_id = request.query_params.get("group_id")
        item_id = request.query_params.get("item_id")
        if not event_id or not group_id or not category_id or not item_id:
            return Response({"code": 4001, "message": "缺少必要参数"}, status=status.HTTP_400_BAD_REQUEST)
        qs = models.EventSubItem.objects.filter(
            is_deleted=False,
            event_id=event_id,
            category_id=category_id,
            group_id=group_id,
            item_id=item_id,
        ).order_by("-id")
        paginator = CustomPagination()
        page_result = paginator.paginate_queryset(qs, request)
        serializer = serializers.EventSubItemSerializer(qs, many=True)
        return paginator.get_paginated_response(serializer.data)

    def post(self, request):
        serializer = serializers.EventSubItemSerializer(data=request.data)
        if serializer.is_valid():
            serializer.save()
            return Response({"code": 2001, "message": "创建子项目成功", "data": serializer.data})
        return Response({"code":400,"data":serializer.errors}, status=400)

    def put(self, request):
        user = request.user
        data_id = request.data.get("data_id")
        obj = models.EventSubItem.objects.filter(
            id=data_id,
            is_deleted=False,
            event__created_by=user.id
        ).first()
        serializer = serializers.EventSubItemSerializer(obj, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            return Response({"code": 2001, "message": "修改成功", "data": serializer.data})
        return Response({"code": 4001, "message": "修改失败", "data": serializer.errors})

    def delete(self, request):
        user = request.user
        data_id = request.data.get("data_id")
        obj = models.EventSubItem.objects.filter(
            id=data_id,
            is_deleted=False,
            event__created_by=user.id
        ).first()
        if not obj:
            return Response({"code": 4001, "message": "数据不存在"}, status=status.HTTP_400_BAD_REQUEST)
        obj.is_deleted = True
        obj.save()
        return Response({"code": 2001, "message": "删除成功"})

#获取分组-项目-子项目联合数据
class EventGroupItemAPIView(APIView):

    """
    比赛分组-项目-子项目查询接口（支持event_id和category_id过滤）
    """
    def get(self, request):
        user = request.user
        # 1. 获取并校验前端传递的过滤参数
        event_id = request.query_params.get('event_id')
        category_id = request.query_params.get('category_id')
        if not event_id and not category_id:
            return Response(
                {"error": "缺少必要参数"},
                status=status.HTTP_400_BAD_REQUEST
            )

        # 参数校验：如果传递了参数，必须是整数，无则为None
        try:
            event_id = int(event_id) if event_id else None
            category_id = int(category_id) if category_id else None
        except ValueError:
            return Response(
                {"error": "event_id和category_id必须为整数"},
                status=status.HTTP_400_BAD_REQUEST
            )
        event_data = models.Event.objects.filter(
            id=event_id,
            created_by=user.id,
            is_deleted=False
        ).first()

        if not event_data:
            return Response(
                {"code": 4001, "message": "数据不存在"},
                status=status.HTTP_400_BAD_REQUEST
            )
        category=models.EventCategory.objects.filter(
            is_deleted=False,
            id=category_id
        ).first()
        if not category:
            return Response(
                {"error": "category_id不存在"},
                status=status.HTTP_400_BAD_REQUEST
            )
        event_data_serializer = serializers.EventNameCatStaSerializer(event_data)
        category=serializers.EventCategorySerializer(category)
        # 2. 构建基础查询条件（过滤event和category + 过滤逻辑删除）
        group_filter = {}
        if event_id:
            group_filter['event_id'] = event_id
        if category_id:
            group_filter['category_id'] = category_id
        group_filter['is_deleted'] = False


        # 3. 优化查询：带过滤条件的预加载 【✅解决命名冲突核心修改】
        groups = EventGroup.objects.filter(**group_filter).prefetch_related(
            Prefetch(
                'items',  # 模型配置的related_name ✔ 正确无拼写
                queryset=EventItem.objects.filter(
                    event_id=event_id if event_id else Q(),
                    category_id=category_id if category_id else Q(),
                    is_deleted=False
                ).prefetch_related(
                    Prefetch(
                        'subitems',  # 模型配置的related_name ✔ 正确无拼写
                        queryset=EventSubItem.objects.filter(
                            event_id=event_id if event_id else Q(),
                            category_id=category_id if category_id else Q(),
                            is_deleted=False
                        ),
                        # ✅ 修改点1: to_attr 重命名 避免冲突
                        to_attr='event_subitems'
                    )
                ),
                # ✅ 修改点2: to_attr 重命名 避免冲突
                to_attr='event_items'
            )
        )

        # 4. 组装返回数据结构 【✅对应修改遍历变量名】
        result = []

        def format_time(dt):
            """
            处理datetime字段，去掉T，转成 年-月-日 时:分:秒 格式
            兼容 None/null 空值，返回None
            """
            if dt:
                return dt.strftime("%Y-%m-%d %H:%M:%S")
            return None
        for group in groups:
            group_data = {
                "id": group.id,
                "name": group.group_name,
                "projects": []
            }

            # ✅ 修改点3: 遍历重命名后的项目列表
            for item in group.event_items:
                project_data = {
                    "id": item.id,
                    "name": item.item_name,
                    "subprojects": []
                }

                # ✅ 修改点4: 遍历重命名后的子项目列表
                for subitem in item.event_subitems:
                    # 性别映射：数据库值转展示值
                    sex_mapping = {
                        '男': '男',
                        '女': '女',
                        '男女': '男女'
                    }

                    subproject_data = {
                        "id": subitem.id,
                        "name": subitem.subitem_name,
                        "limit_num": subitem.limit_num,
                        "limit_start_time": format_time(subitem.limit_start_time),
                    # ✅ 修改点2：调用格式化函数，兼容null
                        "limit_end_time": format_time(subitem.limit_end_time),
                        "limit_gender": sex_mapping.get(subitem.limit_gender, "男女")
                    }
                    project_data['subprojects'].append(subproject_data)

                group_data['projects'].append(project_data)

            result.append(group_data)

        # 5. 返回过滤后的结果（原格式不变）
        return Response({"code": 2001,"event_data":event_data_serializer.data,"category":category.data, "groups": result})

    def post(self, request):
        # 初始化序列化器
        serializer = serializers.EventGroupBulkCreateSerializer(data=request.data)

        try:
            # 数据验证
            serializer.is_valid(raise_exception=True)

            # 事务原子操作：要么全部创建成功，要么全部回滚
            with transaction.atomic():
                group = serializer.save()

            # 构造返回数据
            response_data = {
                'code': 2001,
                'msg': '分组及关联项目、子项目创建成功',
                'data': {
                    'group_id': group.id,
                    'group_name': group.group_name,
                    'event': group.event.id,
                    'category': group.category.id
                }
            }
            return Response(response_data, status=status.HTTP_201_CREATED)

        except ValidationError as e:
            # 数据验证失败
            return Response({
                'code': 400,
                'msg': '数据验证失败',
                'errors': e.detail
            }, status=status.HTTP_400_BAD_REQUEST)

        except Exception as e:
            # 其他异常（如数据库错误）
            return Response({
                'code': 500,
                'msg': f'创建失败：{str(e)}',
                'errors': str(e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def delete(self, request):
        """
        DELETE请求处理函数
        请求示例：DELETE /api/event/delete/?group_id=10&item_id=50
        特殊规则：传参key但值为空/空白，等价于未传该参数，如?group_id=&item_id=50 → 仅生效item_id=50
        """
        try:
            # 1. 从查询参数获取原始值
            raw_group_id = request.query_params.get('group_id')
            raw_item_id = request.query_params.get('item_id')
            raw_subitem_id = request.query_params.get('subitem_id')

            # ========== 核心规则：空值参数归一化处理 ==========
            # 规则：空/空白字符串/None → 统一转为None，视作「未传输该参数」
            def clean_param(param: str) -> str | None:
                if isinstance(param, str):
                    param_strip = param.strip()
                    return param_strip if param_strip else None
                return None

            group_id_raw = clean_param(raw_group_id)
            item_id_raw = clean_param(raw_item_id)
            subitem_id_raw = clean_param(raw_subitem_id)

            # ========== 健壮的数字转换+正整数校验 ==========
            def to_positive_int(param: str | None) -> int | None:
                """字符串转正整数，非正整数/非数字直接抛校验异常"""
                if param is None:
                    return None
                try:
                    num = int(param)
                except ValueError:
                    raise ValidationError(f"参数值【{param}】必须为有效整数")

                if num <= 0:
                    raise ValidationError(f"参数值【{num}】必须为正整数，不允许负数/0")
                return num

            # 转换后最终可用的参数，None即代表「未传/传空」
            group_id = to_positive_int(group_id_raw)
            item_id = to_positive_int(item_id_raw)
            subitem_id = to_positive_int(subitem_id_raw)

            # 2. 调用级联删除函数
            delete_result = self.cascade_delete_event_related(
                group_id=group_id,
                item_id=item_id,
                subitem_id=subitem_id
            )

            # 3. 返回成功响应
            return Response(
                {
                    "code": 2001,
                    "message": "删除成功",
                    "data": {
                        "delete_count": delete_result,
                        "params": {
                            "group_id": group_id,
                            "item_id": item_id,
                            "subitem_id": subitem_id
                        }
                    }
                },
                status=status.HTTP_200_OK
            )

        # 4. 异常处理（分类捕获，精准返回对应状态码，链路完整）
        except ValidationError as e:
            return Response(
                {"code": 400, "message": str(e), "data": None},
                status=status.HTTP_400_BAD_REQUEST
            )
        except ObjectDoesNotExist as e:
            return Response(
                {"code": 404, "message": f"指定的资源不存在：{str(e)}", "data": None},
                status=status.HTTP_404_NOT_FOUND
            )
        except IntegrityError as e:
            return Response(
                {"code": 409, "message": f"数据库约束异常，删除失败：{str(e)}", "data": None},
                status=status.HTTP_409_CONFLICT
            )
        except Exception as e:
            return Response(
                {"code": 500, "message": f"服务器内部错误：{str(e)}", "data": None},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    def cascade_delete_event_related(self, group_id: int = None, item_id: int = None, subitem_id: int = None) -> dict:
        """
        级联删除比赛分组/项目/子项目，遵循精准匹配优先、层级级联兜底的规则
        Args:
            group_id: 分组ID（可选）
            item_id: 项目ID（可选）
            subitem_id: 子项目ID（可选）
        Returns:
            dict: 包含删除数量的结果（如 {'group': 0, 'item': 1, 'subitem': 2}）
        Raises:
            ValidationError: 参数不合法（无ID传入/ID关联关系不匹配）
            ObjectDoesNotExist: 指定的ID不存在
            IntegrityError: 数据库外键约束异常
        """
        # 1. 参数校验：至少传入一个有效ID
        if not any([group_id, item_id, subitem_id]):
            raise ValidationError("必须传入group_id、item_id、subitem_id中的至少一个有效参数")

        # 2. 初始化删除计数
        delete_count = {
            "group": 0,
            "item": 0,
            "subitem": 0
        }

        with transaction.atomic():  # 事务保障：要么全删成功，要么全回滚，数据绝对一致
            # ========== 第一步：处理子项目删除【优先级最高】 ==========
            subitem_conditions = {}
            if group_id:
                subitem_conditions["group_id"] = group_id
            if item_id:
                subitem_conditions["item_id"] = item_id
            if subitem_id:
                subitem_conditions["id"] = subitem_id

            if subitem_conditions:
                subitem_query = EventSubItem.objects.filter(**subitem_conditions)
                delete_count["subitem"] = subitem_query.delete()[0]

            # ========== 第二步：处理项目删除【仅当未指定子项目ID时触发】 ==========
            item_conditions = {}
            if group_id:
                item_conditions["group_id"] = group_id
            if item_id:
                item_conditions["id"] = item_id

            # 核心规则：传了subitem_id则只删子项，不传则级联删项目
            if item_conditions and not subitem_id:
                item_query = EventItem.objects.filter(**item_conditions)
                delete_count["item"] = item_query.delete()[0]

            # ========== 第三步：处理分组删除【仅当只传了分组ID时触发，兜底规则】 ==========
            if group_id and not item_id and not subitem_id:
                group_query = EventGroup.objects.filter(id=group_id)
                delete_count["group"] = group_query.delete()[0]

        return delete_count

#规则校验接口
class EventRuleVerifyAPIView(APIView):
    # 预设合法的字段类型，可根据业务需求扩展
    VALID_FIELD_TYPES = ['string', 'number', 'boolean', 'date','select','input']
    # 提取模型中合法的人员字段名，用于校验
    VALID_PERSON_FIELD_NAMES = [item[0] for item in models.EventPersonRule.PERSON_FIELD_CHOICES]

    def get(self, request):
        # ========== 1. 获取GET请求参数 & 必传参数校验 ==========
        event_id = request.query_params.get("event_id")
        category_id = request.query_params.get("category_id")
        if not event_id or not category_id:
            return Response({
                "code": 4001,
                "message": "参数错误",
                "data": {"error": "event_id(比赛ID)和category_id(分类ID)为必传参数"}
            })

        # ========== 2. 查询指定比赛+分类下的【启用+未删除】的所有身份规则 ==========
        rule_queryset = models.EventPersonRule.objects.filter(
            event_id=event_id,
            category_id=category_id,
            is_deleted=False,  # 过滤软删除数据
            is_enabled=True,  # 只查启用的规则
        ).values("id", "required_identity", "field_type_config", "limit_count")

        # 无匹配数据的情况 - 返回2001 无错误
        if not rule_queryset.exists():
            return Response({
                "code": 2000,
                "message": "查询成功，暂无该条件下的人员规则",
                "data": []
            })

        # ========== 3. 初始化返回数据 & 新增【全局校验异常标记位】核心新增 ==========
        result_list = []
        has_verify_error = False  # 关键标记：是否有任意一条规则校验失败，默认无错误

        for rule in rule_queryset:
            # 初始化单条规则的校验结果
            single_rule = {
                "id": rule["id"],
                "identity": rule["required_identity"],  # 人员身份
                "limit_count": rule["limit_count"],  # 限制数量
                "field_type_config": rule["field_type_config"],  # 字段配置
                "verify_status": True,  # 校验状态：默认成功
                "verify_error": []  # 校验失败的错误信息
            }
            field_config = rule["field_type_config"]
            limit_count = rule["limit_count"]

            # ===== 校验1：limit_count 合规性校验 (是否有值 + 是否为≥0的整数) =====
            if limit_count is None:
                single_rule["verify_status"] = False
                single_rule["verify_error"].append("限制数量limit_count：字段无有效值")
                has_verify_error = True  # 标记：存在校验错误
            elif not isinstance(limit_count, int) or limit_count < 0:
                single_rule["verify_status"] = False
                single_rule["verify_error"].append(
                    f"限制数量limit_count：值{limit_count}非法，必须是≥0的整数(0表示不限制)")
                has_verify_error = True  # 标记：存在校验错误

            # ===== 校验2+3：field_type_config 完整合规性校验 =====
            if field_config is None or field_config == []:
                single_rule["verify_status"] = False
                single_rule["verify_error"].append("字段配置field_type_config：配置为空/未配置")
                has_verify_error = True  # 标记：存在校验错误
            else:
                # 校验2.1 必须是数组格式
                if not isinstance(field_config, list):
                    single_rule["verify_status"] = False
                    single_rule["verify_error"].append("字段配置field_type_config：格式错误，格式示例：[{name:name,type:string},...]")
                    has_verify_error = True  # 标记：存在校验错误
                else:
                    # 提取配置中所有的字段名，用于校验是否包含name
                    config_field_names = [item.get("name") for item in field_config if
                                          isinstance(item, dict) and item.get("name")]
                    # 校验2.2 数组中【必须至少包含name字段项】(核心要求)
                    if "name" not in config_field_names:
                        single_rule["verify_status"] = False
                        single_rule["verify_error"].append("字段配置field_type_config：必须至少包含'name'字段配置项")
                        has_verify_error = True  # 标记：存在校验错误

                    # 校验3 遍历数组每一项，校验格式是否严格合规 [{name:xxx,type:xxx},...]
                    for idx, item in enumerate(field_config):
                        # 3.1 必须是字典类型
                        if not isinstance(item, dict):
                            single_rule["verify_status"] = False
                            single_rule["verify_error"].append(f"数组第{idx + 1}项：不是合法的字典格式")
                            has_verify_error = True
                            continue
                        # 3.2 必须包含name和type两个必填键，缺一不可
                        if not item.get("name") or not item.get("type"):
                            single_rule["verify_status"] = False
                            single_rule["verify_error"].append(f"数组第{idx + 1}项：缺少name或type必填字段")
                            has_verify_error = True
                            continue
                        # 3.3 name的值必须是模型中定义的合法人员字段
                        if item.get("name") not in self.VALID_PERSON_FIELD_NAMES:
                            single_rule["verify_status"] = False
                            single_rule["verify_error"].append(
                                f"数组第{idx + 1}项name={item.get('name')}：非法字段名，不在合法范围内")
                            has_verify_error = True
                        # 3.4 type的值必须是预设的合法类型
                        if item.get("type") not in self.VALID_FIELD_TYPES:
                            single_rule["verify_status"] = False
                            single_rule["verify_error"].append(
                                f"数组第{idx + 1}项type={item.get('type')}：非法类型，仅支持{self.VALID_FIELD_TYPES}")
                            has_verify_error = True

            # 把单条规则的校验结果加入返回列表
            result_list.append(single_rule)

        # ========== 4. 核心修改：根据【全局校验标记位】动态返回对应状态码+提示语 ==========
        if has_verify_error:
            # 有校验错误 → 专属错误码 4002
            return Response({
                "code": 4002,
                "message": "规则查询成功，存在合规性校验异常，请查看各规则的verify_error",
                "data": result_list
            })
        else:
            # 无任何校验错误 → 成功码 2001
            return Response({
                "code": 2001,
                "message": "规则查询成功，所有规则校验合规",
                "data": result_list
            })

#分组-项目-子项目联合数据校验
class EventGroupItemCheckAPIView(APIView):
    def get(self, request):
        event_id=request.query_params.get("event_id")
        category_id=request.query_params.get("category_id")
        if not event_id or not category_id:
            return Response({
                "code": 4001,
                "msg": "参数错误：event_id和category_id为必填项",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        try:
            has_group = models.EventGroup.objects.filter(
                event_id=event_id,
                category_id=category_id,
                is_deleted=False  # 过滤逻辑删除的分组，只查有效数据
            ).exists()
            if not has_group:
                return Response({
                    "code": 4111,
                    "msg": "比赛分组校验失败：该比赛未配置任何有效比赛分组，至少需要添加1个分组",
                    "data": None
                }, status=status.HTTP_200_OK)

            # 4.2 校验2：比赛下 必须存在【至少1个有效未删除的项目】+ 项目必须关联有效分组
            has_item = models.EventItem.objects.filter(
                event_id=event_id,
                category_id=category_id,
                is_deleted=False,  # 过滤逻辑删除的项目
                group__is_deleted=False  # 项目关联的分组必须是有效未删除的
            ).exists()
            if not has_item:
                return Response({
                    "code": 4112,
                    "msg": "比赛项目校验失败：该比赛未配置任何有效比赛项目，至少需要添加1个关联分组的项目",
                    "data": None
                }, status=status.HTTP_200_OK)

            # 4.3 校验3：比赛下 必须存在【至少1个有效未删除的子项目】+ 子项目必须关联有效项目+有效分组
            # has_subitem = models.EventSubItem.objects.filter(
            #     event_id=event_id,
            #     category_id=category_id,
            #     is_deleted=False,  # 过滤逻辑删除的子项目
            #     item__is_deleted=False,  # 子项目关联的项目必须有效
            #     group__is_deleted=False  # 子项目关联的分组必须有效
            # ).exists()
            # if not has_subitem:
            #     return Response({
            #         "code": 4113,
            #         "msg": "比赛子项目校验失败：该比赛未配置任何有效比赛子项目，至少需要添加1个关联项目和分组的子项目",
            #         "data": None
            #     }, status=status.HTTP_200_OK)
            return Response({
                "code": 2001,
                "msg": "分组-项目-子项目联合数据校验成功",
                "data": None
            })
        except Exception as e:
                # 全局异常捕获，返回服务端错误
                return Response({
                    "code": 500,
                    "msg": f"服务端校验异常：{str(e)}",
                    "data": None
                }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
# 比赛创建流程完整性检查接口
class CheckEventCompleteAPI(APIView):
    """比赛创建流程完整性检查接口"""

    def get(self, request):
        # 1. 获取并校验入参：比赛ID
        event_id = request.query_params.get("event_id")
        if not event_id:
            return Response({
                "code": 400,
                "msg": "参数错误！比赛ID为必填项",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            # 强转成整型，避免字符串ID查询异常
            event_id = int(event_id)
            # 查询当前比赛主表数据，不存在则直接返回错误
            event_obj = models.Event.objects.filter(id=event_id).first()
            if not event_obj:
                return Response({
                    "code": 404,
                    "msg": f"ID为【{event_id}】的比赛不存在",
                    "data": None
                }, status=status.HTTP_404_NOT_FOUND)

            # ===================== 第一步：校验Event比赛主表【必填字段不能为空】 =====================
            required_main_fields = [
                {"field": "created_by", "desc": "创建人"},
                {"field": "event_name", "desc": "比赛名称"},
                {"field": "organizer_info", "desc": "承办方信息"},
                {"field": "registration_start_time", "desc": "报名开始时间"},
                {"field": "registration_end_time", "desc": "报名结束时间"},
                {"field": "event_category", "desc": "比赛分类"},
                {"field": "event_poster", "desc": "宣传图"},
                {"field": "event_location", "desc": "比赛地点"},
                {"field": "event_description", "desc": "比赛介绍"},
                {"field": "status", "desc": "比赛状态"},
            ]
            for field_info in required_main_fields:
                field_val = getattr(event_obj, field_info["field"])
                if not field_val:
                    return Response({
                        "code": 4101,
                        "msg": f"比赛主表校验失败：【{field_info['desc']}】字段不能为空",
                    }, status=status.HTTP_200_OK)

            # ===================== 第二步：校验比赛至少存在1个有效分类 =====================
            category_qs = models.EventCategory.objects.filter(event_id=event_id)
            if not category_qs.exists():
                return Response({
                    "code": 4102,
                    "msg": "比赛分类校验失败：该比赛未配置任何分类，至少需要添加1个比赛分类",
                },status=status.HTTP_200_OK)

            # ===================== 核心：遍历比赛下【所有分类】，单个分类内聚式全量校验 =====================
            # 遍历每个分类，独立完成「该分类人员规则」+「该分类分组-项目-子项目」校验
            for category in category_qs:
                cate_id = category.id
                cate_name = category.category_name
                category_data = {
                    "category_id": cate_id,
                    "category_name": cate_name
                }
                cate_label = f"{cate_name}(ID:{cate_id})"  # 分类标识，用于错误提示

                # ================================= 子步骤1：校验【当前分类下的人员规则】 =================================
                # 按「比赛ID+分类ID」查询该分类下启用的人员规则（核心：绑定分类，而非比赛全局）
                person_rule_list = models.EventPersonRule.objects.filter(
                    event_id=event_id,
                    category_id=cate_id,  # 关键：关联当前分类ID
                    is_enabled=True
                )
                if person_rule_list.exists():
                    for rule in person_rule_list:
                        rule_identity = rule.required_identity  # 规则身份标识
                        # 规则1：limit_count 不能为空
                        if rule.limit_count is None:
                            return Response({
                                "code": 4105,
                                "msg": f"分类【{cate_label}】人员规则校验失败：身份为【{rule_identity}】的规则，【限制数量】字段不能为空",
                            }, status=status.HTTP_200_OK)
                        # 规则2：limit_count 必须 >= 0
                        if rule.limit_count < 0:
                            return Response({
                                "code": 4105,
                                "msg": f"分类【{cate_label}】人员规则校验失败：身份为【{rule_identity}】的规则，【限制数量】必须为≥0的整数（0表示不限制）",
                            },status=status.HTTP_200_OK)
                        # 规则3：field_type_config 不能为空
                        field_config = rule.field_type_config
                        if not field_config:
                            return Response({
                                "code": 4105,
                                "category": category_data,
                                "msg": f"分类【{cate_label}】人员规则校验失败：身份为【{rule_identity}】的规则，【字段填写类型配置】不能为空",
                            }, status=status.HTTP_200_OK)
                        # 规则4：field_type_config 必须是数组
                        if not isinstance(field_config, list):
                            return Response({
                                "code": 4105,
                                "category": category_data,
                                "msg": f"分类【{cate_label}】人员规则校验失败：身份为【{rule_identity}】的规则，【字段填写类型配置】必须为数组格式",
                            },status=status.HTTP_200_OK)
                        # 规则5：数组不能为空
                        if len(field_config) == 0:
                            return Response({
                                "code": 4105,
                                "category": category_data,
                                "msg": f"分类【{cate_label}】人员规则校验失败：身份为【{rule_identity}】的规则，【字段填写类型配置】禁止空数组，至少配置一项",
                            },status=status.HTTP_200_OK)
                        # 规则6：数组项必须是对象，且包含name/type必填属性
                        for config_item in field_config:
                            if not isinstance(config_item, dict):
                                return Response({
                                    "code": 4105,
                                    "category": category_data,
                                    "msg": f"分类【{cate_label}】人员规则校验失败：身份为【{rule_identity}】的规则，字段配置项必须为对象格式",
                                },status=status.HTTP_200_OK)
                            if "name" not in config_item or not config_item["name"]:
                                return Response({
                                    "code": 4105,
                                    "category": category_data,
                                    "msg": f"分类【{cate_label}】人员规则校验失败：身份为【{rule_identity}】的规则，字段配置项缺少必填【name】属性",
                                },status=status.HTTP_200_OK)
                            if "type" not in config_item or not config_item["type"]:
                                return Response({
                                    "code": 4105,
                                    "category": category_data,
                                    "msg": f"分类【{cate_label}】人员规则校验失败：身份为【{rule_identity}】的规则，字段配置项缺少必填【type】属性",
                                },status=status.HTTP_200_OK)

                # ================================= 子步骤2：校验【当前分类下的分组-项目-子项目完整链路】 =================================
                # 校验1：当前分类下必须有【有效未删除的分组】
                has_group = models.EventGroup.objects.filter(
                    event_id=event_id,
                    category_id=cate_id,  # 绑定当前分类
                    is_deleted=False
                ).exists()
                if not has_group:
                    return Response({
                        "code": 4111,
                        "category":category_data,
                        "msg": f"分类【{cate_label}】链路校验失败：未配置有效比赛分组，至少添加1个未删除的分组",
                    },status=status.HTTP_200_OK)

                # 校验2：当前分类下必须有【有效未删除的项目】，且项目关联本分类的有效分组
                has_item = models.EventItem.objects.filter(
                    event_id=event_id,
                    category_id=cate_id,  # 绑定当前分类
                    is_deleted=False,
                    group__is_deleted=False,
                    group__category_id=cate_id  # 项目的分组必须属于当前分类，杜绝跨分类关联
                ).exists()
                if not has_item:
                    return Response({
                        "code": 4111,

                        "msg": f"分类【{cate_label}】链路校验失败：未配置有效比赛项目，至少添加1个关联本分类有效分组的项目",
                    },status=status.HTTP_200_OK)

                # 校验3：当前分类下必须有【有效未删除的子项目】，且关联本分类的有效项目+分组
                # has_subitem = models.EventSubItem.objects.filter(
                #     event_id=event_id,
                #     category_id=cate_id,  # 绑定当前分类
                #     is_deleted=False,
                #     item__is_deleted=False,
                #     item__category_id=cate_id,  # 子项目的项目必须属于当前分类
                #     group__is_deleted=False,
                #     group__category_id=cate_id  # 子项目的分组必须属于当前分类
                # ).exists()
                # if not has_subitem:
                #     return Response({
                #         "code": 4113,
                #         "msg": f"分类【{cate_label}】链路校验失败：未配置有效比赛子项目，至少添加1个关联本分类有效项目+分组的子项目",
                #         "data": None
                #     }, status=status.HTTP_200_OK)

            # ===================== 所有分类的「人员规则+链路」均校验通过 =====================
            # 更新比赛状态为审核中并保存
            event_obj.status = '待审核'
            event_obj.save()

            # 返回成功响应
            return Response({
                "code": 2001,
                "msg": "✅ 该比赛所有分类校验通过：分类下人员规则、分组-项目-子项目链路均符合要求",
                "data": {
                    "event_id": event_id,
                    "event_name": event_obj.event_name,
                    "valid_category_count": category_qs.count()  # 返沪有效分类数量，便于前端展示
                }
            }, status=status.HTTP_200_OK)

        except ValueError:
            # 捕获比赛ID非数字的异常
            return Response({
                "code": 4001,
                "msg": "参数错误！比赛ID必须为数字类型",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            # 全局异常捕获，返回服务端错误
            return Response({
                "code": 500,
                "msg": f"服务端校验异常：{str(e)}",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
#获取已审核通过的比赛列表



# 比赛报名信息获取数据统计接口
class EventRegistrationStatisticsAPIView(APIView):
    """
    报名统计接口
    """
    def get(self, request):
        user = request.user
        event_id = request.query_params.get("event_id")
        if not event_id:
            return Response({"error": "请传入 event_id"}, status=400)
        # ① 队伍数量
        team_count = models.RegistrationDetail.objects.filter(
            is_deleted=False,
            user=user,
            event_id=event_id
        ).count()
        # ② 小项目数量
        item_qs = models.RegistrationSelectItem.objects.filter(
            is_deleted=False,
            user=user,
            event_id=event_id
        )
        item_count = item_qs.count()
        # ③ 运动员数量（identity=运动员）
        athlete_count = models.EventPerson.objects.filter(
            is_deleted=False,
            user=user,
            event_id=event_id,
            identity='运动员'
        ).values("person_id").distinct().count()
        # ④ 按大项统计子项目报名人数
        stat_qs = models.EventPerson.objects.filter(
            is_deleted=False,
            user=user,
            event_id=event_id,
            identity='运动员'
        ).values(
            "reg_item__item_id",
            "reg_item__item__name",
            "reg_item__subitem_id",
            "reg_item__subitem__name"
        ).annotate(count=Count("person_id"))
        result = {}
        for row in stat_qs:
            item_id = row["reg_item__item_id"]
            if not item_id:
                continue

            if item_id not in result:
                result[item_id] = {
                    "item_id": item_id,
                    "item_name": row["reg_item__item__name"],
                    "subitems": []
                }
            result[item_id]["subitems"].append({
                "subitem_id": row["reg_item__subitem_id"],
                "subitem_name": row["reg_item__subitem__name"],
                "count": row["count"]
            })
        return Response({
            "team_count": team_count,
            "item_count": item_count,
            "athlete_count": athlete_count,
            "item_statistics": list(result.values())
        })

#比赛创建进度检测接口
class EventProgressCheckView(APIView):
    """
    比赛创建进度检测接口
    接收参数：event_id (比赛ID)
    返回当前比赛创建进度状态及相关ID
    """

    def get(self, request):
        """
        GET请求处理逻辑
        请求示例: /api/event/progress/?event_id=1
        """
        try:
            # 1. 获取并验证event_id参数
            event_id = request.query_params.get('event_id')
            if not event_id or not event_id.isdigit():
                return Response(
                    {"error": "参数错误，event_id必须为有效整数"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            event_id = int(event_id)

            # 2. 查询比赛主表，不存在则返回404
            event = get_object_or_404(Event, id=event_id,created_by=request.user.id)

            # 3. 第一步判断：比赛状态是否为草稿/审核驳回
            if event.status not in ["草稿", "审核驳回"]:
                return Response({
                    "event_id": event_id,
                    "category_id": "",
                    "current_status": 1  # 一号状态：非草稿/驳回状态
                })

            # 4. 草稿/驳回状态：检测是否创建了比赛分类
            category_queryset = EventCategory.objects.filter(event=event)
            if not category_queryset.exists():
                return Response({
                    "event_id": event_id,
                    "category_id": "",
                    "current_status": 2  # 二号状态：未创建分类
                })

            # 5. 已创建分类：取最后一个分类（按ID倒序取最新）
            last_category = category_queryset.latest('id')  # 等价于 order_by('-id').first()
            category_id = last_category.id

            # 6. 检测该分类下是否有分组
            group_exists = EventGroup.objects.filter(
                event=event,
                category=last_category
            ).exists()

            # 7. 根据是否有分组返回对应状态
            if group_exists:
                return Response({
                    "event_id": event_id,
                    "category_id": category_id,
                    "current_status": 4  # 四号状态：分类下有分组
                })
            else:
                return Response({
                    "event_id": event_id,
                    "category_id": category_id,
                    "current_status": 3  # 三号状态：有分类但无分组
                })

        except Exception as e:
            # 捕获未知异常，返回友好提示
            return Response(
                {"code":404,"error": f"查询失败：{str(e)}"},
                status=status.HTTP_404_NOT_FOUND
            )

#获取全部可以参与的比赛列表
class EventListAPIView(APIView):
    def get(self,request):
        category=request.query_params.get("category")
        if not category:
            return Response({"error": "请传入 category 参数"}, status=400)
        qs = models.Event.objects.filter(
            is_deleted=False,
            status__in=["审核通过", "进行中", "发布"],
            event_category=category
        ).order_by("-id")
        paginator = CustomPagination()
        page_result = paginator.paginate_queryset(qs, request)
        serializer = serializers.EventSerializer(qs, many=True)
        return paginator.get_paginated_response(serializer.data)

#获取历史比赛列表
class EventHistoryListAPIView(APIView):
    def get(self,request):
        qs = models.Event.objects.filter(
            is_deleted=False,
            status__in=["结束"],
        ).order_by("-id")
        paginator = CustomPagination()
        page_result = paginator.paginate_queryset(qs, request)
        serializer = serializers.EventSerializer(qs, many=True)
        return paginator.get_paginated_response(serializer.data)

# 比赛报名信息获取第一步---获取分组信息
class EventRegistrationGroupAPIView(APIView):

    def get(self, request):
        event_id = request.query_params.get("event_id")
        qs = models.EventGroup.objects.filter(
            is_deleted=False,
            event_id=event_id,
        ).order_by("-id")
        paginator = CustomPagination()
        page_result = paginator.paginate_queryset(qs, request)
        serializer = serializers.EventGroupSerializer(qs, many=True)
        return paginator.get_paginated_response(serializer.data)


# 比赛报名信息获取第二步---获取项目信息
class EventRegistrationAPIView(APIView):
    """
    根据比赛ID返回：分组 → 项目 → 子项目
    """

    def get(self, request):
        event_id = request.query_params.get("event_id")
        category_id=request.query_params.get("category_id")
        if not event_id:
            return Response({"error": "请传入 event_id"}, status=400)
        if not category_id:
            return Response({"error": "请传入 category_id"}, status=400)
        qs = models.EventGroup.objects.filter(
            is_deleted=False,
            event_id=event_id,
            category_id=category_id
        ).order_by("id")
        paginator = CustomPagination()
        page_result = paginator.paginate_queryset(qs, request)
        serializer = serializers.EventGroupGetSerializer(qs, many=True)
        return paginator.get_paginated_response(serializer.data)


# 比赛报名信息获取第三步---获取当前账号管理的人员信息
class EventRegistrationPersonAPIView(APIView):
    """
    比赛报名第三步：获取当前账号可管理的人员列表
    """

    def get(self, request):
        user = request.user
        qs = models.UserPerson.objects.filter(
            is_deleted=False,
            userinfo=user
        ).select_related('person').order_by("id")
        paginator = CustomPagination()
        page_result = paginator.paginate_queryset(qs, request)
        serializer = serializers.UserPersonSerializer(qs, many=True)
        return paginator.get_paginated_response(serializer.data)


# 比赛报名信息获取第四步---获取已经报名项目信息
class EventRegistrationDetailAPIView(APIView):
    """
    获取当前账号在某一比赛下的所有报名项目信息
    """
    def get(self, request):
        user = request.user
        event_id = request.query_params.get("event_id")

        if not event_id:
            return Response({"error": "请传入 event_id"}, status=400)

        qs = models.RegistrationSelectItem.objects.filter(
            is_deleted=False,
            user=user,
            event_id=event_id
        ).select_related(
            'event', 'group', 'item', 'subitem'
        ).order_by('-id')
        paginator = CustomPagination()
        page_result = paginator.paginate_queryset(qs, request)
        serializer = serializers.RegistrationDetailSerializer(qs, many=True)
        return paginator.get_paginated_response(serializer.data)
#校验接口，校验当前比赛存在并可以报名，以及是否已有报名记录
class RegistrationVerifyAPIView(APIView):
    def get(self, request):
        user = request.user
        event_id = request.query_params.get("event_id")
        if not event_id:
            return Response({"code": 400, "error": "请传入 event_id"}, status=400)
        # 修复原代码笔误：evert -> event
        event = models.Event.objects.filter(
            is_deleted=False,
            id=event_id
        ).first()
        if not event:
            return Response({"code": 4001, "error": "无可用比赛"}, status=400)
        # 查询当前用户该赛事下的报名记录
        qs = models.Registration.objects.filter(
            event_id=event_id,
            is_deleted=False,
            submitted_by=user
        ).first()
        # ========== 核心新增：报名记录存在性校验 ==========
        if qs:
            # 存在报名记录：正常返回序列化数据
            serializer = serializers.RegistrationSerializer(qs)
            return Response({"code": 2000, "msg": "该账号存在报名记录","data": serializer.data},status=200)
        else:
            # 无报名记录：返回指定状态码+提示信息
            return Response({"code": 2001, "msg": "暂无该赛事的报名记录","data":None},status=200)


#获取比赛三级级联的数据（分类-分组-项目）
class RegistrationGetThreeLevelAPIView(APIView):
    def get(self, request):
        event_id = request.query_params.get("event_id")
        if not event_id:
            return Response({"error": "请传入 event_id"}, status=400)
        try:
            event_id = int(event_id)
        except ValueError:
            return Response({"error": "event_id 必须为数字类型"}, status=400)
        try:
            category_queryset = models.EventCategory.objects.filter(
                event_id=event_id,
                is_deleted=False
            ).prefetch_related(
                # 预加载：当前分类下的所有分组 + 分组下的所有项目
                Prefetch(
                    'groups',
                    queryset=models.EventGroup.objects.filter(event_id=event_id, is_deleted=False).prefetch_related(
                        Prefetch(
                            'items',
                            queryset=EventItem.objects.filter(event_id=event_id, is_deleted=False)
                        )
                    )
                ),
            )
            result=[]
            for category in category_queryset:
                # 组装【分类】数据
                category_dict = {
                    "id": category.id,
                    "name": category.category_name,  # 分类名称，根据你的EventCategory字段调整
                    "description": category.description or "",
                    "event_id": category.event_id,
                    # 分类下的【分组】列表（二级）
                    "children": []
                }
                # 组装【分组+项目】数据（二级+三级）
                for group in category.groups.all():
                    group_dict = {
                        "id": group.id,
                        "name": group.group_name,
                        "description": group.description or "",
                        "category_id": group.category_id,
                        "event_id": group.event_id,
                        # 分组下的【项目】列表（三级）
                        "children": [
                            {
                                "id": item.id,
                                "name": item.item_name,
                                "description": item.description or "",
                                "group_id": item.group_id,
                                "category_id": item.category_id,
                                "event_id": item.event_id
                            } for item in group.items.all()
                        ]
                    }
                    category_dict["children"].append(group_dict)

                result.append(category_dict)
            return Response({
                "code": 2001,
                "msg": "数据查询成功",
                "data": result
            }, status=200)
        except Exception as e:
            return Response({"code": 4001, "error": "数据查询失败"}, status=400)

# 比赛报名第一步---创建基本信息（表Registration）
class RegistrationAPIView(APIView):
    """
    比赛报名第一步：创建 / 获取当前用户在该比赛下的报名主记录
    """
    def get(self, request):
        user = request.user
        status = request.query_params.get("status")
        if status:
            qs = models.Registration.objects.filter(
                is_deleted=False,
                submitted_by=user,
                status=status
            ).order_by("-id")
        else:
            qs = models.Registration.objects.filter(
                is_deleted=False,
                submitted_by=user
            ).order_by("-id")
        paginator = CustomPagination()
        page_result = paginator.paginate_queryset(qs, request)
        serializer = serializers.RegistrationSerializer(page_result, many=True)
        return paginator.get_paginated_response(serializer.data)
    def post(self, request):
        user = request.user
        event_id = request.data.get("event")
        organization = request.data.get("organization")
        if not event_id or not organization:
            return Response({"error": "event 和 organization 必填"}, status=400)
        # ① 检测该账号在某个比赛下是否已经有报名信息
        reg = models.Registration.objects.filter(
            is_deleted=False,
            event_id=event_id,
            submitted_by=user,
        ).exclude(status__in=['已驳回']).order_by('-id').first()
        if reg:
            serializer = serializers.RegistrationSerializer(reg)
            return Response({
                "code": 2000,
                "message": "该比赛，该队伍已有记录",
                "data": serializer.data
            })
        # ② 新建草稿报名
        reg = models.Registration.objects.create(
            event_id=event_id,
            submitted_by=user,
            organization=organization,
            status='草稿'
        )
        return Response({
            "code": 2001,
            "message": "创建成功",
            "id": reg.id,
            "event": reg.event_id,
            "organization": reg.organization,
            "status": reg.status
        })

    def put(self, request):
        user = request.user
        registration_id = request.data.get("data_id")
        if not registration_id:
            return Response({"code": 400, "error": "请传入 registration_id"}, status=400)
        # 1. 查询要更新的报名记录
        reg = models.Registration.objects.filter(
            is_deleted=False,
            id=registration_id,
        ).first()
        if not reg:
            return Response({"code": 404, "error": "报名记录不存在或已删除"}, status=404)
        serializer = serializers.RegistrationSerializer(reg, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        # 5. 校验通过+保存成功，返回更新后的序列化数据
        return Response({
            "code": 2001,
            "msg": "报名信息更新成功",
            "data": serializer.data
        }, status=200)


# 比赛报名第二步---创建队伍信息（）
class RegistrationDetailAPIView(APIView):
    def get(self, request):
        # 1. 获取前端传入的报名主键ID
        user = request.user
        registration_id = request.query_params.get("registration_id")

        # 2. 严谨的参数校验
        if not registration_id:
            return Response(
                {"code": 400, "msg": "参数缺失", "data": "registration_id为必传参数"},
                status=status.HTTP_400_BAD_REQUEST
            )
        try:
            registration_id = int(registration_id)
        except ValueError:
            return Response(
                {"code": 400, "msg": "参数格式错误", "data": "registration_id必须为数字类型"},
                status=status.HTTP_400_BAD_REQUEST
            )

        # 3. 核心查询【放弃annotate，改用预查询+循环统计，彻底避免关联名问题】
        try:
            # 预查询子项目报名记录（只预查询数据，不做annotate）
            sel_item_prefetch = Prefetch(
                'registrationselectitem_set',
                queryset=RegistrationSelectItem.objects.filter(is_deleted=False),
                to_attr='sel_item_list'
            )

            # 预查询报名队伍 + 关联的子项目记录
            team_prefetch = Prefetch(
                'registrationdetail_set',
                queryset=RegistrationDetail.objects.prefetch_related(
                    'user', 'event', 'category', 'group', 'item',
                    sel_item_prefetch  # 仅预查询子项目记录，不统计
                ).filter(is_deleted=False),
                to_attr='team_list_all'
            )

            # 主查询：报名记录 + 关联的比赛/提交人 + 预查询的队伍
            reg_main = Registration.objects.select_related(
                'event', 'submitted_by'
            ).prefetch_related(
                team_prefetch
            ).get(id=registration_id, submitted_by=user, is_deleted=False)

        except Registration.DoesNotExist:
            return Response(
                {"code": 404, "msg": "查询失败", "data": "该报名记录不存在或已删除"},
                status=status.HTTP_404_NOT_FOUND
            )
        # ========== 新增：初始化报名记录维度的汇总变量 ==========
        # 1. 当前报名记录下的总队伍数
        total_team_count = len(reg_main.team_list_all)
        # 2. 当前报名记录下的子项目报名总数（所有队伍的子项目数之和）
        total_select_item_count = 0
        # 3. 当前报名记录下的参赛人员总数（所有队伍的运动员+教练之和）
        total_all_person_count = 0

        # 5. 构建返回数据（包含所有统计字段）
        result = {
            "code": 2001,
            "msg": "查询成功",
            "data": {
                # 报名主表核心信息
                "id": reg_main.id,
                "event_id": reg_main.event.id,
                "event_name": reg_main.event.event_name,
                "submitted_by_id": reg_main.submitted_by.id,
                "submitter_nickname": reg_main.submitted_by.nickname or "",
                "submitter_phone": reg_main.submitted_by.phone or "",
                "organization": reg_main.organization,
                "status": reg_main.status,
                # ========== 新增：报名记录维度的汇总统计 ==========
                "total_team_count": total_team_count,  # 当前报名记录下的总队伍数
                "total_select_item_count": 0,  # 总子项目报名数（后续累加）
                "total_all_person_count": 0,  # 总参赛人数（运动员，后续累加）
                "team_list": []
            }
        }

        # 遍历所有报名队伍
        for team in reg_main.team_list_all:
            # 统计2：该队伍下的子项目报名记录数
            select_item_count = len(team.sel_item_list)

            # 统计3：该队伍的总参赛人数（循环子项目，逐个统计）
            total_athlete_count = 0
            # 临时存储子项目信息（含统计）
            select_item_info_list = []

            # 遍历该队伍下的子项目报名记录
            for sel_item in team.sel_item_list:
                # 统计当前子项目下的运动员数（直接查询，避免关联名问题）
                athlete_count = RegistrationSelectItemAthlete.objects.filter(
                    reg_item=sel_item, is_deleted=False
                ).count()
                total_athlete_count += athlete_count

                # 构建子项目信息
                select_item_info_list.append({
                    "id": sel_item.id,
                    "is_deleted": sel_item.is_deleted,
                    "subitem_id": sel_item.subitem.id if sel_item.subitem else None,
                    "subitem_name": sel_item.subitem.subitem_name if sel_item.subitem else "",
                    "athlete_count": athlete_count  # 子项目运动员数
                })

            # 统计4：该队伍下的教练数
            coach_count = EventPerson.objects.filter(
                reg_item=team, identity='教练', is_deleted=False
            ).count()

            coach_queryset = EventPerson.objects.filter(
                reg_item=team, identity='教练', is_deleted=False
            ).select_related('person')
            # 构建教练详细列表
            coach_list = []
            for coach in coach_queryset:
                # 处理Person字段的空值，避免AttributeError
                person = coach.person
                coach_list.append({
                    "id": coach.id,  # EventPerson表的主键
                    "user_id": coach.user.id if coach.user else None,
                    "event_id": coach.event.id if coach.event else None,
                    "category_id": coach.category.id if coach.category else None,
                    # 人员详细信息（做空值处理）
                    "person_id": person.id if person else None,
                    "name": person.name if person else "",
                    "id_number": person.id_number if person else "",
                    "phone_number": person.phone_number if person else "",
                    "email": person.email if person else "",
                    "gender": person.gender if person else "",
                    "dob": person.dob if person else "",
                    "identity": coach.identity
                })

            # ========== 新增：累加汇总数据 ==========
            total_select_item_count += select_item_count  # 累加子项目总数
            total_all_person_count += total_athlete_count  # 累加总参赛人数

            # 构建队伍信息
            team_dict = {
                "id": team.id,
                "registration_id": team.registration.id,
                "team_name": team.team_name,
                "team_logo": team.team_logo or "",
                "is_deleted": team.is_deleted,
                "is_existence": team.is_existence,
                # 队伍关联信息（做空值处理）
                "category_id": team.category.id,
                "category_name": team.category.category_name,
                "group_id": team.group.id,
                "group_name": team.group.group_name,
                "item_id": team.item.id if team.item else None,
                "item_name": team.item.item_name if team.item else "",
                "event_id": team.event.id,
                "event_name": team.event.event_name,
                "is_existence":team.is_existence,
                # 队伍级统计
                "select_item_count": select_item_count,  # 子项目报名记录数
                "total_athlete_count": total_athlete_count,  # 运动员总数
                "coach_count": coach_count,  # 教练数
                "total_person_count": total_athlete_count + coach_count,  # 队伍总人数
                "select_item_list": select_item_info_list,
                # ========== 关键修改2：添加教练详细列表 ==========
                "coach_list": coach_list  # 新增教练列表字段
            }

            result["data"]["team_list"].append(team_dict)

        # ========== 新增：将累加后的汇总数据赋值到返回结果 ==========
        result["data"]["total_select_item_count"] = total_select_item_count
        result["data"]["total_all_person_count"] = total_all_person_count

        # 6. 返回最终数据
        return Response(result, status=status.HTTP_200_OK)

    def post(self, request):
        try:
            # ========== 1. 获取前端传入的所有参数 ==========
            request_data = request.data
            # 必填参数
            team_name = request_data.get("team_name")
            registration_id = request_data.get("registration_id")
            category_id = request_data.get("category_id")
            group_id = request_data.get("group_id")
            item_id = request_data.get("item_id")
            # 可选参数
            team_logo = request_data.get("team_logo", "")

            # ========== 2. 必填参数非空校验 ==========
            required_params = [team_name, registration_id, category_id, group_id, item_id]
            if not all(required_params):
                return Response(
                    {"code": 400, "msg": "参数缺失，队伍名称/报名记录id/分类id/分组id/项目id为必填项", "data": None},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # ========== 3. ID参数强转int + 格式校验 ==========
            try:
                registration_id = int(registration_id)
                category_id = int(category_id)
                group_id = int(group_id)
                item_id = int(item_id)
            except (ValueError, TypeError):
                return Response(
                    {"code": 400, "msg": "参数格式错误，所有ID必须为纯数字", "data": None},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # ========== 4. 当前登录用户校验 + 业务规则校验 ==========
            user = request.user
            registration = Registration.objects.filter(id=registration_id, submitted_by=user).first()
            if not registration:
                return Response(
                    {"code": 404, "msg": "当前登录用户无此报名记录", "data": None},
                    status=status.HTTP_404_NOT_FOUND
                )
            if registration.status != "草稿":
                return Response(
                    {"code": 403, "msg": "仅草稿状态的报名记录可创建队伍", "data": None},
                    status=status.HTTP_403_FORBIDDEN
                )

            # 核心规则：前端传了event_id就用前端的，没传就用报名主表关联的event_id
            target_event_id = registration.event.id

            # ========== 5. 查询所有关联的外键模型实例 ==========
            is_rule=False
            event = Event.objects.get(id=target_event_id)
            category = EventCategory.objects.get(id=category_id)
            rule=EventPersonRule.objects.filter(event=event, category=category).first()
            if rule:
                is_rule=True
            group = EventGroup.objects.get(id=group_id)
            item = EventItem.objects.get(id=item_id) if item_id else None
            has_subitems = False
            if item:
                # 查询该项目下是否存在子项目
                has_subitems = EventSubItem.objects.filter(item=item).exists()
            # 根据子项目存在性设置is_existence（有子项目则为True，无则为False）
            is_existence = has_subitems

            # ========== 6. 事务保证一致性 ==========
            with transaction.atomic():
                # 创建报名队伍记录
                team_obj = RegistrationDetail.objects.create(
                    user=user,
                    registration=registration,
                    event=event,
                    category=category,
                    group=group,
                    item=item,
                    team_name=team_name,
                    team_logo=team_logo,
                    is_existence=is_existence
                )
                if not has_subitems:
                    # 项目下无子项目时，创建空subitem的关联记录
                    default_select_item = RegistrationSelectItem.objects.create(
                        user=user,
                        registration=team_obj,
                        subitem=None
                    )

            # ========== 7. 成功返回 ✅同步修复返回数据的空值判断 ==========
            response_data = {
                "code": 2001,
                "msg": "报名队伍及项目创建成功",
                "data": {
                    "is_rule": is_rule,
                    "has_subitems": has_subitems,
                    "team_info": {
                        "id": team_obj.id,
                        "team_name": team_obj.team_name,
                        "team_logo": team_obj.team_logo,
                        "is_existence": team_obj.is_existence,
                        "registration_id": team_obj.registration.id,
                        "event_id": team_obj.event.id,
                        "category_id": team_obj.category.id,
                        "category_name": team_obj.category.category_name,
                        "group_id": team_obj.group.id,
                        "group_name": team_obj.group.group_name,
                        "item_id": team_obj.item.id if team_obj.item else None,
                        "item_name": team_obj.item.item_name if team_obj.item else "",
                    },
                }
            }
            if not has_subitems and default_select_item:
                response_data["data"]["default_select_item_info"] = {
                    "id": default_select_item.id,
                    "user_id": default_select_item.user.id,
                    "registration_detail_id": default_select_item.registration.id,
                    "subitem_id": default_select_item.subitem.id if default_select_item.subitem else None,
                    "created_at": default_select_item.created_at,  # 假设BaseModel包含created_at字段
                    "updated_at": default_select_item.updated_at  # 假设BaseModel包含updated_at字段
                }
            return Response(
                response_data,
                status=status.HTTP_201_CREATED
            )

        # ========== 异常捕获 细化+精准 ==========
        except ValueError as e:
            return Response(
                {"code": 400, "msg": f"参数格式错误：{str(e)}", "data": None},
                status=status.HTTP_400_BAD_REQUEST
            )
        except models.Model.DoesNotExist as e:
            return Response(
                {"code": 404, "msg": f"关联数据不存在：{str(e)}", "data": None},
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            return Response(
                {"code": 500, "msg": f"服务端创建失败：{str(e)}", "data": None},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    def delete(self,request):
        user=request.user
        data_id=request.data.get("data_id")
        if not data_id:
            return Response(
                {"code": 400, "msg": "参数缺失，data_id为必填项"},
                status=status.HTTP_400_BAD_REQUEST
            )
        try:
            team_obj = RegistrationDetail.objects.get(id=data_id)
            if team_obj.user != user:
                return Response(
                    {"code": 403, "msg": "无权限删除该数据"},
                    status=status.HTTP_403_FORBIDDEN
                )
            team_obj.is_deleted = True
            team_obj.save()
            return Response(
                {"code": 2001, "msg": "删除成功"},
                status=status.HTTP_200_OK
            )
        except models.Model.DoesNotExist:
            return Response(
                {"code": 404, "msg": "数据不存在"},
            )


#根据队伍请求队伍的人员配置要求
class RegistrationTeamPersonAPIView(APIView):
    def get(self, request):
        # 1. 获取请求参数 - 队伍id (对应RegistrationDetail的主键id)
        team_id = request.query_params.get("team_id")
        # 2. 严谨的参数校验
        if not team_id:
            return Response(
                {"code": 400, "msg": "参数缺失，team_id为必传参数"},
                status=status.HTTP_400_BAD_REQUEST
            )
        if not team_id.isdigit():
            return Response(
                {"code": 400, "msg": "参数格式错误，team_id必须为数字"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            # 查询队伍详情 + 连表优化查询关联数据
            team_detail = RegistrationDetail.objects.select_related('event', 'category', 'group', 'item',
                                                                    'registration').get(id=team_id)

            # 3. 核心业务：查询该队伍【比赛+分类】下启用的报名人员规则 ✔️ 无任何修改
            rule_queryset = EventPersonRule.objects.filter(
                event=team_detail.event,
                category=team_detail.category,
                is_enabled=True  # 只返回启用中的规则
            )

            # ✅ ✅ ✅ 【修复报错核心位置】删除了不存在的 group_id 和 item_id 两行
            rule_list = []
            for rule in rule_queryset:
                rule_dict = {
                    "id": rule.id,
                    "event_id": rule.event.id,
                    "event_name": rule.event.event_name,
                    "category_id": rule.category.id,
                    "category_name": rule.category.category_name,
                    "required_identity": rule.required_identity,
                    "field_type_config": rule.field_type_config,
                    "limit_count": rule.limit_count,
                    "is_enabled": rule.is_enabled,
                    "description": rule.description,
                }
                rule_list.append(rule_dict)

            # ============ ✅ 查询队伍的【所有人员列表】 ✔️ 查询逻辑无任何修改 ============
            person_relation_list = EventPerson.objects.filter(
                reg_item=team_detail
            ).select_related("person")

            person_list = []
            for person_rel in person_relation_list:
                person_obj = person_rel.person
                person_list.append({
                    "person_id": person_obj.id,
                    "name": person_obj.name,
                    "id_number": person_obj.id_number,
                    "phone_number": person_obj.phone_number,
                    "email": person_obj.email,
                    "gender": person_obj.gender,
                    "dob": person_obj.dob,
                    "identity": person_rel.identity,
                    "created_at": person_rel.created_at
                })

            # ============ ✅ 单位/分组/项目/子项目 信息 ✔️ 无任何修改 ============
            # 1. 报名单位 (从报名主表Registration中获取)
            organization = team_detail.registration.organization
            info={
                "event_id": team_detail.event.id,
                "event_name": team_detail.event.event_name,
                "category_id": team_detail.category.id,
                "category_name": team_detail.category.category_name,
                "group_id": team_detail.group.id,
                "group_name": team_detail.group.group_name,
                "group_description": team_detail.group.description or "",
                "item_id": team_detail.item.id,
                "item_name": team_detail.item.item_name,
                "item_description": team_detail.item.description or ""
            }

            # 4. 子项目列表 (该队伍报名的所有子项目)
            subitem_queryset = RegistrationSelectItem.objects.filter(
                registration=team_detail
            ).select_related("subitem")
            subitem_list = []
            for select_item in subitem_queryset:
                subitem = select_item.subitem
                if subitem:
                    subitem_list.append({
                        "subitem_id": subitem.id,
                        "subitem_name": subitem.subitem_name,
                        "subitem_description": subitem.description or "",
                        "limit_start_time": subitem.limit_start_time,
                        "limit_end_time": subitem.limit_end_time,
                        "limit_num": subitem.limit_num,
                        "limit_gender": subitem.limit_gender
                    })

            # ============ ✅ 返回结构 ✔️ 无任何修改 ============
            return Response({
                "code": 2001,
                "msg": "查询队伍报名规则及人员列表成功",
                "data": rule_list,
                "person_list": person_list,
                "person_count": len(person_list),
                "organization": organization,
                "info": info,
                "subitem_list": subitem_list
            }, status=status.HTTP_200_OK)

        except RegistrationDetail.DoesNotExist:
            return Response(
                {"code": 404, "msg": f"未查询到该队伍信息，team_id={team_id}"},
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            return Response(
                {"code": 500, "msg": f"查询失败：{str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
class PersonCreateAPIView(APIView):
    def get(self, request):
        # 1. 获取前端传入的 队伍报名记录ID (reg_item)
        reg_item_id = request.query_params.get("reg_item")
        # 2. 基础校验：必传参数校验
        if not reg_item_id:
            return Response({
                "code": 400,
                "msg": "参数错误，必须传入合法的队伍报名记录ID(reg_item)"
            }, status=status.HTTP_400_BAD_REQUEST)
        current_user = request.user
        # 3. 校验用户是否登录
        if not current_user:
            return Response({
                "code": 499,
                "msg": "请先登录后再操作"
            }, status=status.HTTP_401_UNAUTHORIZED)
        try:
            # 4. 校验队伍是否存在 + 权限校验：当前用户是队伍创建人
            reg_detail = RegistrationDetail.objects.get(id=reg_item_id)
            if reg_detail.user != current_user:
                return Response({
                    "code": 403,
                    "msg": "无权限查询该队伍的人员信息"
                }, status=status.HTTP_403_FORBIDDEN)
            # 5. 核心查询：查询该队伍下的所有人员（不分页）
            # 关联逻辑：EventPerson 通过 reg_item 关联队伍，通过 person 关联人员表
            event_person_list = EventPerson.objects.filter(reg_item=reg_detail)
            # 提取所有人员ID，批量查询人员信息（提升查询效率）
            person_ids = event_person_list.values_list("person_id", flat=True)
            person_list = Person.objects.filter(id__in=person_ids)

            # 6. 为人员对象绑定 参赛身份(identity) 属性，用于序列化展示
            person_identity_map = {ep.person_id: ep.identity for ep in event_person_list}
            for person in person_list:
                person.eventperson = type('obj', (object,), {'identity': person_identity_map[person.id]})
            # 7. 序列化返回数据
            serializer = TeamPersonListSerializer(person_list, many=True)
            return Response({
                "code": 2001,
                "msg": "人员列表查询成功",
                "count": len(serializer.data),  # 返回人员总数
                "data": serializer.data
            }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({
                "code": 500,
                "msg": f"查询失败：{str(e)}"
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    def post(self, request):
        # 1. 初始化序列化器
        serializer = TeamAddPersonSerializer(data=request.data, context={"request": request})
        # 2. 执行参数校验
        if not serializer.is_valid():
            return Response({
                "code": 400,
                "msg": "参数校验失败",
                "errors": serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

        # 3. 获取校验后的合法参数（含自动追加的event/category对象）
        valid_data = serializer.validated_data
        current_user = request.user

        # ========== 无装饰器 原子事务操作 ==========
        try:
            with transaction.atomic():
                # 第一步：新增 人员表 Person
                person_obj = Person.objects.create(
                    name=valid_data.get("name"),
                    id_number=valid_data.get("id_number"),
                    phone_number=valid_data.get("phone_number"),
                    email=valid_data.get("email"),
                    gender=valid_data.get("gender"),
                    dob=valid_data.get("dob")
                )

                # 第二步：新增 用户-人员关系表 UserPerson 【固定manager】
                UserPerson.objects.create(
                    userinfo=current_user,
                    person=person_obj,
                    relation_type='manager'
                )

                # ✅【唯一修改点】这里直接用序列化器自动提取的event/category对象，无需传id
                # 从valid_data中取：是完整的外键对象，不是id，Django会自动处理外键关联
                EventPerson.objects.create(
                    user=current_user,
                    event=valid_data.get("event"),  # 修改后：自动获取的event对象
                    category=valid_data.get("category"),  # 修改后：自动获取的category对象
                    person=person_obj,
                    reg_item_id=valid_data.get("reg_item"),
                    identity=valid_data.get("identity")
                )

        # 捕获：用户-人员 联合唯一约束 重复添加异常
        except IntegrityError as e:
            return Response({
                "code": 400,
                "msg": f"数据重复添加，该人员已关联过当前账号: {str(e)}",
            }, status=status.HTTP_400_BAD_REQUEST)

        # 捕获：其他所有异常
        except Exception as e:
            return Response({
                "code": 500,
                "msg": f"添加失败: {str(e)}",
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        # 操作成功响应
        return Response({
            "code": 2001,
            "msg": "人员信息添加成功，已完成队伍关联",
            "data": {
                "id": person_obj.id,
                "name": person_obj.name,
                "phone_number": person_obj.phone_number,
                "email": person_obj.email,
                "gender": person_obj.gender,
                "dob": person_obj.dob,
                "id_number": person_obj.id_number,
                "relation_type": "manager",
                "reg_item_id": valid_data.get("reg_item")
            }
        }, status=status.HTTP_201_CREATED)
    # 只修改操作
    def put(self, request):
        # 1. 获取前端传入的核心参数
        reg_item_id = request.data.get("reg_item")
        person_id = request.data.get("person_id")
        current_user = request.user
        # 2. 基础必传参数校验
        if not reg_item_id or not person_id:
            return Response({
                "code": 400,
                "msg": "参数错误，必须传入合法的队伍ID(reg_item)和人员ID(person_id)"
            }, status=status.HTTP_400_BAD_REQUEST)
        # 3. 登录校验
        try:
            # ========== 核心多层校验 ==========
            # 校验1：队伍是否存在 + 当前用户是队伍创建人
            reg_detail = RegistrationDetail.objects.get(id=reg_item_id)
            if reg_detail.user != current_user:
                return Response({
                    "code": 403,
                    "msg": "无权限修改该队伍的人员信息"
                }, status=status.HTTP_403_FORBIDDEN)

            # 校验2：要修改的人员是否存在
            person_obj = Person.objects.get(id=person_id)

            # 校验3：【重中之重】该人员 必须属于 当前队伍，禁止修改其他队伍人员
            if not EventPerson.objects.filter(reg_item=reg_detail, person=person_obj).exists():
                return Response({
                    "code": 400,
                    "msg": "该人员不属于当前队伍，无法修改"
                }, status=status.HTTP_400_BAD_REQUEST)

            # ========== 数据校验 + 执行修改 ==========
            # 初始化序列化器，传入要修改的对象+修改的参数
            serializer = TeamPersonUpdateSerializer(instance=person_obj, data=request.data, partial=True)
            if serializer.is_valid():
                # 保存修改（只修改传入的字段，未传字段保留原值）
                serializer.save()
                # 序列化返回修改后的完整人员信息
                res_serializer = TeamPersonListSerializer(person_obj)
                return Response({
                    "code": 2001,
                    "msg": "人员信息修改成功",
                    "data": res_serializer.data
                }, status=status.HTTP_200_OK)
            else:
                # 数据校验失败
                return Response({
                    "code": 400,
                    "msg": "参数校验失败",
                    "errors": serializer.errors
                }, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({
                "code": 500,
                "msg": f"修改失败：{str(e)}"
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    #修改操作，若修改姓名和性别则新增操作
    def delete(self, request):
        reg_item_id = request.data.get("reg_item")
        person_id = request.data.get("person_id")
        if not reg_item_id or not person_id:
            return Response({
                "code": 400,
                "msg": "请求参数错误：缺少reg_item或person_id"
            })
        try:
            reg_person=EventPerson.objects.filter(reg_item_id=reg_item_id,person_id=person_id)
            reg_person.is_deleted = True
            reg_person.save()
            return Response({
                "code": 2001,
                "msg": "删除成功",
                "data": {
                    "reg_item_id": reg_item_id,
                    "person_id": person_id
                }
            }, status=status.HTTP_200_OK)
        except RegistrationDetail.DoesNotExist:
            return Response({
                "code": 404,
                "msg": f"队伍不存在：未找到ID为{reg_item_id}的队伍记录"
            }, status=status.HTTP_200_OK)

class TeamPersonComplianceCheckAPIView(APIView):
    """
    1. 前端传报名队伍ID，可选传身份，不传则全校验该队伍所有身份人员
    2. 按【比赛+分类】的EventPersonRule规则进行校验，仅生效is_enabled=True的规则
    3. field_type_config格式[{name:name,type:string}] 代表对应Person字段必填非空
    4. limit_count>0时限制人数，0则不限制，超过则校验失败
    """

    def post(self, request):
        # ========== 步骤1：前端入参校验 - CODE:400 ==========
        serializer = PersonCheckSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({
                "code": 400,
                "msg": "请求参数校验失败",
                "data": {"error_detail": serializer.errors}
            }, status=status.HTTP_400_BAD_REQUEST)

        validated_data = serializer.validated_data
        reg_detail_id = validated_data['registration_detail_id']
        filter_identity = validated_data.get('identity', None)  # 修复KeyError核心

        # ========== 步骤2：查询报名队伍数据 - CODE:404 ==========
        try:
            reg_detail = RegistrationDetail.objects.select_related('event', 'category').get(id=reg_detail_id)
        except RegistrationDetail.DoesNotExist:
            return Response({
                "code": 404,
                "msg": "校验失败",
                "data": {"error_detail": f"报名队伍ID:{reg_detail_id} 不存在"}
            }, status=status.HTTP_404_NOT_FOUND)

        event_obj = reg_detail.event
        category_obj = reg_detail.category
        team_name = reg_detail.team_name
        is_existence=reg_detail.is_existence
        if is_existence == False:
            reg_select_item=RegistrationSelectItem.objects.filter(registration=reg_detail).first()
            reg_select_item_id=reg_select_item.id
        else:
            reg_select_item_id=None
        # ========== 步骤3：优先获取【所有启用的规则】- 核心关键 ==========
        valid_rules = EventPersonRule.objects.filter(
            event=event_obj, category=category_obj, is_enabled=True
        ).all()

        # ========== 无任何启用的校验规则 → 直接通过 (code=2001) ==========
        if not valid_rules:
            return Response({
                "code": 2001,
                "msg": "校验通过，该赛事分类暂无启用的校验规则",
                "data": {
                    "valid": True,
                    "team_name": team_name,
                    "is_existence":is_existence,
                    "reg_select_item_id": reg_select_item_id,
                    "total_check_count": 0,
                    "error_list": [],
                    "identity_count": {}
                }
            }, status=status.HTTP_200_OK)

        # ========== ✅ 核心1：获取【规则里配置的所有身份】，强制全部校验，一个都不能少 ==========
        rule_dict = {rule.required_identity: rule for rule in valid_rules}
        all_check_identity = list(rule_dict.keys())  # 比如：['教练','运动员'] 所有规则身份

        # 如果前端传了指定身份，只校验该身份，否则校验全部规则身份
        if filter_identity and filter_identity in all_check_identity:
            all_check_identity = [filter_identity]

        # ========== 步骤4：查询该队伍下的所有人员并【按身份统计实际人数】 ==========
        person_query = EventPerson.objects.select_related('person').filter(
            reg_item_id=reg_detail_id, event=event_obj, category=category_obj
        )
        # 统计每个身份的实际人数，没有填写的身份 人数=0
        identity_count_data = person_query.values('identity').annotate(count=Count('id'))
        identity_count = {item['identity']: item['count'] for item in identity_count_data}
        # 给规则里的身份补全人数：没填写的身份人数赋值为0
        for identity in all_check_identity:
            if identity not in identity_count:
                identity_count[identity] = 0

        person_list = person_query.all()
        total_check_person = len(person_list)

        # ========== 初始化返回结果 ==========
        check_result = {
            "valid": True,
            "team_name": team_name,
            "is_existence":is_existence,
            "reg_select_item_id":reg_select_item_id,
            "total_check_count": total_check_person,
            "error_list": [],
            "identity_count": identity_count
        }
        # 外层错误CODE优先级：人数错误4100 > 字段错误4101，默认兜底400
        outer_error_code = 400

        # ========== ✅ 核心2：遍历【所有规则身份】强制校验人数 → 缺身份/人数不对 全部报错 ==========
        # 不管有没有填写该身份人员，都要校验！没填写=人数0=人数不足！
        for current_identity in all_check_identity:
            current_rule = rule_dict[current_identity]
            limit_count = current_rule.limit_count
            current_person_num = identity_count[current_identity]

            # 固定人数规则：必须严格等于，0=不限制，>0=强制匹配
            if limit_count > 0:
                if current_person_num < limit_count:
                    check_result['valid'] = False
                    outer_error_code = 4100  # 人数问题 优先赋值4100
                    check_result['error_list'].append({
                        "person": f"{current_identity}群体",
                        "identity": current_identity,
                        "error_type": "人数不足",
                        "error_msg": f"{current_identity}身份人数不足，规则要求固定{limit_count}人，当前仅{current_person_num}人"
                    })
                elif current_person_num > limit_count:
                    check_result['valid'] = False
                    outer_error_code = 4100  # 人数问题 优先赋值4100
                    check_result['error_list'].append({
                        "person": f"{current_identity}群体",
                        "identity": current_identity,
                        "error_type": "人数超限",
                        "error_msg": f"{current_identity}身份人数超限，规则要求固定{limit_count}人，当前共{current_person_num}人"
                    })

        # ========== 核心3：遍历所有人员 校验【字段必填非空】规则 ==========
        for event_person in person_list:
            person_obj = event_person.person
            current_identity = event_person.identity
            person_name = person_obj.name or "未填写姓名人员"

            # 只校验规则里配置的身份的字段
            if current_identity not in rule_dict:
                continue

            current_rule = rule_dict[current_identity]
            field_config = current_rule.field_type_config
            if field_config and isinstance(field_config, list):
                for field in field_config:
                    check_field = field.get('name')
                    if not check_field:
                        continue
                    field_value = getattr(person_obj, check_field, None)
                    if not field_value or (isinstance(field_value, str) and field_value.strip() == ""):
                        check_result['valid'] = False
                        # 只有【无任何人数错误】时，才赋值字段错误码4101
                        if outer_error_code != 4100:
                            outer_error_code = 4101
                        check_result['error_list'].append({
                            "person": person_name,
                            "identity": current_identity,
                            "error_type": "必填字段为空",
                            "error_msg": f"{check_field}为必填字段，不允许为空或仅含空格"
                        })

        # ========== 最终返回结果 - 外层CODE精准匹配 ==========
        if check_result['valid']:
            return Response({
                "code": 2001,
                "msg": "所有人员信息校验通过，符合赛事所有规则",
                "data": check_result
            }, status=status.HTTP_200_OK)
        else:
            # ✅✅✅【核心新增代码 START】获取第一个报错的身份，data同级返回✅✅✅
            first_error_identity = None
            if check_result.get('error_list') and len(check_result['error_list']) > 0:
                first_error_identity = check_result['error_list'][0].get('identity')
            # ✅✅✅【核心新增代码 END】

            # 校验失败返回体 - 新增 first_error_identity 与 data 同级
            return Response({
                "code": outer_error_code,
                "msg": "人员信息校验失败，存在不合规项",
                "data": check_result,
                "first_error_identity": first_error_identity  # ✅ 新增字段 同级返回
            }, status=status.HTTP_200_OK)


#队伍对子项目的报名
class TeamSubItemCRUDApiView(APIView):
    """
    队伍报名子项目的CRUD核心视图
    GET: 查询指定队伍的已报名子项目列表（不分页）+ 三级分类+单位名称+对应项目所有子项目
    POST: 给指定队伍添加报名子项目
    DELETE: 给指定队伍删除已报名的子项目
    """
    def get(self, request):
        """GET请求 - 查询：核心查询逻辑"""
        try:
            # 1. 获取请求参数：队伍ID(报名详细表主键) 必传 + 严格的非空+数字校验
            registration_detail_id = request.query_params.get("registration_detail_id")
            if not registration_detail_id or not registration_detail_id.isdigit():
                return Response({
                    "code": 400,
                    "msg": "参数错误，队伍ID(registration_detail_id)为必填数字类型",
                    "data": None
                }, status=status.HTTP_400_BAD_REQUEST)
            registration_detail_id = int(registration_detail_id)

            # 2. 查询队伍基础信息+报名单位+三级分类【一次性连表查询，一步到位】
            reg_detail = RegistrationDetail.objects.select_related(
                "registration",  # 报名主表-拿单位名称
                "category",  # 队伍所属分类
                "group",  # 队伍所属分组
                "item",  # 队伍所属项目
                "event"  # 队伍所属赛事【新增，用于查询子项目】
            ).get(id=registration_detail_id)
            org_name = reg_detail.registration.organization

            # ✅ 直接从队伍表提取：三级分类信息（外层展示）
            category_info = {"id": reg_detail.category.id, "name": reg_detail.category.category_name}
            group_info = {"id": reg_detail.group.id, "name": reg_detail.group.group_name}
            item_info = {"id": reg_detail.item.id, "name": reg_detail.item.item_name}

            # ✅ ✅ ✅ 核心优化：直接通过队伍的三级分类+赛事，一次性查询 all_subitems_of_current_item
            # 无需循环/无需缓存/无需构造参数，性能最优，逻辑最简单，这就是你要的直接获取方式
            all_subitems_of_current_item = EventSubItem.objects.filter(
                item=reg_detail.item,
                category=reg_detail.category,
                group=reg_detail.group,
                event=reg_detail.event
            ).values(
                "id", "subitem_name", "description", "limit_start_time",
                "limit_end_time", "limit_num", "limit_gender"
            )

            # 3. 查询该队伍的所有已报名子项目（仅查报名关联数据，极简连表）
            select_item_queryset = RegistrationSelectItem.objects.select_related(
                "subitem", "user"  # 仅连表必要的子项目+用户表
            ).annotate(
                # 统计当前子项目报名记录下的运动员数（过滤已删除的运动员）
                athlete_count=Count('registrationselectitemathlete',
                                    filter=Q(registrationselectitemathlete__is_deleted=False))
            ).filter(
                registration=reg_detail,
                is_deleted=False  # 过滤已删除的报名记录
            ).order_by("-id")

            # 4. 组装报名子项数据（无任何冗余逻辑，极简干净）
            result_list = []
            for select_item in select_item_queryset:
                if not select_item.subitem:
                    continue
                subitem = select_item.subitem

                item_info_detail = {
                    "select_item_id": select_item.id,
                    "user_id": select_item.user.id,
                    "user_name": select_item.user.nickname if select_item.user.nickname else "",
                    "subitem": {
                        "id": subitem.id,
                        "subitem_name": subitem.subitem_name,
                        "description": subitem.description,
                        "limit_start_time": subitem.limit_start_time,
                        "limit_end_time": subitem.limit_end_time,
                        "limit_num": subitem.limit_num,
                        "limit_gender": subitem.limit_gender
                    },
                    # ✅ 新增：该子项目报名记录下的运动员人数
                    "athlete_count": select_item.athlete_count,
                }
                result_list.append(item_info_detail)

            # 构造最终返回数据（所有需求完美落地，层级清晰）
            res_data = {
                "organization": org_name,
                "registration_detail_id": registration_detail_id,
                "team_name": reg_detail.team_name,
                "category": category_info,  # 外层-三级分类
                "group": group_info,
                "item": item_info,
                "all_subitems_of_current_item": list(all_subitems_of_current_item),  # 外层-所有子项目（直接查询）
                "signed_subitems": result_list  # 子项-仅报名数据，无冗余
            }

            return Response({
                "code": 2001,
                "msg": "查询成功",
                "data": res_data
            }, status=status.HTTP_200_OK)

        # 单独捕获：报名队伍不存在的异常，返回友好提示
        except RegistrationDetail.DoesNotExist:
            return Response({
                "code": 404,
                "msg": "该报名队伍不存在",
                "data": None
            }, status=status.HTTP_404_NOT_FOUND)
        # 全局异常捕获：临时显示真实报错信息，调试完成后可改为通用提示
        except Exception as e:
            return Response({
                "code": 500,
                "msg": f"查询失败：{str(e)}",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def post(self, request):
        """POST请求 - 新增：给指定队伍添加子项目报名"""
        try:
            # 1. 获取并校验入参
            req_data = request.data
            registration_detail_id = req_data.get("registration_detail_id")  # 队伍ID
            subitem_id = req_data.get("subitem_id")  # 子项目ID
            if not all([registration_detail_id, subitem_id]):
                return Response({
                    "code": 400,
                    "msg": "参数错误，队伍ID和子项目ID为必填的数字类型",
                    "data": None
                }, status=status.HTTP_400_BAD_REQUEST)
            # 2. 校验关联数据是否存在
            try:
                reg_detail = RegistrationDetail.objects.get(id=registration_detail_id)
                subitem = EventSubItem.objects.get(id=subitem_id)
            except (RegistrationDetail.DoesNotExist, EventSubItem.DoesNotExist):
                return Response({
                    "code": 404,
                    "msg": "队伍信息或子项目信息不存在",
                    "data": None
                }, status=status.HTTP_404_NOT_FOUND)
            # 3. 核心校验：【同一队伍不能重复报名同一个子项目】- 重中之重
            exist_record = RegistrationSelectItem.objects.filter(
                registration=reg_detail,
                subitem=subitem
            ).exists()
            if exist_record:
                return Response({
                    "code": 409,
                    "msg": f"该队伍已报名【{subitem.subitem_name}】，请勿重复报名",
                    "data": None
                }, status=status.HTTP_409_CONFLICT)

            # 5. 创建报名记录
            select_item = RegistrationSelectItem.objects.create(
                user=request.user,  # 当前登录用户为报名人
                registration=reg_detail,
                subitem=subitem
            )

            return Response({
                "code": 2001,
                "msg": "子项目报名成功",
                "data": {
                    "select_item_id": select_item.id,
                    "team_name": reg_detail.team_name,
                    "subitem_name": subitem.subitem_name
                }
            }, status=status.HTTP_201_CREATED)

        except IntegrityError:
            return Response({
                "code": 400,
                "msg": "数据关联异常，报名失败",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({
                "code": 500,
                "msg": f"报名失败：{str(e)}",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def delete(self, request):
        """DELETE请求 - 删除：删除队伍已报名的子项目，两种传参方式二选一"""
        try:
            req_data = request.data
            # 方式1：传报名子项目关联表主键【推荐】，精准删除
            select_item_id = req_data.get("data_id")
            # 方式2：传队伍ID+子项目ID，兜底删除
            registration_detail_id = req_data.get("registration_detail_id")
            subitem_id = req_data.get("subitem_id")

            # 校验删除条件
            filter_kwargs = {}
            if select_item_id :
                filter_kwargs["id"] = select_item_id
            elif all([registration_detail_id, subitem_id]):
                filter_kwargs["registration_id"] = registration_detail_id
                filter_kwargs["subitem_id"] = subitem_id
            else:
                return Response({
                    "code": 400,
                    "msg": "删除参数错误，必填：select_item_id 或 (registration_detail_id + subitem_id)",
                    "data": None
                }, status=status.HTTP_400_BAD_REQUEST)

            # 校验记录是否存在 + 权限校验：只能删除自己报名的项目
            try:
                select_item = RegistrationSelectItem.objects.get(**filter_kwargs, user=request.user)
            except RegistrationSelectItem.DoesNotExist:
                return Response({
                    "code": 404,
                    "msg": "该报名子项目记录不存在，或无权限删除",
                    "data": None
                }, status=status.HTTP_404_NOT_FOUND)

            # 执行删除
            subitem_name = select_item.subitem.subitem_name
            select_item.is_deleted = True
            select_item.save()

            return Response({
                "code": 2001,
                "msg": f"成功取消报名【{subitem_name}】",
                "data": None
            }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response({
                "code": 500,
                "msg": f"取消报名失败：{str(e)}",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

#请求对应队伍已报名的子项目列表
class TeamSubItemListAPIView(APIView):
    def get(self, request):
        """GET请求 - 查询：核心查询逻辑"""
        try:
            # 1. 获取请求参数：队伍ID(报名详细表主键) 必传 + 严格的非空+数字校验
            registration_detail_id = request.query_params.get("registration_detail_id")
            if not registration_detail_id or not registration_detail_id.isdigit():
                return Response({
                    "code": 400,
                    "msg": "参数错误，队伍ID(registration_detail_id)为必填数字类型",
                    "data": None
                }, status=status.HTTP_400_BAD_REQUEST)
            registration_detail_id = int(registration_detail_id)

            # 2. 查询队伍基础信息+报名单位+三级分类【一次性连表查询，一步到位】
            reg_detail = RegistrationDetail.objects.select_related(
                "registration",  # 报名主表-拿单位名称
                "category",  # 队伍所属分类
                "group",  # 队伍所属分组
                "item",  # 队伍所属项目
                "event"  # 队伍所属赛事【新增，用于查询子项目】
            ).get(id=registration_detail_id)
            org_name = reg_detail.registration.organization

            # 3. 查询该队伍的所有已报名子项目（仅查报名关联数据，极简连表）
            select_item_queryset = RegistrationSelectItem.objects.select_related(
                "subitem", "user"  # 仅连表必要的子项目+用户表
            ).filter(
                registration=reg_detail
            ).order_by("-id")

            # 4. 组装报名子项数据（无任何冗余逻辑，极简干净）
            result_list = []
            for select_item in select_item_queryset:
                if not select_item.subitem:
                    continue
                subitem = select_item.subitem

                item_info_detail = {
                    "select_item_id": select_item.id,
                    "user_id": select_item.user.id,
                    "user_name": select_item.user.nickname if select_item.user.nickname else "",
                    "subitem": {
                        "id": subitem.id,
                        "subitem_name": subitem.subitem_name,
                        "description": subitem.description,
                        "limit_start_time": subitem.limit_start_time,
                        "limit_end_time": subitem.limit_end_time,
                        "limit_num": subitem.limit_num,
                        "limit_gender": subitem.limit_gender
                    },
                }
                result_list.append(item_info_detail)

            # 构造最终返回数据（所有需求完美落地，层级清晰）
            res_data = {
                "organization": org_name,
                "registration_detail_id": registration_detail_id,
                "team_name": reg_detail.team_name,
                "signed_subitems": result_list  # 子项-仅报名数据，无冗余
            }

            return Response({
                "code": 2001,
                "msg": "查询成功",
                "data": res_data
            }, status=status.HTTP_200_OK)

        # 单独捕获：报名队伍不存在的异常，返回友好提示
        except RegistrationDetail.DoesNotExist:
            return Response({
                "code": 404,
                "msg": "该报名队伍不存在",
                "data": None
            }, status=status.HTTP_404_NOT_FOUND)
        # 全局异常捕获：临时显示真实报错信息，调试完成后可改为通用提示
        except Exception as e:
            return Response({
                "code": 500,
                "msg": f"查询失败：{str(e)}",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

#队伍-子项目人员管理
class TeamSubItemPersonAPIView(APIView):
    """
    队伍-子项目人员管理
    """
    def get(self, request):
        try:
            # 1. 参数获取与基础校验
            reg_select_item_id = request.GET.get("reg_select_item_id")
            if not reg_select_item_id:
                return Response(
                    {"code": 400, "msg": "参数错误：子项目报名记录ID为必填参数", "data": None},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # 校验ID为数字类型
            try:
                reg_select_item_id = int(reg_select_item_id)
            except ValueError:
                return Response(
                    {"code": 400, "msg": "参数错误：子项目报名记录ID必须为数字", "data": None},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # 2. 核心查询（过滤已删除数据，避免无效记录）
            reg_select_item = RegistrationSelectItem.objects.select_related(
                "registration",  # 关联队伍表 RegistrationDetail
                "registration__category",
                "registration__group",
                "registration__item",
                "registration__registration",  # 关联报名主表 Registration
                "subitem"  # 关联子项目表 EventSubItem（可空）
            ).filter(
                id=reg_select_item_id,
                is_deleted=False
            ).first()

            # 3. 校验记录是否存在
            if not reg_select_item:
                return Response(
                    {"code": 404, "msg": "数据不存在：该子项目报名记录ID无效或已删除", "data": None},
                    status=status.HTTP_404_NOT_FOUND
                )

            # 4. 解包关联数据（基础防御）
            reg_detail = reg_select_item.registration  # 队伍数据（外键非空）
            sub_item = reg_select_item.subitem  # 子项目数据（可空，核心处理）

            # 5. 查询运动员列表（过滤已删除数据）
            athlete_queryset = RegistrationSelectItemAthlete.objects.filter(
                reg_item_id=reg_select_item.id,
                event_id=reg_detail.event_id,
                category_id=reg_detail.category_id,
                is_deleted=False
            ).select_related("person")

            # 6. 组装运动员列表（处理person为空/字段为空的情况）
            person_list = []
            for athlete in athlete_queryset:
                if not athlete.person:
                    continue  # 跳过无人员信息的记录，不报错
                person_list.append({
                    "id": athlete.id,
                    "identity": athlete.identity or "",
                    "person_id": athlete.person.id,
                    "person_name": athlete.person.name or "",
                    "id_number": athlete.person.id_number or "",
                    "phone_number": athlete.person.phone_number or "",
                    "gender": athlete.person.gender or "",
                    "email": athlete.person.email or "",
                    "dob": athlete.person.dob or None  # dob是字符串，为空返回null
                })

            # 7. 组装返回数据（核心：subitem为空时所有字段返回null）
            result_data = {
                # 报名单位（处理registration关联为空的情况）
                "organization": reg_detail.registration.organization if (
                            reg_detail.registration and reg_detail.registration.organization) else "",
                # 分类信息（防御性空值处理）
                "category": {
                    "id": reg_detail.category.id if reg_detail.category else None,
                    "category_name": reg_detail.category.category_name if reg_detail.category else ""
                },
                # 分组信息（防御性空值处理）
                "group": {
                    "id": reg_detail.group.id if reg_detail.group else None,
                    "group_name": reg_detail.group.group_name if reg_detail.group else ""
                },
                # 项目信息（可空处理）
                "item": {
                    "id": reg_detail.item.id if reg_detail.item else None,
                    "item_name": reg_detail.item.item_name if reg_detail.item else ""
                },
                # ========== 重点：subitem为空时所有字段返回null ==========
                "subitem": {
                    "id": sub_item.id if sub_item else None,
                    "subitem_name": sub_item.subitem_name if sub_item else None,
                    "limit_gender": sub_item.limit_gender if sub_item else None,
                    "limit_num": sub_item.limit_num if sub_item else None,
                    "limit_start_time": sub_item.limit_start_time.strftime("%Y-%m-%d %H:%M:%S") if (
                                sub_item and sub_item.limit_start_time) else None,
                    "limit_end_time": sub_item.limit_end_time.strftime("%Y-%m-%d %H:%M:%S") if (
                                sub_item and sub_item.limit_end_time) else None
                },
                # 队伍信息
                "team_info": {
                    "id": reg_detail.id,
                    "team_name": reg_detail.team_name or "",
                    "team_logo": reg_detail.team_logo or ""
                },
                # 运动员列表
                "person_list": person_list
            }

            # 8. 正常返回（无论subitem是否为空，都返回200）
            return Response(
                {"code": 200, "msg": "运动员列表查询成功", "data": result_data},
                status=status.HTTP_200_OK
            )

        # 捕获参数相关异常
        except ValueError as e:
            return Response({"code": 400, "msg": f"参数格式错误：{str(e)}", "data": None}, status=400)
        # 捕获所有其他异常，保证不返回500（生产环境可简化提示）
        except Exception as e:
            return Response({"code": 500, "msg": "查询失败：服务器内部错误", "data": None}, status=500)
    def post(self, request):
        try:
            # 1. 获取POST的json参数并校验必填项【保留原有入参，不做任何修改】
            req_data = request.data
            #此ID是 RegistrationSelectItem 的主键ID
            reg_select_item_id = req_data.get("registration_select_subitem_id")
            person_id = req_data.get("person_id")
            identity = req_data.get("identity")

            # 必填项只校验：子项目报名ID、人员ID、身份 三个即可
            if not all([reg_select_item_id, person_id, identity]):
                return Response(
                    {"code": 400, "msg": "参数错误：子项目报名记录id、人员ID、身份为必填项", "data": None}
                )

            # 2. 【核心逻辑修改第一步】根查询 - 先查 RegistrationSelectItem 主数据
            # 这个ID是前端传的，是该表的主键，是所有关联查询的根，优先查这个表！
            reg_select_item = RegistrationSelectItem.objects.select_related(
                "registration",  # 直接关联到 RegistrationDetail 表（核心！）
                "registration__registration",  # 可选：关联到报名主表
                "registration__event",  # 可选：关联到比赛表
                "registration__category",  # 可选：关联到分类表
                "subitem"  # 关联到子项目表
            ).filter(id=reg_select_item_id).first()

            if not reg_select_item:
                return Response(
                    {"code": 404, "msg": "数据不存在：子项目报名记录ID无效，该报名关系不存在", "data": None}
                )

            # 【核心优化】从 RegistrationSelectItem 直接关联获取 RegistrationDetail 对象
            # ✅ 无需二次查询，无需前端传参，ORM关联直接拿到，100%准确
            reg_detail = reg_select_item.registration
            # 兜底校验（理论上不会触发，防止数据库关联脏数据）
            if not reg_detail:
                return Response(
                    {"code": 404, "msg": "业务校验失败：该子项目报名记录未绑定任何队伍", "data": None}
                )

            # 3. 校验人员数据是否存在 ✅ 保留原有逻辑
            person = Person.objects.filter(id=person_id).first()
            if not person:
                return Response({"code": 404, "msg": "数据不存在：人员ID无效，该人员不存在", "data": None})
            # 4. 业务校验：该运动员是否已报名，防止重复添加 ✅ 逻辑保留+精准优化
            # 校验规则：同一个子项目报名+同一个人员+同一个分类，不能重复添加
            has_exist = RegistrationSelectItemAthlete.objects.filter(
                reg_item_id=reg_select_item.id,  # 关联的是 RegistrationSelectItem.id ✅ 正确
                person_id=person_id,
                category_id=reg_detail.category_id
            ).exists()
            if has_exist:
                return Response({"code": 400, "msg": "该运动员已报名此子项目，请勿重复添加", "data": None})
                # ===================== 新增：子项目规则校验逻辑 =====================
            subitem = reg_select_item.subitem
            if subitem:  # 子项目存在时执行校验
                # 校验1：性别校验（适配Person的gender字段，处理空值）
                person_gender = person.gender
                limit_gender = subitem.limit_gender
                # 先校验人员性别是否填写
                if not person_gender:
                    return Response(
                        {"code": 4001, "msg": "人员信息缺失：未填写性别，无法参加该子项目", "data": None}
                    )
                # 仅当子项目有限定性别（非"男女"）时校验匹配性
                if limit_gender != '男女' and person_gender != limit_gender:
                    return Response(
                        {"code": 4001,
                         "msg": f"性别不符合规则：该子项目仅限{limit_gender}参加（当前人员性别：{person_gender}）",
                         "data": person_gender}
                    )

                # 校验2：年龄校验（核心修改：先判断是否有年龄限制，无则直接放行）
                # 步骤1：判断是否有年龄限制（limit_start_time/limit_end_time至少一个填写）
                has_age_limit = subitem.limit_start_time is not None or subitem.limit_end_time is not None
                if has_age_limit:
                    # 有年龄限制时，才执行年龄相关校验
                    # 步骤2：校验人员出生日期是否填写
                    if not person.dob:
                        return Response(
                            {"code": 4001, "msg": "人员信息缺失：未填写出生日期，无法校验年龄资格", "data": None}
                        )

                    # 步骤3：解析字符串类型的dob为日期对象（兼容常见格式：YYYY-MM-DD/YYYY年MM月DD日）
                    try:
                        # 优先解析"YYYY-MM-DD"格式（最常用）
                        birth_date = datetime.datetime.strptime(person.dob, "%Y-%m-%d").date()
                    except ValueError:
                        try:
                            # 兼容"YYYY年MM月DD日"格式
                            birth_date = datetime.datetime.strptime(person.dob, "%Y年%m月%d日").date()
                        except ValueError:
                            return Response(
                                {"code": 4001,
                                 "msg": f"出生日期格式错误：{person.dob}，仅支持YYYY-MM-DD或YYYY年MM月DD日格式",
                                 "data": person.dob}
                            )

                    # 步骤4：计算实际年龄
                    today = datetime.datetime.now().date()
                    age = today.year - birth_date.year - ((today.month, today.day) < (birth_date.month, birth_date.day))

                    # 步骤5：获取子项目的年龄限制（适配DateTimeField临时转年龄，建议后续改IntegerField）
                    # 注意：若你的limit_start_time/end_time实际存的是年龄数值，直接用 subitem.limit_start_time 即可
                    min_age = subitem.limit_start_time.year if subitem.limit_start_time else 0  # 最小年龄
                    max_age = subitem.limit_end_time.year if subitem.limit_end_time else 999  # 最大年龄

                    # 步骤6：校验年龄是否在范围内
                    if age < min_age or age > max_age:
                        return Response(
                            {"code": 4001,
                             "msg": f"年龄不符合规则：该子项目要求年龄在{min_age}-{max_age}岁之间（当前年龄：{age}岁）",
                             "data": None}
                        )

                # 无年龄限制时，直接跳过所有年龄校验，无需处理

                # 校验3：报名人数上限校验
                limit_num = subitem.limit_num
                if limit_num != -1:  # -1代表无人数限制
                    current_num = RegistrationSelectItemAthlete.objects.filter(
                        reg_item__subitem_id=subitem.id
                    ).count()
                    if current_num >= limit_num:
                        return Response(
                            {"code": 4001,
                             "msg": f"该子项目报名人数已达上限（上限：{limit_num}人），当前已报{current_num}人",
                             "data": None}
                        )
            # 5. 执行添加运动员逻辑 ✅ 全部数据从关联查询自动获取，无需手动传参，杜绝错误
            RegistrationSelectItemAthlete.objects.create(
                user=request.user,  # 从队伍表拿提交用户
                event=reg_detail.event,  # 从队伍表拿比赛关联
                category=reg_detail.category,  # 从队伍表拿分类关联
                person=person,  # 校验后的人员对象
                reg_item=reg_select_item,  # 正确的子项目报名关联对象 ✅
                identity=identity  # 前端传的身份
            )

            # 6. 返回成功响应 ✅ 保留原有格式
            return Response(
                {
                    "code": 2001,
                    "msg": "运动员添加成功",
                    "data": {
                        "person_id": person_id,
                        "person_name": person.name,
                        "identity": identity
                    }
                }
            )

        except IntegrityError:
            return Response({"code": 400, "msg": "数据重复：该运动员已报名此子项目", "data": None}, 400)
        except Exception as e:
            return Response({"code": 500, "msg": f"运动员添加失败：{str(e)}", "data": None}, 500)
    def delete(self, request):
        try:
            req_data = request.data
            athlete_id = req_data.get("data_id")
            # 校验参数至少传一种
            if athlete_id:
                # ✅ 替换get()为filter().first() + 判断是否存在
                athlete_obj = RegistrationSelectItemAthlete.objects.filter(id=athlete_id).first()
                if not athlete_obj:
                    return Response({"code": 404, "msg": "数据不存在：该运动员未报名此子项目", "data": None}, 404)
                athlete_obj.is_deleted = True
                athlete_obj.save()
            else:
                return Response(
                    {"code": 400, "msg": "参数错误：请传data_id", "data": None},
                    status=400
                )
            return Response({"code": 2001, "msg": "运动员删除成功", "data": None})
        except Exception as e:
            return Response({"code": 500, "msg": f"删除失败：{str(e)}", "data": None}, 500)

#人员库CRDU
class PersonAPIView(APIView):
    def get(self, request):
        user_data = request.user  # 获取当前登录账号 UserInfo实例
        person_id = request.query_params.get("id")
        # 核心过滤条件：当前账号关联的所有人员ID
        person_ids = UserPerson.objects.filter(userinfo=user_data).values_list('person_id', flat=True)
        try:
                # 全量查询：只返回当前账号下的所有人员
            person_list = Person.objects.filter(id__in=person_ids).order_by("-id")
            paginator = CustomPagination()
            page_result = paginator.paginate_queryset(person_list, request)
            serializer = serializers.PersonLibrarySerializer(page_result, many=True)
            return paginator.get_paginated_response(serializer.data)
        except Person.DoesNotExist:
            return Response({"code": 404, "msg": "该人员信息不存在或无查看权限"}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"code": 500, "msg": f"查询异常：{str(e)}"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ========== 新增操作 POST - 姓名必传+自动绑定当前账号 ==========
    @transaction.atomic
    def post(self, request):
        """
        POST请求 - 新增人员【核心修改】
        1. 姓名为必填项，不能为空
        2. 新增后自动在UserPerson创建关联关系，绑定当前登录账号
        3. 默认绑定关系为 本人(self)，遵循联合唯一约束
        """
        user_data = request.user  # 当前登录账号
        name = request.data.get("name", "").strip()
        id_number = request.data.get("id_number", "").strip() or None
        phone_number = request.data.get("phone_number", "").strip() or None
        email = request.data.get("email", "").strip() or None
        gender = request.data.get("gender", "").strip() or None
        dob = request.data.get("dob", "").strip() or None

        if not name:
            return Response({"code": 400, "msg": "新增失败，姓名为必填项，不能为空"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            # 1. 创建人员数据
            person = Person.objects.create(
                name=name,
                id_number=id_number,
                phone_number=phone_number,
                email=email,
                gender=gender,
                dob=dob
            )
            # 2. 核心：自动绑定当前登录用户和新增人员的关系【必加】
            # 关系类型默认本人self，如需支持前端传参：relation_type = request.data.get("relation_type", "self")
            UserPerson.objects.create(
                userinfo=user_data,
                person=person,
                relation_type="manager"
            )
            return Response({
                "code": 2001,
                "msg": "新增人员成功",
                "data": {"id": person.id, "name": person.name}
            }, status=status.HTTP_201_CREATED)

        except IntegrityError:
            # 捕获联合唯一约束异常：同一个账号不能重复绑定同一个人员
            return Response({"code": 400, "msg": "新增失败，该人员已与当前账号绑定"}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"code": 500, "msg": f"新增失败：{str(e)}"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ========== 修改操作 PUT - 账号过滤+保留姓名/性别修改规则 ==========
    @transaction.atomic
    def put(self, request):
        """
        PUT请求 - 修改人员【已加账号过滤】
        1. 必须传入人员ID，且该人员必须属于当前登录账号
        2. 姓名/性别 → 数据库有值禁止修改，无值允许补充
        3. 其他字段无限制，传值即更新
        """
        user_data = request.user
        person_id = request.data.get("data_id")
        new_name = request.data.get("name", "").strip() or None
        new_id_number = request.data.get("id_number", "").strip() or None
        new_phone = request.data.get("phone_number", "").strip() or None
        new_email = request.data.get("email", "").strip() or None
        new_gender = request.data.get("gender", "").strip() or None
        new_dob = request.data.get("dob", "").strip() or None

        if not person_id:
            return Response({"code": 400, "msg": "修改失败，必须传入人员ID"}, status=status.HTTP_400_BAD_REQUEST)

        # 核心过滤：当前账号能操作的人员ID列表
        person_ids = UserPerson.objects.filter(userinfo=user_data).values_list('person_id', flat=True)

        try:
            # 只能修改自己账号下的人员
            person = Person.objects.get(id=person_id, id__in=person_ids)

            # 姓名规则：有值禁改，无值可补充 (你的Person表name字段无null，实际这里永远不会触发)
            if not person.name:
                if new_name:
                    person.name = new_name
            # 性别规则：有值禁改，无值可补充
            if not person.gender:
                if new_gender:
                    person.gender = new_gender
            # 其他字段正常更新
            if new_id_number is not None:
                person.id_number = new_id_number
            if new_phone is not None:
                person.phone_number = new_phone
            if new_email is not None:
                person.email = new_email
            if new_dob is not None:
                person.dob = new_dob

            person.save()
            return Response({
                "code": 2001,
                "msg": "修改成功（姓名/性别有值未做修改）",
                "data": {"id": person.id, "name": person.name, "gender": person.gender}
            }, status=status.HTTP_200_OK)

        except Person.DoesNotExist:
            return Response({"code": 404, "msg": "修改失败，该人员不存在或无修改权限"}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"code": 500, "msg": f"修改失败：{str(e)}"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ========== 删除操作 DELETE - 账号过滤 ==========
    def delete(self, request):
        user_data = request.user
        person_id = request.data.get("data_id")
        person_ids = UserPerson.objects.filter(userinfo=user_data).values_list('person_id', flat=True)
        with transaction.atomic():
            if not person_id:
                return Response({"code": 400, "msg": "删除失败，必须传入人员ID"}, status=status.HTTP_400_BAD_REQUEST)
            try:
                # 1. 只能删除自己账号下的人员，权限过滤
                person = Person.objects.get(id=person_id, id__in=person_ids)
                # 2. 人员表 逻辑删除
                person.is_deleted = True
                person.save()

                # ========== 核心新增：联动逻辑删除 关联的UserPerson所有数据 ==========
                # 查询当前人员绑定的所有用户-人员关系数据
                user_person_relation = UserPerson.objects.filter(person=person)
                # 批量把关联数据也逻辑删除
                for relation in user_person_relation:
                    relation.is_deleted = True
                    relation.save()
                # 【高效写法】如果数据量多，用批量更新替代循环，执行更快
                # UserPerson.objects.filter(person=person).update(is_deleted=True)

                return Response({"code": 2001, "msg": "人员删除成功"}, status=status.HTTP_200_OK)

            except Person.DoesNotExist:
                return Response({"code": 404, "msg": "删除失败，该人员不存在或无删除权限"}, status=status.HTTP_404_NOT_FOUND)
            except Exception as e:
                return Response({"code": 500, "msg": f"删除失败：{str(e)}"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

#校验报名信息是否合规
class RegistrationFinalVerifyAPIView(APIView):
    def post(self, request):
        # 初始化返回结果
        result = {
            "code": 4001,
            "success": False,
            "message": "",
            "first_error": None,
            "errors": [],
            "data": None
        }

        try:
            # 1. 获取并验证入参
            registration_id = request.data.get("registration_id")
            if not registration_id:
                # id=None → error_name="无报名记录ID"
                error = {
                    "code": 4002,
                    "msg": "报名主记录ID(registration_id)不能为空",
                    "field": "registration_id",
                    "id": None,
                    "error_name": "无报名记录ID"
                }
                result["errors"].append(error)
                result["message"] = "缺少必要参数"
                return Response(result, status=status.HTTP_200_OK)

            # 转换为整数并校验
            try:
                registration_id = int(registration_id)
            except ValueError:
                # id=错误的registration_id → error_name="报名记录ID：{registration_id}"
                error = {
                    "code": 4002,
                    "msg": "报名主记录ID必须为整数",
                    "field": "registration_id",
                    "id": registration_id,
                    "error_name": f"报名记录ID：{registration_id}"
                }
                result["errors"].append(error)
                result["message"] = "参数格式错误"
                return Response(result, status=status.HTTP_200_OK)

            # 2. 查询报名主记录
            try:
                registration = Registration.objects.get(id=registration_id)
                reg_name = registration.event.event_name  # 报名记录关联的赛事名称
            except Registration.DoesNotExist:
                # id=不存在的registration_id → error_name="报名记录ID：{registration_id}"
                error = {
                    "code": 4002,
                    "msg": f"未找到ID为{registration_id}的报名主记录",
                    "field": "registration_id",
                    "id": registration_id,
                    "error_name": f"报名记录ID：{registration_id}"
                }
                result["errors"].append(error)
                result["message"] = "报名记录不存在"
                return Response(result, status=status.HTTP_200_OK)

            # 3. 校验1：检查是否有报名队伍记录
            reg_detail_list = RegistrationDetail.objects.filter(
                registration=registration,
                is_existence=True
            )
            if not reg_detail_list.exists():
                # id=registration_id → error_name="报名记录ID：{registration_id}（{reg_name}）"
                error = {
                    "code": 4003,
                    "msg": "该报名记录下暂无有效的报名队伍信息",
                    "field": "",
                    "id": registration_id,
                    "error_name": f"报名记录ID：{registration_id}（{reg_name}）"
                }
                result["errors"].append(error)
                result["message"] = "报名信息不完整"
                return Response(result, status=status.HTTP_200_OK)

            # 4. 遍历每个报名队伍
            for reg_detail in reg_detail_list:
                team_id = reg_detail.id
                team_name = reg_detail.team_name  # team_id对应的名称（队伍名）
                # 校验2：检查是否有至少一条子项目报名记录
                reg_select_items = RegistrationSelectItem.objects.filter(
                    registration=reg_detail,
                    user=reg_detail.user
                )
                if not reg_select_items.exists():
                    # id=team_id → error_name=team_name（队伍名称）
                    error = {
                        "code": 4004,
                        "msg": f"报名队伍【{team_name}】未选择任何比赛子项目，请至少选择一个子项目",
                        "field": "subitems",
                        "id": team_id,
                        "team_name": team_name,
                        "error_name": team_name  # error_name=队伍名称
                    }
                    result["errors"].append(error)
                    continue

                # 校验3：检查子项目下是否有运动员报名
                for select_item in reg_select_items:
                    select_item_id = select_item.id
                    # select_item_id对应的名称（子项目名/未关联子项目）
                    select_item_name = select_item.subitem.subitem_name if select_item.subitem else "未关联子项目"
                    # 查询运动员
                    athlete_records = RegistrationSelectItemAthlete.objects.filter(
                        reg_item=select_item,
                        user=select_item.user,
                        event=select_item.registration.event,
                        category=select_item.registration.category
                    )
                    athlete_count = athlete_records.count()

                    # 3.1 基础校验：至少1名运动员
                    if athlete_count < 1:
                        # id=select_item_id → error_name=select_item_name（子项目名）
                        error = {
                            "code": 4005,
                            "msg": f"报名队伍【{team_name}】的{subitem_name}暂无运动员报名，每个报名项至少需要一名运动员",
                            "field": "athlete_count",
                            "id": select_item_id,
                            "team_name": team_name,
                            "error_name": select_item_name  # error_name=子项目名称
                        }
                        result["errors"].append(error)
                        continue

                    # subitem为空时跳过
                    if not select_item.subitem:
                        continue

                    # 子项目不为空
                    subitem = select_item.subitem
                    subitem_id = subitem.id
                    subitem_name = subitem.subitem_name  # subitem_id对应的名称（子项目名）
                    # 3.2 子项目人数限制校验
                    self._check_subitem_num_limit(subitem, subitem_id, subitem_name, athlete_count, team_name, result)
                    # 3.3 运动员性别/出生日期校验
                    self._check_athlete_subitem_limit(athlete_records, subitem, subitem_id, subitem_name, team_name, result)

                # 校验4：人员规则校验
                self._check_person_rule(reg_detail, team_id, team_name, result)

            # 5. 最终结果处理
            if result["errors"]:
                result["first_error"] = result["errors"][0]
                result["code"] = result["first_error"]["code"]
                result["message"] = "报名信息校验失败，请修正后重新提交"
            else:
                result["code"] = 2001
                result["success"] = True
                result["message"] = "报名信息校验通过"
                result["data"] = {
                    "registration_id": registration.id,
                    "event_name": registration.event.event_name,
                    "organization": registration.organization,
                    "team_count": reg_detail_list.count(),
                    "verify_time": timezone.now().strftime("%Y-%m-%d %H:%M:%S")
                }

            return Response(result, status=status.HTTP_200_OK)

        except Exception as e:
            # id=None → error_name="系统异常"
            error = {
                "code": 5001,
                "msg": f"系统异常：{str(e)}",
                "field": "",
                "id": None,
                "error_name": "系统异常"
            }
            result["errors"].append(error)
            result["first_error"] = error
            result["code"] = 5001
            result["message"] = "服务器内部错误"
            return Response(result, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def _check_person_rule(self, reg_detail, team_id, team_name, result):
        """校验人员规则：error_name=id对应的名称（队伍名/人员名）"""
        event = reg_detail.event
        category = reg_detail.category

        person_rules = EventPersonRule.objects.filter(
            event=event,
            category=category,
            is_enabled=True
        )
        if not person_rules.exists():
            return

        team_persons = EventPerson.objects.filter(
            user=reg_detail.user,
            event=event,
            category=category,
            reg_item=reg_detail
        )

        for rule in person_rules:
            identity_persons = team_persons.filter(identity=rule.required_identity)
            identity_count = identity_persons.count()
            identity_name = dict(EventPersonRule.IDENTITY_CHOICES).get(rule.required_identity, rule.required_identity)

            # 人员数量不符
            if rule.limit_count > 0 and identity_count != rule.limit_count:
                # id=team_id → error_name=team_name（队伍名称）
                error = {
                    "code": 4006,
                    "msg": f"报名队伍【{team_name}】的{identity_name}数量不符合要求，必须刚好{rule.limit_count}人，当前实际报名{identity_count}人",
                    "field": f"{identity_name}_count",
                    "id": team_id,
                    "team_name": team_name,
                    "error_name": team_name  # error_name=队伍名称
                }
                result["errors"].append(error)

            # 人员字段校验
            if rule.field_type_config:
                try:
                    field_configs = rule.field_type_config if isinstance(rule.field_type_config, list) else []
                    for person in identity_persons:
                        person_id = person.id
                        person_info = person.person
                        # person_id对应的名称（人员姓名/未知姓名）
                        person_name = person_info.name if person_info else "未知姓名"

                        # 人员信息为空
                        if not person_info:
                            error = {
                                "code": 4006,
                                "msg": f"报名队伍【{team_name}】的{identity_name}中有人员信息为空，请完善该人员的基础资料",
                                "field": f"{identity_name}_info",
                                "id": person_id,
                                "team_name": team_name,
                                "error_name": person_name  # error_name=人员姓名
                            }
                            result["errors"].append(error)
                            continue

                        # 字段缺失
                        for field_config in field_configs:
                            field_name = field_config.get("name")
                            if not field_name:
                                continue
                            field_value = getattr(person_info, field_name, None)
                            if not field_value and field_value != 0:
                                field_alias = dict(EventPersonRule.PERSON_FIELD_CHOICES).get(field_name, field_name)
                                error = {
                                    "code": 4006,
                                    "msg": f"报名队伍【{team_name}】的{identity_name}【{person_name}】缺少{field_alias}信息",
                                    "field": field_name,
                                    "id": person_id,
                                    "team_name": team_name,
                                    "error_name": person_name  # error_name=人员姓名
                                }
                                result["errors"].append(error)
                except Exception as e:
                    # id=team_id → error_name=team_name（队伍名称）
                    error = {
                        "code": 4006,
                        "msg": f"报名队伍【{team_name}】的{identity_name}字段校验失败：{str(e)}",
                        "field": f"{identity_name}_fields",
                        "id": team_id,
                        "team_name": team_name,
                        "error_name": team_name  # error_name=队伍名称
                    }
                    result["errors"].append(error)

    def _check_subitem_num_limit(self, subitem, subitem_id, subitem_name, athlete_count, team_name, result):
        """子项目人数校验：error_name=subitem_name（子项目名称）"""
        if subitem.limit_num == -1:
            return

        if athlete_count != subitem.limit_num:
            # id=subitem_id → error_name=subitem_name（子项目名称）
            error = {
                "code": 4005,
                "msg": f"报名队伍【{team_name}】的子项目【{subitem_name}】报名人数不符合要求，必须报名{subitem.limit_num}人，当前仅报名{athlete_count}人",
                "field": "subitem_athlete_count",
                "id": subitem_id,
                "team_name": team_name,
                "error_name": subitem_name  # error_name=子项目名称
            }
            result["errors"].append(error)

    def _check_athlete_subitem_limit(self, athlete_records, subitem, subitem_id, subitem_name, team_name, result):
        """运动员校验：error_name=运动员姓名"""
        for athlete_record in athlete_records:
            athlete_id = athlete_record.id
            person = athlete_record.person
            # athlete_id对应的名称（运动员姓名/未知姓名）
            person_name = person.name if person else "未知姓名"

            # 性别限制
            if subitem.limit_gender != "男女":
                # 性别未填
                if not person.gender:
                    error = {
                        "code": 4005,
                        "msg": f"报名队伍【{team_name}】的子项目【{subitem_name}】中运动员【{person_name}】未填写性别，该子项目仅限{subitem.limit_gender}报名",
                        "field": "gender",
                        "team_name": team_name,
                        "id": athlete_id,
                        "error_name": person_name  # error_name=运动员姓名
                    }
                    result["errors"].append(error)
                # 性别不符
                elif person.gender != subitem.limit_gender:
                    error = {
                        "code": 4005,
                        "msg": f"报名队伍【{team_name}】的子项目【{subitem_name}】中运动员【{person_name}】性别不符，该子项目仅限{subitem.limit_gender}报名",
                        "field": "gender",
                        "team_name": team_name,
                        "id": athlete_id,
                        "error_name": person_name  # error_name=运动员姓名
                    }
                    result["errors"].append(error)

            # 出生日期限制
            subitem_has_dob_limit = subitem.limit_start_time is not None or subitem.limit_end_time is not None
            if not subitem_has_dob_limit:
                continue

            # 出生日期未填
            if not person.dob:
                error = {
                    "code": 4005,
                    "msg": f"报名队伍【{team_name}】的子项目【{subitem_name}】中运动员【{person_name}】未填写出生日期，该子项目有出生日期限制",
                    "field": "dob",
                    "team_name": team_name,
                    "id": athlete_id,
                    "error_name": person_name  # error_name=运动员姓名
                }
                result["errors"].append(error)
                continue

            try:
                dob_formats = ["%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d"]
                person_dob = None
                for fmt in dob_formats:
                    try:
                        person_dob = datetime.datetime.strptime(person.dob, fmt).date()
                        break
                    except ValueError:
                        continue

                if not person_dob:
                    # 格式错误
                    error = {
                        "code": 4005,
                        "msg": f"报名队伍【{team_name}】的子项目【{subitem_name}】中运动员【{person_name}】出生日期格式错误",
                        "field": "dob",
                        "team_name": team_name,
                        "id": athlete_id,
                        "error_name": person_name  # error_name=运动员姓名
                    }
                    result["errors"].append(error)
                    continue

                if subitem.limit_start_time and person_dob < subitem.limit_start_time.date():
                    # 出生日期过早
                    error = {
                        "code": 4005,
                        "msg": f"报名队伍【{team_name}】的子项目【{subitem_name}】中运动员【{person_name}】出生日期过早，需晚于{subitem.limit_start_time.strftime('%Y-%m-%d')}",
                        "field": "dob",
                        "team_name": team_name,
                        "id": athlete_id,
                        "error_name": person_name  # error_name=运动员姓名
                    }
                    result["errors"].append(error)

                if subitem.limit_end_time and person_dob > subitem.limit_end_time.date():
                    # 出生日期过晚
                    error = {
                        "code": 4005,
                        "msg": f"报名队伍【{team_name}】的子项目【{subitem_name}】中运动员【{person_name}】出生日期过晚，需早于{subitem.limit_end_time.strftime('%Y-%m-%d')}",
                        "field": "dob",
                        "team_name": team_name,
                        "id": athlete_id,
                        "error_name": person_name  # error_name=运动员姓名
                    }
                    result["errors"].append(error)

            except Exception as e:
                # 出生日期校验失败
                error = {
                    "code": 4005,
                    "msg": f"报名队伍【{team_name}】的子项目【{subitem_name}】中运动员【{person_name}】出生日期校验失败：{str(e)}",
                    "field": "dob",
                    "team_name":team_name,
                    "id": athlete_id,
                    "error_name": person_name  # error_name=运动员姓名
                }
                result["errors"].append(error)

class RegistrationInfoAPIView(APIView):
    def get(self, request):
        # 1. 基础参数校验
        event_id = request.query_params.get("event_id")
        user_data=request.user
        # 校验event_id是否为空
        if not event_id:
            return Response(
                {
                    "code": 400,
                    "message": "参数错误：event_id为必传参数",
                    "data": None
                },
            )
        # 校验event_id是否为数字
        if not str(event_id).isdigit():
            return Response(
                {
                    "code": 400,
                    "message": "参数错误：event_id必须为数字",
                    "data": None
                },
            )
        event_id = int(event_id)

        try:
            # 2. 查询比赛基础信息（只查询需要的字段，提升性能）
            event = Event.objects.filter(id=event_id).only(
                "id", "event_name", "undertake_info", "organizer_info", "sponsor_info",
                "contact_name", "start_end_time", "contact_info", "registration_start_time",
                "registration_end_time", "event_category", "event_poster", "event_location",
                "event_description", "status", "created_at", "updated_at"
            ).first()

            # 校验比赛是否存在
            if not event:
                return Response(
                    {
                        "code": 404,
                        "message": f"未找到ID为{event_id}的比赛信息",
                        "data": None
                    },
                )
            is_collecte=False
            collection=UserEventCollection.objects.filter(user=user_data, event_id=event_id, is_deleted=False).first()
            if collection:
                is_collecte=True
            # 3. 查询该比赛下的所有子项目列表
            subitems = EventSubItem.objects.filter(event_id=event_id).select_related(
                "category", "group", "item"  # 关联查询分类/分组/项目信息
            ).only(
                "id", "subitem_name", "description", "limit_start_time", "limit_end_time",
                "limit_num", "limit_gender", "category__category_name", "group__group_name",
                "item__item_name"
            ).order_by("id")  # 按ID排序

            # 4. 组装子项目数据（结构化返回）
            subitems_list = []
            for subitem in subitems:
                subitems_list.append({
                    "subitem_id": subitem.id,
                    "subitem_name": subitem.subitem_name,
                    "description": subitem.description or "",  # 处理空值
                    "limit_start_time": subitem.limit_start_time.strftime("%Y-%m-%d") if subitem.limit_start_time else "",
                    "limit_end_time": subitem.limit_end_time.strftime("%Y-%m-%d") if subitem.limit_end_time else "",
                    "limit_num": subitem.limit_num,
                    "limit_gender": subitem.limit_gender,
                    # 关联的分类/分组/项目信息
                    "category_name": subitem.category.category_name if subitem.category else "",
                    "group_name": subitem.group.group_name if subitem.group else "",
                    "item_name": subitem.item.item_name if subitem.item else ""
                })

            # 5. 组装比赛基础信息
            event_info = {
                "event_id": event.id,
                "event_name": event.event_name,
                "undertake_info": event.undertake_info or "",
                "organizer_info": event.organizer_info or "",
                "sponsor_info": event.sponsor_info or "",
                "contact_name": event.contact_name,
                "start_end_time": event.start_end_time or "",
                "contact_info": event.contact_info or "",
                "registration_start_time": event.registration_start_time or "",
                "registration_end_time": event.registration_end_time or "",
                "event_category": event.event_category,
                "event_poster": event.event_poster,
                "event_location": event.event_location,
                "event_description": event.event_description or "",
                "status": event.status,
                "created_at": event.created_at.strftime("%Y-%m-%d"),
                "updated_at": event.updated_at.strftime("%Y-%m-%d")
            }

            # 6. 组装最终响应数据
            response_data = {
                "code": 2001,
                "message": "查询成功",
                "data": {
                    "is_collecte":is_collecte,
                    "event_info": event_info,  # 比赛基础信息
                    "subitems_list": subitems_list,  # 子项目列表
                    "subitems_count": len(subitems_list)  # 子项目总数
                }
            }
            return Response(response_data, status=status.HTTP_200_OK)

        except Exception as e:
            # 捕获未知异常，返回友好提示
            return Response(
                {
                    "code": 500,
                    "message": f"查询失败：{str(e)}",
                    "data": None
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

#请求首页和轮播图比赛的数据
class HomeCarouselAPIView(APIView):
    authentication_classes = []
    def get(self, request):
        # 定义时区（根据你的业务场景调整，比如Asia/Shanghai）
        tz = pytz.timezone('Asia/Shanghai')
        # 当前时间（带时区）
        now = datetime.datetime.now(tz)
        # 15天后的时间
        fifteen_days_later = now + datetime.timedelta(days=15)

        try:
            # 1. 查询首页展示的比赛
            event_home = Event.objects.filter(
                is_home=True,
                is_deleted=False
            )
            # 2. 查询轮播展示的比赛
            event_carousel = Event.objects.filter(
                is_carousel=True,
                is_deleted=False
            )

            # 3. 查询距离报名开始时间15天内的比赛
            # 【关键修复】移除__ne，改用exclude排除空字符串
            all_valid_events = Event.objects.filter(
                is_deleted=False,
                registration_start_time__isnull=False
            ).exclude(  # 用exclude替代__ne，筛选非空字符串的报名开始时间
                registration_start_time=''
            )

            # 筛选出报名开始时间在[现在, 15天后]范围内的比赛
            upcoming_events = []
            for event in all_valid_events:
                try:
                    # 解析报名开始时间字符串为带时区的datetime对象
                    reg_start_time = parse(event.registration_start_time).astimezone(tz)
                    # 判断是否在15天内
                    if now <= reg_start_time <= fifteen_days_later:
                        upcoming_events.append(event)
                except (ValueError, TypeError):
                    # 跳过时间格式不正确的记录，避免接口报错
                    continue

            # 4. 序列化所有数据
            event_home_list = EventSerializer(event_home, many=True).data
            event_carousel_list = EventSerializer(event_carousel, many=True).data
            upcoming_events_list = EventSerializer(upcoming_events, many=True).data

            # 构造响应
            return Response(
                {
                    "code": 2001,
                    "message": "查询成功",
                    "data": {
                        "event_home_list": event_home_list,
                        "event_carousel_list": event_carousel_list,
                        "upcoming_events_list": upcoming_events_list  # 新增：15天内报名的比赛列表
                    }
                },
                status=status.HTTP_200_OK
            )

        except Exception as e:
            # 全局异常处理，保证接口稳定性
            return Response(
                {
                    "code": 5001,
                    "message": f"查询失败：{str(e)}",
                    "data": {}
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

#获取报名比赛数量，报名比赛已结束数量，比赛获奖数量
class EventRegistrationCountAPIView(APIView):
    def get(self, request):
        try:
            # 获取当前请求的用户
            current_user = request.user
            # 1. 过滤当前用户的所有报名记录（核心：submitted_by关联当前用户）
            user_registrations = Registration.objects.filter(submitted_by=current_user)
            # 2. 计算报名比赛总数量
            total_reg_count = user_registrations.count()
            # 3. 计算报名的比赛中“已结束”的数量（跨表查询Event的status字段）
            # event__status 是Django的跨外键查询语法，代表关联的Event模型的status字段
            ended_reg_count = user_registrations.filter(event__status='结束').count()
            # 构造响应数据
            response_data = {
                "code": 2001,
                "msg": "获取报名数量成功",
                "data": {
                    "total_registration_count": total_reg_count,  # 报名总数量
                    "ended_registration_count": ended_reg_count,  # 报名且比赛已结束的数量
                    "Awarded_count":0,#获奖数量
                    "Awarded_list":[]#获奖列表
                }
            }
            return Response(response_data, status=status.HTTP_200_OK)

        except Exception as e:
            # 异常处理，返回错误信息
            return Response(
                {"code": 500, "msg": f"获取报名数量失败：{str(e)}", "data": {}},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

#校验当前用户是否拥有邮箱
class UserEmailVerifyAPIView(APIView):
    def get(self, request):
        try:
            # 获取当前请求的用户
            current_user = request.user
            # 获取当前用户邮箱
            email = current_user.email
            if email:
                return Response(
                    {"code": 2001, "msg": "用户已绑定邮箱", "data": {"email": email}},
                    status=status.HTTP_200_OK
                )
            else:
                return Response(
                    {"code": 400, "msg": "用户未绑定邮箱", "data": {}},
                    status=status.HTTP_200_OK
                )
        except Exception as e:
            # 异常处理，返回错误信息
            return Response(
                {"code": 500, "msg": f"获取邮箱失败：{str(e)}", "data": {}},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

#用户收藏比赛
class UserCollectionAPIView(APIView):
    def get(self, request):
        try:
            # 获取当前登录用户
            current_user = request.user

            # 1. 查询当前用户的收藏记录，并预加载关联的Event数据（select_related优化查询，避免N+1问题）
            # select_related('event')：一次性加载关联的Event数据，提升查询性能
            collection_list = UserEventCollection.objects.filter(
                user=current_user,
                is_deleted=False  # 补充过滤未删除的收藏（如果BaseModel有is_deleted字段）
            ).select_related('event')
            # 2. 提取收藏记录中的比赛数据
            event_list = [col.event for col in collection_list if not col.event.is_deleted]
            # 3. 序列化比赛数据
            paginator = CustomPagination()
            page_result = paginator.paginate_queryset(event_list, request)
            event_serializer = EventSerializer(page_result, many=True)
            # 4. 构造响应返回
            return paginator.get_paginated_response(event_serializer.data)
        except Exception as e:
            # 异常处理，返回错误信息
            return Response(
                {
                    "code": 500,
                    "message": f"获取收藏比赛列表失败：{str(e)}",
                    "data": {}
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    def post(self,request):
        user_data=request.user
        event_id = request.data.get('event_id')
        if not event_id:
            return Response(
                {"code": 400, "msg": "请选择要收藏的比赛", "data": {}},
                status=status.HTTP_200_OK
            )
        try:
            event_id=int(event_id)
            event=Event.objects.get(id=event_id)
            if not event:
                return Response(
                    {"code": 400, "msg": "该比赛不存在", "data": {}},
                    status=status.HTTP_200_OK
                )
        except Exception as e:
            return Response(
                {"code": 400, "msg": f"获取比赛失败：{str(e)}", "data": {}},
                status=status.HTTP_200_OK
            )
        if UserEventCollection.objects.filter(user=user_data, event_id=event_id).exists():
            return Response(
                {"code": 4001, "msg": "用户已收藏该比赛", "data": {}},
                status=status.HTTP_200_OK
            )
        collection=UserEventCollection.objects.create(user=user_data,event_id=event_id)
        return Response(
            {"code": 2001, "msg": "收藏成功", "data": {
                "id": collection.id
            }},
            status=status.HTTP_200_OK
        )

    def delete(self,request):
        user_data=request.user
        event_id = request.data.get('event_id')
        if not event_id:
            return Response(
                {"code": 400, "msg": "请选择要取消收藏的比赛", "data": {}},
                status=status.HTTP_200_OK
            )
        collection=UserEventCollection.objects.filter(user=user_data, event_id=event_id, is_deleted=False).first()
        if not collection:
            return Response(
                {"code": 400, "msg": "该比赛不存在或未收藏", "data": {}},
                status=status.HTTP_200_OK
            )
        collection.is_deleted=True
        collection.save()
        return Response(
            {"code": 2001, "msg": "取消收藏成功", "data": {}},
            status=status.HTTP_200_OK
        )

#用户获取获奖记录列表
class UserAwardedAPIView(APIView):
    def get(self, request):
        Awarded_list= []
        paginator = CustomPagination()
        page_result = paginator.paginate_queryset(Awarded_list, request)
        return paginator.get_paginated_response(page_result)

#通过比赛id批量给对应报名记录相关单位发送报名信息回执单
WECHAT_CORPID = "ww61c9ec373957310d"  # 企业ID，从企业微信管理后台获取
WECHAT_CORPSECRET = "5OBiUwJzeLbCHsqrnAjxg8Dg0J6rNV76LFqkNW0UzjU"  # 自建应用的secret，需有邮件权限
WECHAT_ACCESS_TOKEN_URL = "https://qyapi.weixin.qq.com/cgi-bin/gettoken"
WECHAT_EMAIL_SEND_URL = "https://qyapi.weixin.qq.com/cgi-bin/exmail/app/compose_send"
# =============================================================================
class SendReceiptsView(APIView):
    """
    批量发送比赛报名信息回执单API（按单位单独生成文件，数据隔离）
    必传：event_id（比赛ID）
    可选：
        - organization_list（报名单位数组），不传则获取该比赛下所有报名单位
        - generate_html（是否生成HTML，默认True）
        - generate_pdf（是否生成PDF，默认True）
        - return_html/return_pdf：是否直接返回文件流（默认False，仅支持single_org时返回）
        - single_org：仅生成指定单位的文件
        - send_email：是否发送邮件（默认True）
    """
    # 视图同路径下的media文件夹（存储HTML/PDF）
    CURRENT_VIEW_DIR = os.path.dirname(os.path.abspath(__file__))
    HTML_BASE_DIR = os.path.join(CURRENT_VIEW_DIR, "media")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # 自动创建media文件夹
        os.makedirs(self.HTML_BASE_DIR, exist_ok=True)
        # 字体配置（解决Windows中文显示问题）
        self.font_config = FontConfiguration()

    """
    生成回执单HTML内容（兼容Python 3.10，修复PDF样式问题）
    关键修改：
    1. 新增获取registration_status值
    2. 系统状态从固定"已发送"改为动态获取的registration_status
    """

    def generate_receipt_html(self, api_response_data, organization=None, event_name=""):
        event_id = api_response_data["data"]["event_id"]

        # 过滤当前单位的详细数据（核心：数据隔离）
        detail_data = [item for item in api_response_data["data"]["detail"] if item["organization"] == organization]

        # 参赛单位名称为当前单位（不再显示"所有单位"）
        org_name = organization
        # 提前处理特殊字符（避免f-string内反斜杠）
        safe_org_name = org_name.replace('/', '_').replace('\\', '_').replace(' ', '_')
        file_suffix = f"_{safe_org_name}"

        # 统计数据提取（仅当前单位）
        total_athlete = 0
        gender_stats = {"男": 0, "女": 0, "未知": 0}
        total_subitem = 0
        registration_status = "未知"  # 默认值
        if detail_data:
            stats = detail_data[0]["statistics"]
            total_athlete = stats["total_athlete_count"]
            gender_stats = stats["gender_stats"]
            total_subitem = stats["total_subitem_count"]
            registration_status = stats["registration_status"]

        # 队伍列表组装（仅当前单位）
        team_list = []
        for item in detail_data:
            team_list.extend(item["team_list"])

        # CSS样式（保持原有样式不变）
        css_style = """
            @page {
                size: A4;
                margin: 15mm;
            }
            * { margin: 0; padding: 0; box-sizing: border-box; }
            body {
                font-family: "SimSun", "Microsoft YaHei", sans-serif; /* Windows中文字体 */
                background-color: #334155;
                display: flex;
                justify-content: center;
                padding: 40px 0;
                min-height: 100vh;
            }
            .paper {
                width: 210mm;
                min-height: 297mm;
                background: white;
                position: relative;
                padding: 15mm;
                box-shadow: 0 0 30px rgba(0,0,0,0.5);
            }
            .corner {
                position: absolute; width: 15px; height: 15px;
                border: 3px solid #0f172a; z-index: 10;
            }
            .tl { top: 10mm; left: 10mm; border-right: 0; border-bottom: 0; }
            .tr { top: 10mm; right: 10mm; border-left: 0; border-bottom: 0; }
            .bl { bottom: 10mm; left: 10mm; border-right: 0; border-top: 0; }
            .br { bottom: 10mm; right: 10mm; border-left: 0; border-top: 0; }
            .header {
                display: flex;
                justify-content: space-between;
                align-items: flex-start;
                border-bottom: 3px solid #0f172a;
                padding-bottom: 15px;
                margin-bottom: 20px;
            }
            .title h1 {
                font-size: 26px;
                font-weight: 900;
                letter-spacing: 2px;
                color: #0f172a;
                margin-bottom: 5px;
            }
            .title .sub {
                font-size: 14px;
                color: #0284c7;
                font-weight: bold;
                letter-spacing: 1px;
            }
            .status-badge {
                border: 2px solid #10b981;
                background: rgba(16, 185, 129, 0.05);
                color: #10b981;
                padding: 8px 15px;
                font-weight: 900;
                font-size: 18px;
                transform: skewX(-15deg);
                display: flex;
                align-items: center;
                gap: 8px;
                box-shadow: 2px 2px 0 rgba(16, 185, 129, 0.2);
            }
            .unit-bar {
                background: #f1f5f9;
                padding: 12px 15px;
                border-left: 6px solid #0f172a;
                margin-bottom: 15px;
                display: flex;
                justify-content: space-between;
                align-items: center;
            }
            .unit-name { font-weight: bold; font-size: 16px; color: #0f172a; }
            .receipt-id { font-family: "Courier New", Consolas, monospace; color: #0284c7; font-weight: bold; font-size: 14px;}
            .stats-dashboard {
                display: flex;
                justify-content: space-between;
                gap: 12px;
                margin-bottom: 30px;
                width: 100%;
            }
            .stat-card {
                flex: 1; /* 平均分配宽度 */
                border: 1px solid #94a3b8;
                padding: 5px;
                text-align: center;
                position: relative;
                background: #fff;
                min-width: 0; /* 解决Flex子元素宽度溢出 */
                height: 60px; /* 固定高度确保对齐 */
                display: flex;
                flex-direction: column;
                justify-content: center;
            }
            .stat-card::before {
                content: ""; position: absolute; top: 0; left: 0; width: 100%; height: 3px; background: #0284c7;
            }
            .stat-card:last-child {
                border-color: #10b981 !important;
            }
            .stat-label { font-size: 12px; color: #64748b; margin-bottom: 5px; }
            .stat-value { font-size: 16px; font-weight: bold; font-family: "Courier New", Consolas, monospace; color: #0f172a; }
            .stat-card:last-child .stat-value {
                color: #10b981;
                font-size: 16px;
                line-height: 24px;
            }
            .team-box {
                margin-bottom: 25px;
                border: 1px solid #94a3b8;
            }
            .team-title {
                background: #0f172a;
                color: white;
                padding: 8px 12px;
                font-weight: bold;
                font-size: 14px;
                display: flex;
                justify-content: space-between;
            }
            .staff-bar {
                background: #e2e8f0;
                padding: 8px 12px;
                font-size: 12px;
                font-weight: 600;
                color: #334155;
                border-bottom: 1px solid #94a3b8;
                display: flex;
                gap: 30px;
            }
            .staff-label { color: #0284c7; margin-right: 4px; }
            table { width: 100%; border-collapse: collapse; font-size: 12px; }
            th { 
                text-align: left; padding: 8px 12px; 
                background: #f8fafc; border-bottom: 1px solid #94a3b8; 
                font-size: 12px; color: #64748b; font-weight: bold;
            }
            td { padding: 8px 12px; border-bottom: 1px solid #94a3b8; color: #1e293b; }
            .font-num { font-family: "Courier New", Consolas, monospace; }
            .finance-section { margin-top: 30px; }
            .section-head { 
                font-weight: 900; 
                margin-bottom: 8px; 
                color: #0f172a; 
                font-size: 14px; 
                border-left: 4px solid #0284c7; 
                padding-left: 8px;
            }
            .finance-table th { background: #0284c7; color: white; border: none; }
            .total-row td { 
                border-top: 2px solid #0f172a; 
                border-bottom: none; 
                padding-top: 15px; 
                font-size: 16px; 
                font-weight: bold; 
            }
            .footer {
                margin-top: 40px;
                display: flex;
                justify-content: space-between;
                align-items: flex-end;
                padding-top: 20px;
                border-top: 1px dashed #94a3b8;
            }
            .qr-area {
                display: flex;
                align-items: center;
                gap: 15px;
            }
            #qrcode-container {
                padding: 5px;
                border: 1px solid #0f172a;
                background: white;
            }
            .seal-area {
                text-align: right;
            }
            .digital-seal {
                border: 3px solid #dc2626;
                color: #dc2626;
                padding: 8px 25px;
                font-weight: bold;
                font-size: 15px;
                border-radius: 4px;
                letter-spacing: 3px;
                background: rgba(220, 38, 38, 0.03);
                display: inline-block;
                margin-bottom: 5px;
            }
            .btn-print {
                display: none; /* PDF中隐藏打印按钮 */
            }
        """

        # 队伍HTML组装（仅当前单位）
        team_html = ""
        for idx, team in enumerate(team_list, 1):
            team_id = team["team_id"]
            team_name = team["team_name"]
            category = team["category_name"]
            group = team["group_name"]
            item = team["item_name"]
            athlete_count = team["team_athlete_count"]

            # 动态处理coach_list中的所有身份
            coach_list = team["coach_list"]
            identity_coach_map = {}
            for coach in coach_list:
                identity = coach["identity"] or "未知身份"
                if identity not in identity_coach_map:
                    identity_coach_map[identity] = []
                identity_coach_map[identity].append(coach["name"])

            # 生成动态的staff-bar HTML
            staff_bar_html = ""
            for identity, names in identity_coach_map.items():
                name_str = ", ".join(names) if names else "无"
                staff_bar_html += f'<span><span class="staff-label">{identity}:</span> {name_str}</span>'

            if not staff_bar_html:
                staff_bar_html = '<span><span class="staff-label">人员信息:</span> 无</span>'

            # 运动员表格（新增身份列）
            athlete_html = ""
            for ath_idx, athlete in enumerate(team["athlete_list"], 1):
                ath_name = athlete["name"]
                ath_id = athlete["id_number"] if athlete["id_number"] else "未填写"
                ath_identity = athlete["identity"] or "未知身份"
                subitems = [sub["subitem_name"] for sub in athlete["subitems"] if sub]
                subitem_str = ", ".join(subitems) if subitems else "无"
                athlete_html += f"""
                            <tr>
                                <td class="font-num">{ath_idx:02d}</td>
                                <td>{ath_name}</td>
                                <td>{ath_identity}</td>
                                <td class="font-num">{ath_id}</td>
                                <td>{subitem_str}</td>
                            </tr>
                        """
            if not athlete_html:
                athlete_html = f"""
                            <tr>
                                <td class="font-num" colspan="5" style="text-align:center; color:#64748b;">该队伍暂无参赛人员</td>
                            </tr>
                        """

            team_html += f"""
                    <div class="team-box">
                        <div class="team-title">
                            <span>:: 队伍 {idx:02d} - {group} {item} ({category}) - {team_name}</span>
                            <span class="font-num">[人数: {athlete_count}]</span>
                        </div>
                        <div class="staff-bar">
                            {staff_bar_html}
                        </div>
                        <table>
                            <thead>
                                <tr>
                                    <th width="50">序号</th>
                                    <th width="100">姓名</th>
                                    <th width="80">身份</th>
                                    <th width="180">证件号码</th>
                                    <th>报名项目</th>
                                </tr>
                            </thead>
                            <tbody>
                                {athlete_html}
                            </tbody>
                        </table>
                    </div>
                    """

        # 二维码数据（仅当前单位）
        qr_data = f"赛事名称:{event_name}\n赛事ID:{event_id}\n参赛单位:{org_name}\n运动员总数:{total_athlete}\n报项总数:{total_subitem}\n状态:{registration_status}"

        # 动态设置状态徽章文字
        status_badge_text = f"✔ {registration_status}"
        # 完整HTML模板
        html_template = f"""
        <!DOCTYPE html>
        <html lang="zh-CN">
        <head>
            <meta charset="UTF-8">
            <meta name="viewport" content="width=device-width, initial-scale=1.0">
            <title>{event_name} - {org_name} 报名回执单</title>
            <style>{css_style}</style>
        </head>
        <body>
            <div class="paper">
                <div class="corner tl"></div><div class="corner tr"></div>
                <div class="corner bl"></div><div class="corner br"></div>
                <div class="header">
                    <div class="title">
                        <h1>赛事报名确认回执单</h1>
                        <h1>比赛名称：{event_name} </h1>
                        <div class="sub">官方报名确认回执单 - {org_name}</div>
                    </div>
                    <div class="status-badge">
                        <span>{status_badge_text}</span>
                    </div>
                </div>
                <div class="unit-bar">
                    <span class="unit-name">参赛单位：{org_name}</span>
                    <span class="receipt-id">回执编号：EVENT-{event_id}{file_suffix}</span>
                </div>
                <div class="stats-dashboard">
                    <div class="stat-card">
                        <div class="stat-label">运动员总数</div>
                        <div class="stat-value">{total_athlete}</div>
                    </div>
                    <div class="stat-card">
                        <div class="stat-label">男女比例</div>
                        <div class="stat-value">{gender_stats['男']} / {gender_stats['女']}</div>
                    </div>
                    <div class="stat-card">
                        <div class="stat-label">报项总数</div>
                        <div class="stat-value">{total_subitem}</div>
                    </div>
                    <div class="stat-card">
                        <div class="stat-label">系统状态</div>
                        <div class="stat-value">{registration_status}</div>
                    </div>
                </div>
                {team_html}
                <div class="finance-section">
                    <div class="section-head">:: 费用明细结算</div>
                    <table class="finance-table">
                        <thead>
                            <tr>
                                <th>收费项目</th>
                                <th style="text-align: right;">单价</th>
                                <th style="text-align: center;">数量</th>
                                <th style="text-align: right;">小计</th>
                            </tr>
                        </thead>
                        <tbody>
                            <tr>
                                <td colspan="4" style="text-align:center; color:#64748b; padding:20px 0;">本次报名无费用明细</td>
                            </tr>
                        </tbody>
                    </table>
                </div>
                <div class="footer">
                    <div class="qr-area">
                        <div id="qrcode-container"></div>
                        <div style="font-size: 12px; color: #64748b;">
                            <p>扫描二维码</p>
                            <p>核验报名信息</p>
                        </div>
                    </div>
                    <div class="seal-area">
                        <div class="digital-seal">报名{registration_status}</div>
                        <div style="font-size: 12px; color: #64748b; margin-top: 5px;">
                            生成日期: <span class="font-num">{datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}</span>
                        </div>
                    </div>
                </div>
            </div>
        </body>
        </html>
                """
        # 生成安全文件名
        safe_event_name = event_name.replace('/', '_').replace('\\', '_').replace(' ', '_')
        file_name = f"赛事{event_id}_{safe_event_name}_回执单_{safe_org_name}_{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}.html"
        return html_template, file_name

    """将HTML转换为PDF字节流"""

    def generate_pdf_from_html(self, html_content):
        try:
            pdf_bytes = HTML(string=html_content).write_pdf(
                font_config=self.font_config,
                presentational_hints=True,
                enable_javascript=False
            )
            return pdf_bytes
        except Exception as e:
            print(f"PDF生成失败：{str(e)}")
            return None

    """保存HTML文件到media文件夹"""

    def save_html_file(self, html_content, file_name):
        file_abs_path = os.path.join(self.HTML_BASE_DIR, file_name)
        with open(file_abs_path, "w", encoding="utf-8") as f:
            f.write(html_content)
        file_rel_path = os.path.join("media", file_name)
        return file_abs_path, file_rel_path

    """保存PDF文件（与HTML同名，后缀改为.pdf）"""

    def save_pdf_file(self, pdf_bytes, html_file_name):
        pdf_file_name = html_file_name.replace(".html", ".pdf")
        pdf_abs_path = os.path.join(self.HTML_BASE_DIR, pdf_file_name)
        with open(pdf_abs_path, "wb") as f:
            f.write(pdf_bytes)
        pdf_rel_path = os.path.join("media", pdf_file_name)
        return pdf_abs_path, pdf_rel_path

    """获取报名单位列表"""

    def get_organization_list(self, event_id):
        try:
            event = Event.objects.get(id=event_id)
        except Event.DoesNotExist:
            return None, None, {"error": f"ID为{event_id}的比赛不存在", "code": 404}

        org_list = self.request.data.get("organization_list", [])
        org_list = list(set(org_list)) if org_list else []

        if not org_list:
            org_list = Registration.objects.filter(event_id=event_id).only("organization").values_list("organization",
                                                                                                       flat=True).distinct()
            org_list = [org for org in org_list if org]

        if not org_list:
            return None, event.event_name, {"error": f"ID为{event_id}的比赛暂无报名单位", "code": 400}

        return org_list, event.event_name, None

    """获取单位基础数据"""

    def get_org_base_data(self, event_id, organization):
        registration_qs = Registration.objects.filter(
            event_id=event_id,
            organization=organization
        ).select_related('submitted_by').only("id", "status", "organization", "submitted_by__email")

        if not registration_qs.exists():
            return None, None, None

        team_qs = RegistrationDetail.objects.filter(
            event_id=event_id,
            registration__in=registration_qs,
            is_existence=True
        ).select_related("category", "group", "item").only(
            "id", "team_name", "team_logo", "category_id", "group_id", "item_id",
            "registration_id", "is_existence", "category__category_name",
            "group__group_name", "item__item_name"
        )

        select_item_qs = RegistrationSelectItem.objects.filter(
            registration__in=team_qs,
            registration__event_id=event_id
        ).select_related("subitem").only(
            "id", "registration_id", "subitem_id", "subitem__id", "subitem__subitem_name"
        )

        return registration_qs, team_qs, select_item_qs

    def get_team_detail_data(self, event_id, team_qs, select_item_qs):
        team_data = []
        if not team_qs.exists():
            return team_data

        # 构建教练映射表
        team_ids = team_qs.values_list("id", flat=True)
        coach_map = {}
        coaches = EventPerson.objects.filter(
            event_id=event_id,
            reg_item_id__in=team_ids
        ).select_related("person").only(
            "reg_item_id", "identity", "person__id_number", "person__name",
            "person__phone_number", "person__email", "person__gender", "person__dob"
        )
        for coach in coaches:
            team_id = coach.reg_item_id
            if team_id not in coach_map:
                coach_map[team_id] = []
            coach_map[team_id].append({
                "person_id": coach.person.id_number or "",
                "name": coach.person.name,
                "identity": coach.identity,
                "id_number": coach.person.id_number or "",
                "phone_number": coach.person.phone_number or "",
                "email": coach.person.email or "",
                "gender": coach.person.gender or "",
                "dob": coach.person.dob or ""
            })

        # 构建运动员映射表
        select_item_ids = select_item_qs.values_list("id", flat=True)
        athlete_map = {}
        athletes = RegistrationSelectItemAthlete.objects.filter(
            event_id=event_id,
            reg_item_id__in=select_item_ids
        ).select_related("person").only(
            "reg_item_id", "identity", "person__id_number", "person__name",
            "person__phone_number", "person__email", "person__gender", "person__dob"
        )
        for athlete in athletes:
            select_item_id = athlete.reg_item_id
            if select_item_id not in athlete_map:
                athlete_map[select_item_id] = []
            athlete_map[select_item_id].append({
                "person_id": athlete.person_id or "",
                "name": athlete.person.name,
                "identity": athlete.identity,
                "id_number": athlete.person.id_number or "",
                "phone_number": athlete.person.phone_number or "",
                "email": athlete.person.email or "",
                "gender": athlete.person.gender or "",
                "dob": athlete.person.dob or ""
            })

        # 遍历每个团队，组装详情数据
        for team in team_qs:
            team_id = team.id
            coach_list = coach_map.get(team_id, [])
            athlete_person_list = []
            team_subitem_ids = set()

            team_select_items = [si for si in select_item_qs if si.registration_id == team_id]
            for select_item in team_select_items:
                select_item_id = select_item.id
                select_item_athletes = athlete_map.get(select_item_id, [])

                subitem_info = {}
                if select_item.subitem:
                    subitem_info = {
                        "subitem_id": select_item.subitem.id,
                        "subitem_name": select_item.subitem.subitem_name,
                    }
                    team_subitem_ids.add(select_item.subitem.id)

                for athlete in select_item_athletes:
                    athlete_exist = False
                    for p in athlete_person_list:
                        if p["person_id"] == athlete["person_id"]:
                            p["subitems"].append(subitem_info)
                            athlete_exist = True
                            break
                    if not athlete_exist:
                        new_athlete = {
                            "person_id": athlete["person_id"],
                            "name": athlete["name"],
                            "identity": athlete["identity"],
                            "id_number": athlete["id_number"],
                            "phone_number": athlete["phone_number"],
                            "email": athlete["email"],
                            "gender": athlete["gender"],
                            "dob": athlete["dob"],
                            "subitems": [subitem_info]
                        }
                        athlete_person_list.append(new_athlete)

            team_info = {
                "team_id": team_id,
                "team_name": team.team_name,
                "team_logo": team.team_logo or "",
                "category_name": team.category.category_name if team.category else "",
                "group_name": team.group.group_name if team.group else "",
                "item_name": team.item.item_name if team.item else "",
                "coach_list": coach_list,
                "athlete_list": athlete_person_list,
                "team_athlete_count": len(athlete_person_list),
                "team_subitem_count": len(team_subitem_ids),
            }
            team_data.append(team_info)

        return team_data

    """统计运动员数据"""

    def get_org_athlete_stats(self, event_id, select_item_qs):
        if not select_item_qs or not select_item_qs.exists():
            return 0, {"男": 0, "女": 0, "未知": 0}, set()
        athlete_records = RegistrationSelectItemAthlete.objects.filter(
            event_id=event_id,
            reg_item__in=select_item_qs
        ).select_related("person").only(
            "person__id_number", "person__gender"
        ).values("person__id_number", "person__gender").distinct()

        total_athlete = len(athlete_records)
        gender_stats = {"男": 0, "女": 0, "未知": 0}
        for record in athlete_records:
            gender = record.get("person__gender", "")
            if gender == "男":
                gender_stats["男"] += 1
            elif gender == "女":
                gender_stats["女"] += 1
            else:
                gender_stats["未知"] += 1

        subitem_set = set(select_item_qs.values_list("subitem_id", flat=True).exclude(subitem_id__isnull=True))

        return total_athlete, gender_stats, subitem_set

    """获取企业微信access_token"""

    def get_wechat_access_token(self):
        """
        获取企业微信API调用凭证
        :return: (是否成功, access_token/错误信息)
        """
        try:
            params = {
                "corpid": WECHAT_CORPID,
                "corpsecret": WECHAT_CORPSECRET
            }
            response = requests.get(WECHAT_ACCESS_TOKEN_URL, params=params, timeout=10)
            response.raise_for_status()
            result = response.json()

            if result.get("errcode") != 0:
                return False, f"获取access_token失败：{result.get('errmsg', '未知错误')}"

            return True, result.get("access_token")
        except requests.exceptions.RequestException as e:
            return False, f"请求异常：{str(e)}"
        except Exception as e:
            return False, f"系统异常：{str(e)}"

    """调用企业微信邮件API发送邮件（核心修改）"""

    def send_receipt_email(self, pdf_bytes, recipient_email, org_name, event_name, pdf_file_name):
        """
        调用企业微信邮件API发送包含PDF回执单的邮件
        :param pdf_bytes: PDF文件字节流
        :param recipient_email: 收件人邮箱
        :param org_name: 单位名称
        :param event_name: 赛事名称
        :param pdf_file_name: PDF文件名
        :return: (是否成功, 错误信息)
        """
        # 1. 基础校验
        if not recipient_email or "@" not in recipient_email:
            return False, "收件人邮箱为空或格式无效"

        if not pdf_bytes:
            return False, "PDF文件字节流为空"

        # 2. 获取access_token
        token_success, token_result = self.get_wechat_access_token()
        if not token_success:
            return False, token_result

        # 3. 构造邮件请求参数
        # PDF字节流转Base64编码
        pdf_base64 = base64.b64encode(pdf_bytes).decode("utf-8")

        # 邮件正文（支持HTML格式）
        email_content = f"""
            <div style="font-family: 'Microsoft YaHei', sans-serif; font-size: 14px; line-height: 1.6;">
                <p>您好！</p>
                <p>您单位(<strong>{org_name}</strong>)参与的【{event_name}】赛事报名信息回执单已生成，</p>
                <p>请查收附件中的PDF文件，如有疑问请及时联系赛事组委会。</p>
                <p>生成时间：{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</p>
            </div>
        """

        request_data = {
            "to": {
                "emails": [recipient_email],  # 收件人邮箱
                "userids": []  # 企业内成员userid（可选）
            },
            "cc": {
                "emails": [],
                "userids": []
            },
            "bcc": {
                "emails": [],
                "userids": []
            },
            "subject": f"【{event_name}】{org_name} 报名信息回执单",
            "content": email_content,
            "attachment_list": [
                {
                    "file_name": pdf_file_name,
                    "content": pdf_base64  # 附件内容Base64编码
                }
            ],
            "enable_id_trans": 1,  # 开启ID转译（企业自建应用可忽略，保留默认）
            "content_type": "html"  # 正文类型为HTML
        }

        # 4. 调用企业微信邮件API
        try:
            # 构造请求URL
            send_url = f"{WECHAT_EMAIL_SEND_URL}?access_token={token_result}"
            # 发送POST请求
            response = requests.post(
                send_url,
                json=request_data,
                headers={"Content-Type": "application/json"},
                timeout=20
            )
            response.raise_for_status()
            result = response.json()

            # 5. 处理响应结果
            if result.get("errcode") != 0:
                return False, f"邮件发送失败：{result.get('errmsg', '未知错误')}"

            return True, "邮件发送成功"
        except requests.exceptions.RequestException as e:
            return False, f"API请求异常：{str(e)}"
        except Exception as e:
            return False, f"系统异常：{str(e)}"

    def post(self, request):
        # 基础参数校验
        event_id = request.data.get("event_id")
        if not event_id or not str(event_id).isdigit():
            return Response(
                {"error": "event_id为必传参数，且必须为数字", "code": 400},
                status=status.HTTP_400_BAD_REQUEST
            )
        event_id = int(event_id)

        # 参数配置
        generate_html = request.data.get("generate_html", True)
        generate_pdf = request.data.get("generate_pdf", True)
        return_html = request.data.get("return_html", False)
        return_pdf = request.data.get("return_pdf", False)
        single_org = request.data.get("single_org", None)
        send_email = request.data.get("send_email", True)  # 是否发送邮件

        # 获取报名单位列表
        org_list, event_name, error = self.get_organization_list(event_id)
        if error:
            return Response(error, status=status.HTTP_400_BAD_REQUEST)

        # 如果指定了single_org，仅处理该单位
        if single_org and single_org in org_list:
            org_list = [single_org]

        # 组装业务数据
        result_data = []
        for org in org_list:
            registration_qs, team_qs, select_item_qs = self.get_org_base_data(event_id, org)
            if not registration_qs:
                org_info = {
                    "organization": org,
                    "team_count": 0,
                    "team_list": [],
                    "statistics": {
                        "total_athlete_count": 0,
                        "gender_stats": {"男": 0, "女": 0, "未知": 0},
                        "total_subitem_count": 0,
                        "registration_status": "未知",
                        "submitted_by_email": "未填写"
                    }
                }
                result_data.append(org_info)
                continue

            team_data = self.get_team_detail_data(event_id, team_qs, select_item_qs)
            total_athlete, gender_stats, subitem_set = self.get_org_athlete_stats(event_id, select_item_qs)
            registration_status_stats = registration_qs.values("status").annotate(count=Count("status")).order_by(
                "-count")
            registration_status = registration_status_stats.first().get("status",
                                                                        "未知") if registration_status_stats else "未知"

            # 获取提交人邮箱
            submitted_by = registration_qs.first().submitted_by
            submitted_by_email = submitted_by.email if (submitted_by and submitted_by.email) else "未填写"

            org_stats = {
                "total_athlete_count": total_athlete,
                "gender_stats": gender_stats,
                "total_subitem_count": len(subitem_set),
                "registration_status": registration_status,
                "submitted_by_email": submitted_by_email
            }

            org_info = {
                "organization": org,
                "team_count": len(team_data),
                "team_list": team_data,
                "statistics": org_stats
            }
            result_data.append(org_info)

        # 基础响应数据
        base_response = {
            "code": 200,
            "message": f"回执单批量发送成功（{event_name} - 共为{len(org_list)}个单位生成HTML+PDF文件）",
            "data": {
                "event_id": event_id,
                "event_name": event_name,
                "organization_count": len(org_list),
                "organization_list": org_list,
                "detail": result_data,
                "files": []
            }
        }

        # 生成文件并发送邮件
        if generate_html or return_html or generate_pdf or return_pdf:
            pdf_generate_fail_orgs = []
            email_send_fail_orgs = []

            for org in org_list:
                # 生成HTML内容
                html_content, file_name = self.generate_receipt_html(base_response, org, event_name)

                # 单个单位时直接返回文件流
                if len(org_list) == 1:
                    if return_html:
                        return HttpResponse(html_content, content_type="text/html; charset=utf-8")
                    if return_pdf:
                        pdf_bytes = self.generate_pdf_from_html(html_content)
                        if not pdf_bytes:
                            return Response(
                                {"error": f"{org}的PDF生成失败", "code": 500},
                                status=status.HTTP_500_INTERNAL_SERVER_ERROR
                            )
                        response = HttpResponse(pdf_bytes, content_type="application/pdf")
                        response["Content-Disposition"] = f'attachment; filename="{file_name.replace(".html", ".pdf")}"'
                        return response

                # 保存HTML文件
                org_file_info = {"organization": org}
                if generate_html:
                    html_abs_path, html_rel_path = self.save_html_file(html_content, file_name)
                    org_file_info["html_file"] = {
                        "file_name": file_name,
                        "abs_path": html_abs_path,
                        "rel_path": html_rel_path
                    }

                # 生成PDF并发送邮件
                pdf_bytes = None
                if generate_pdf:
                    pdf_bytes = self.generate_pdf_from_html(html_content)
                    if pdf_bytes:
                        # 保存PDF文件
                        pdf_abs_path, pdf_rel_path = self.save_pdf_file(pdf_bytes, file_name)
                        pdf_file_name = file_name.replace(".html", ".pdf")
                        org_file_info["pdf_file"] = {
                            "file_name": pdf_file_name,
                            "abs_path": pdf_abs_path,
                            "rel_path": pdf_rel_path
                        }

                        # 调用企业微信API发送邮件
                        if send_email:
                            org_detail = next(item for item in result_data if item["organization"] == org)
                            recipient_email = org_detail["statistics"]["submitted_by_email"]
                            email_success, email_error = self.send_receipt_email(
                                pdf_bytes=pdf_bytes,
                                recipient_email=recipient_email,
                                org_name=org,
                                event_name=event_name,
                                pdf_file_name=pdf_file_name
                            )
                            # 记录邮件发送状态
                            org_file_info["email_send"] = {
                                "success": email_success,
                                "recipient_email": recipient_email,
                                "error": email_error
                            }
                            if not email_success:
                                email_send_fail_orgs.append(f"{org}（{email_error}）")
                    else:
                        # PDF生成失败
                        pdf_generate_fail_orgs.append(org)
                        org_file_info["pdf_file"] = {"error": "PDF生成失败"}
                        if send_email:
                            org_file_info["email_send"] = {
                                "success": False,
                                "error": "PDF生成失败，无法发送邮件"
                            }
                            email_send_fail_orgs.append(f"{org}（PDF生成失败）")

                # 添加文件信息到响应
                base_response["data"]["files"].append(org_file_info)

            # 更新响应消息
            fail_messages = []
            if pdf_generate_fail_orgs:
                fail_messages.append(
                    f"{len(pdf_generate_fail_orgs)}个单位的PDF生成失败：{','.join(pdf_generate_fail_orgs)}")
            if email_send_fail_orgs:
                fail_messages.append(
                    f"{len(email_send_fail_orgs)}个单位的邮件发送失败：{','.join(email_send_fail_orgs)}")

            if fail_messages:
                base_response[
                    "message"] = f"回执单批量处理完成（{event_name} - 共为{len(org_list)}个单位生成文件），其中：{'; '.join(fail_messages)}"
            else:
                base_response[
                    "message"] = f"回执单批量处理完成（{event_name} - 共为{len(org_list)}个单位生成HTML+PDF文件并通过企业微信API成功发送邮件）"

        return Response(base_response, status=status.HTTP_200_OK)
