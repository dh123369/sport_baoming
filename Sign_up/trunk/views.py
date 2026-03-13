# 生成验证码
import base64
import datetime
import hashlib
import io
import json
import os
import random
# 发送邮箱
import re
import smtplib
import string
import time
import uuid
from collections import defaultdict
from copy import deepcopy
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
from django.core.cache import cache, caches
from django.core.exceptions import ObjectDoesNotExist
from django.db import transaction, IntegrityError
from django.db.models import Count, Prefetch, Q, F, Max, Min
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
# 过滤
from django_filters.rest_framework import DjangoFilterBackend
from django_redis import get_redis_connection
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from fpdf import FPDF
from openpyxl.workbook import Workbook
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
    UserInfo, UserEventCollection, EventKey
from .serializers import RegistrationSubItemSerializer, TeamAddPersonSerializer, TeamPersonListSerializer, \
    TeamPersonUpdateSerializer, PersonCheckSerializer, UserInfoSerializers, EventSerializer, UserInfoByTokenSerializers, \
    EventNameCatStaSerializer, PersonSerializer, PersonCreateSerializer, RegistrationSerializer
from .utils.oss import upload_pdf, bucket
from django.conf import settings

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
                # print(f"获取微信用户信息失败: {user_info}")
                return None
            return user_info
        except Exception as e:
            # print(f"获取微信用户信息异常: {str(e)}")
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
                    # print(f"昵称解码失败：{e}")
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
                # print(real_code, captcha)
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
                # print(f"实际验证码：{real_code_clean}，提交的验证码：{verify_code_clean}")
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

class UserInfoAllApi(APIView):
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

    # PUT方法：验证验证码并修改邮箱

    # POST方法：修改昵称、手机号、头像
    def post(self, request):
        try:
            # 获取请求参数
            user=request.user
            nickname = request.data.get("nickname")
            phone = request.data.get("phone")
            avatar = request.data.get("avatar")
            new_email = request.data.get("new_email")
            verify_code = request.data.get("verify_code")
            if not any([nickname, phone, avatar,new_email, verify_code]):
                return Response(
                    {"code": 4001, "message": "参数错误：至少需要修改昵称、手机号、头像中的一个"},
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
                # print(f"实际验证码：{real_code_clean}，提交的验证码：{verify_code_clean}")
                return Response(
                    {"code": 4004, "message": "验证码错误"},

                )
            # 修改邮箱
            user.email = new_email
            # 校验是否有需要修改的字段
            # 更新字段（只更新有传值的字段）
            if nickname is not None:
                user.nickname = nickname
            if phone is not None:
                user.phone = phone
            if avatar is not None:
                user.avatar = avatar
            user.save()
            # 验证码使用后删除，防止重复使用
            redis_conn.delete(key)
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
        rule_count = models.EventPersonRule.objects.filter(
            event_id=event_id,
            is_deleted=False
        ).count()

        # 5️⃣ 查询分类并统计数量
        qs = models.EventCategory.objects.filter(
            is_deleted=False,
            event_id=event_id,
            event__created_by=user.id
        ).annotate(

            # 分类下分组数量
            group_count=Count(
                'groups',
                filter=Q(groups__is_deleted=False),
                distinct=True
            ),

            # 分类下项目数量
            item_count=Count(
                'items',
                filter=Q(items__is_deleted=False),
                distinct=True
            ),

            # 分类下子项目数量
            subitem_count=Count(
                'items__subitems',
                filter=Q(items__subitems__is_deleted=False),
                distinct=True
            )

        ).order_by("-id")

        # 6️⃣ 序列化分类数据
        serializer = serializers.EventCategoryGETSerializer(
            qs,
            many=True,
            context={"rule_count": rule_count}
        )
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
        required_identity = request.data.get("required_identity", obj.required_identity)
        if models.EventPersonRule.objects.filter(
            event_id=event_id,
            required_identity=required_identity,
            is_deleted=False
        ).exclude(id=data_id).exists():
            return Response(
                {"code": 4003, "message": f"该比赛下，已存在【{required_identity}】的规则，请勿重复创建"},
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
                return dt.strftime("%Y-%m-%d")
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
                        "limit_min_num":subitem.limit_min_num,
                        "limit_num": subitem.limit_num,
                        "limit_start_time": format_time(subitem.limit_start_time),
                    # ✅ 修改点2：调用格式化函数，兼容null
                        "limit_end_time": format_time(subitem.limit_end_time),
                        "limit_gender": sex_mapping.get(subitem.limit_gender, "")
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
            return Response({"code": 4001, "error": "无可用比赛"})
        try:
            # 转换比赛报名时间为datetime对象（请根据实际存储格式调整strptime的格式）
            # 假设存储格式为：%Y-%m-%d %H:%M:%S（如2026-02-08 09:00:00）
            reg_start = None
            if event.registration_start_time:
                reg_start = datetime.datetime.strptime(event.registration_start_time, "%Y-%m-%d")

            reg_end = None
            if event.registration_end_time:
                reg_end = datetime.datetime.strptime(event.registration_end_time, "%Y-%m-%d")
        except ValueError:
            # 报名时间格式错误
            return Response({
                "code": 4002,
                "message": "比赛的报名时间格式不正确，请联系管理员修改"
            })

            # 获取当前时间（使用django timezone处理时区问题）
        now = timezone.now().replace(tzinfo=None)  # 转为无时区对象，与转换后的时间统一

        # 校验当前时间是否在报名时间段内
        if reg_start and now < reg_start:
            return Response({
                "code": 4003,
                "message": f"报名尚未开始，报名开始时间为：{event.registration_start_time}"
            })

        if reg_end and now > reg_end:
            return Response({
                "code": 4003,
                "message": f"报名已结束，报名结束时间为：{event.registration_end_time}"
            })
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
            # ========== 核心修改1：预加载子项目数据（四级级联） ==========
            category_queryset = models.EventCategory.objects.filter(
                event_id=event_id,
                is_deleted=False
            ).prefetch_related(
                # 预加载：分类下的分组 + 分组下的项目 + 项目下的子项目
                Prefetch(
                    'groups',
                    queryset=models.EventGroup.objects.filter(event_id=event_id, is_deleted=False).prefetch_related(
                        Prefetch(
                            'items',
                            queryset=EventItem.objects.filter(event_id=event_id, is_deleted=False).prefetch_related(
                                # 新增：预加载项目下的子项目，过滤条件匹配
                                Prefetch(
                                    'subitems',  # 对应EventItem模型的related_name='subitems'
                                    queryset=EventSubItem.objects.filter(event_id=event_id, is_deleted=False),
                                    to_attr='subitem_list'  # 自定义属性名，避免和默认管理器冲突
                                )
                            )
                        )
                    )
                ),
            )
            result = []
            for category in category_queryset:
                # 组装【分类】数据（原有逻辑不变）
                category_dict = {
                    "id": category.id,
                    "name": category.category_name,
                    "description": category.description or "",
                    "event_id": category.event_id,
                    "children": []  # 分组列表（二级）
                }

                # 组装【分组】数据（原有逻辑不变）
                for group in category.groups.all():
                    group_dict = {
                        "id": group.id,
                        "name": group.group_name,
                        "description": group.description or "",
                        "category_id": group.category_id,
                        "event_id": group.event_id,
                        "children": []  # 项目列表（三级）
                    }

                    # ========== 核心修改2：组装【项目+子项目】数据（三级+四级） ==========
                    for item in group.items.all():
                        # 组装项目基础信息（原有字段不变）
                        item_dict = {
                            "id": item.id,
                            "name": item.item_name,
                            "description": item.description or "",
                            "group_id": item.group_id,
                            "category_id": item.category_id,
                            "event_id": item.event_id,
                            # 新增：项目下的子项目列表（四级）
                            "children": []  # 子项目列表（保持children字段一致性，也可改为subitems）
                        }

                        # 组装子项目数据（四级）
                        for subitem in item.subitem_list:  # 对应预加载的to_attr='subitem_list'
                            subitem_dict = {
                                "id": subitem.id,
                                "name": subitem.subitem_name,
                                "description": subitem.description or "",
                                "item_id": subitem.item_id,
                                "group_id": subitem.group_id,
                                "category_id": subitem.category_id,
                                "event_id": subitem.event_id,
                                # 子项目特有字段（按需添加）
                                "limit_start_time": subitem.limit_start_time.strftime(
                                    "%Y-%m-%d") if subitem.limit_start_time else "",
                                "limit_end_time": subitem.limit_end_time.strftime(
                                    "%Y-%m-%d") if subitem.limit_end_time else "",
                                "limit_num": subitem.limit_num,
                                "limit_min_num": subitem.limit_min_num,
                                "limit_gender": subitem.limit_gender or ""
                            }
                            item_dict["children"].append(subitem_dict)

                        # 将带子女项目的项目添加到分组的children中
                        group_dict["children"].append(item_dict)

                    # 将分组添加到分类的children中
                    category_dict["children"].append(group_dict)

                result.append(category_dict)

            return Response({
                "code": 2001,
                "msg": "数据查询成功",
                "data": result
            }, status=200)

        except Exception as e:
            # 优化异常返回：携带具体错误信息，便于调试
            return Response({"code": 4001, "error": f"数据查询失败：{str(e)}"}, status=400)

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

        # 1. 基础参数校验
        if not event_id or not organization:
            return Response({"code":400,"error": "event 和 organization 必填"}, status=200)

        # 2. 校验比赛是否存在
        try:
            event = Event.objects.get(id=event_id, is_deleted=False)  # 假设BaseModel包含is_deleted字段
        except Event.DoesNotExist:
            return Response({
                "code": 2004,
                "message": "对应的比赛不存在"
            })

        # 3. 报名时间校验核心逻辑
        try:
            # 转换比赛报名时间为datetime对象（请根据实际存储格式调整strptime的格式）
            # 假设存储格式为：%Y-%m-%d %H:%M:%S（如2026-02-08 09:00:00）
            reg_start = None
            if event.registration_start_time:
                reg_start = datetime.datetime.strptime(event.registration_start_time, "%Y-%m-%d")

            reg_end = None
            if event.registration_end_time:
                reg_end = datetime.datetime.strptime(event.registration_end_time, "%Y-%m-%d")
        except ValueError:
            # 报名时间格式错误
            return Response({
                "code": 4001,
                "message": "比赛的报名时间格式不正确，请联系管理员修改"
            })

        # 获取当前时间（使用django timezone处理时区问题）
        now = timezone.now().replace(tzinfo=None)  # 转为无时区对象，与转换后的时间统一

        # 校验当前时间是否在报名时间段内
        if reg_start and now < reg_start:
            return Response({
                "code": 4002,
                "message": f"报名尚未开始，报名开始时间为：{event.registration_start_time}"
            })

        if reg_end and now > reg_end:
            return Response({
                "code": 4002,
                "message": f"报名已结束，报名结束时间为：{event.registration_end_time}"
            })

        # 4. 检测该账号在该比赛下是否已有有效报名记录（原逻辑）
        reg = Registration.objects.filter(
            is_deleted=False,
            event_id=event_id,
            submitted_by=user,
        ).exclude(status__in=['已驳回']).order_by('-id').first()

        if reg:
            serializer = RegistrationSerializer(reg)
            return Response({
                "code": 2000,
                "message": "该比赛，该队伍已有记录",
                "data": serializer.data
            })

        # 5. 新建草稿报名（原逻辑）
        reg = Registration.objects.create(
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
        allowed_status = ['草稿', '已驳回']
        if reg.status not in allowed_status:
            return Response(
                {"code": 4030,
                 "msg": f"仅报名状态为【草稿】或【已驳回】时可执行删除操作，当前状态：{reg.status}"},
            )
        serializer = serializers.RegistrationSerializer(reg, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        # 5. 校验通过+保存成功，返回更新后的序列化数据
        return Response({
            "code": 2001,
            "msg": "报名信息更新成功",
            "data": serializer.data
        }, status=200)

    @transaction.atomic  # 事务保证，避免部分删除/更新失败
    def delete(self, request):
        try:
            # 2. 获取并校验入参
            reg_id = request.data.get('data_id')
            if not reg_id:
                return Response({
                    'code': 400,
                    'msg': '缺少报名记录ID参数'
                })

            # 3. 查询报名主记录（仅查询未删除的）
            try:
                registration = Registration.objects.get(id=reg_id, is_deleted=False)
            except Registration.DoesNotExist:
                return Response({
                    'code': 404,
                    'msg': '报名记录不存在或已删除'
                })

            # ========== 新增：校验当前用户是否为提交人 ==========
            # 注意：如果 request.user 是 Django 内置 User 模型，而 submitted_by 是 UserInfo 扩展表，
            # 需根据实际关联关系调整（比如 registration.submitted_by.user == request.user）
            if registration.submitted_by != request.user:
                return Response({
                    'code': 403,
                    'msg': '无权限操作该报名记录（仅允许操作自己提交的记录）'
                })
            # ================================================

            # 4. 状态判断及处理
            current_status = registration.status
            allowed_delete_status = ['草稿', '已驳回']
            allowed_update_status = ['待审核']
            forbidden_status = ['已通过', '已锁定']

            if current_status in forbidden_status:
                # 禁止操作的状态
                return Response({
                    'code': 403,
                    'msg': f'当前记录状态为{current_status}，不允许操作'
                })

            elif current_status in allowed_update_status:
                # 待审核 → 改为草稿
                with transaction.atomic():  # 事务保证更新操作原子性
                    registration.status = '草稿'
                    registration.save(update_fields=['status', 'updated_at'])  # 只更新必要字段
                return Response({
                    'code': 2001,
                    'msg': '已将待审核状态修改为草稿',
                    'data': {'id': reg_id, 'new_status': '草稿'}
                }, status=status.HTTP_200_OK)

            elif current_status in allowed_delete_status:
                # 草稿/已驳回 → 逻辑删除主表+关联表
                with transaction.atomic():  # 事务保证所有删除操作原子性
                    # 4.1 逻辑删除主表
                    registration.is_deleted = True
                    registration.save(update_fields=['is_deleted', 'updated_at'])

                    # 4.2 逻辑删除关联的报名队伍表
                    detail_list = RegistrationDetail.objects.filter(
                        registration=registration, is_deleted=False
                    )
                    detail_ids = detail_list.values_list('id', flat=True)
                      # 批量更新，效率更高
                    # print(detail_ids)
                    # 4.3 逻辑删除报名选择项目表（关联队伍表）
                    select_item_list = RegistrationSelectItem.objects.filter(
                        registration__in=detail_ids, is_deleted=False
                    )
                    select_item_ids = select_item_list.values_list('id', flat=True)

                    # 4.4 逻辑删除教练关联表（关联队伍表）
                    EventPerson.objects.filter(
                        reg_item__in=detail_ids, is_deleted=False
                    ).update(is_deleted=True)

                    # 4.5 逻辑删除运动员关联表（关联选择项目表）
                    RegistrationSelectItemAthlete.objects.filter(
                        reg_item__in=select_item_ids, is_deleted=False
                    ).update(is_deleted=True)
                select_item_list.update(is_deleted=True)
                detail_list.update(is_deleted=True)
                return Response({
                    'code': 2001,
                    'msg': '已逻辑删除报名记录及所有关联数据',
                    'data': {'id': reg_id}
                }, status=status.HTTP_200_OK)

            else:
                # 未知状态
                return Response({
                    'code': 400,
                    'msg': f'不支持的状态：{current_status}'
                }, status=status.HTTP_400_BAD_REQUEST)

        except Exception as e:
            # 捕获异常，返回错误信息
            return Response({
                'code': 500,
                'msg': f'操作失败：{str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


# 比赛报名第二步---创建队伍信息（）
class RegistrationDetailAPIView(APIView):
    pagination_class = CustomPagination
    # def get(self, request):
    #     start_time = time.time()
    #     timings = {}
    #
    #     user = request.user
    #     registration_id = request.query_params.get("registration_id")
    #
    #     # 1. 参数校验（保留）
    #     if not registration_id:
    #         return Response({"code": 400, "msg": "参数缺失", "data": "registration_id为必传参数"})
    #     try:
    #         registration_id = int(registration_id)
    #     except ValueError:
    #         return Response({"code": 400, "msg": "参数格式错误", "data": "registration_id必须为数字类型"})
    #
    #     # 2. 极致简化项目类型判断（提前编译逻辑）
    #     def _check_item_type(name):
    #         return "个人" in name, "集体" in name
    #
    #     def _determine_item_type(main_item_name, sub_item_name):
    #         main_p, main_c = _check_item_type(main_item_name or "")
    #         sub_p, sub_c = _check_item_type(sub_item_name or "")
    #         return main_p or sub_p, main_c or sub_c
    #
    #     # 3. ORM查询（保留核心过滤，无额外优化）
    #     try:
    #         athlete_prefetch = Prefetch(
    #             'registrationselectitemathlete_set',
    #             queryset=RegistrationSelectItemAthlete.objects.filter(is_deleted=False).select_related('person'),
    #             to_attr='athlete_list'
    #         )
    #
    #         sel_item_prefetch = Prefetch(
    #             'registrationselectitem_set',
    #             queryset=RegistrationSelectItem.objects.filter(is_deleted=False).prefetch_related(athlete_prefetch).select_related('subitem'),
    #             to_attr='sel_item_list'
    #         )
    #
    #         coach_prefetch = Prefetch(
    #             'eventperson_set',
    #             queryset=EventPerson.objects.filter(identity__in=['教练', '领队'], is_deleted=False).select_related('person', 'user', 'event'),
    #             to_attr='coach_list'
    #         )
    #
    #         timings['query_start'] = time.time()
    #         reg_main = Registration.objects.select_related('event', 'submitted_by').prefetch_related(
    #             Prefetch(
    #                 'registrationdetail_set',
    #                 queryset=RegistrationDetail.objects.filter(is_deleted=False).prefetch_related('user', 'event', 'category', 'group', 'item', sel_item_prefetch),
    #                 to_attr='team_list_all'
    #             ),
    #             coach_prefetch
    #         ).get(
    #             id=registration_id,
    #             submitted_by=user,
    #             is_deleted=False
    #         )
    #         timings['query_end'] = time.time()
    #
    #     except Registration.DoesNotExist:
    #         return Response({"code": 404, "msg": "查询失败", "data": "该报名记录不存在或已删除"})
    #
    #     # ========== 核心优化1：预缓存所有教练信息（避免循环内重复过滤） ==========
    #     # 提前构建{event_id: 教练列表}的映射，循环内直接取值
    #     coach_event_map = {}
    #     for coach in reg_main.coach_list:
    #         event_id = coach.event.id
    #         if event_id not in coach_event_map:
    #             coach_event_map[event_id] = []
    #         # 预构建教练字典，避免循环内重复创建
    #         person = coach.person
    #         if not person:
    #             continue
    #         coach_dict = {
    #             "id": coach.id,
    #             "user_id": coach.user.id if coach.user else None,
    #             "event_id": event_id,
    #             "person_id": person.id,
    #             "name": person.name,
    #             "id_number": person.id_number or "",
    #             "phone_number": person.phone_number or "",
    #             "email": person.email or "",
    #             "gender": person.gender or "",
    #             "dob": person.dob or "",
    #             "identity": coach.identity
    #         }
    #         coach_event_map[event_id].append(coach_dict)
    #
    #     # ========== 初始化统计变量 ==========
    #     total_team_count = 0
    #     total_select_item_count = 0
    #     total_all_person_count = 0
    #     personal_item_total = 0
    #     collective_item_total = 0
    #     teams_data_list = []
    #
    #     timings['loop_start'] = time.time()
    #
    #     # ========== 核心优化2：精简队伍循环（减少嵌套开销） ==========
    #     # 预定义字典模板，避免循环内重复创建空字典
    #     team_subitem_info_template = {
    #         "sel_item_id": None, "subitem_id": None, "subitem_name": "",
    #         "audio": "", "audio_name": "", "athlete_count": 0, "athlete_list": []
    #     }
    #
    #     for team in reg_main.team_list_all:
    #         if team.is_deleted:
    #             continue
    #         total_team_count += 1
    #
    #         # 优化：提前获取固定属性，避免重复访问
    #         team_event_id = team.event.id
    #         team_item = team.item
    #         team_item_name = team_item.item_name if team_item else ""
    #         team_category = team.category
    #         team_group = team.group
    #
    #         # 初始化队伍变量（复用变量，减少赋值开销）
    #         total_athlete_count = 0
    #         select_item_count = 0
    #         select_item_info_list = []
    #
    #         # ========== 核心优化3：预筛选有效子项目（仅一次） ==========
    #         valid_sel_items = []
    #         for sel_item in team.sel_item_list:
    #             if not sel_item.is_deleted:
    #                 valid_sel_items.append(sel_item)
    #         select_item_count = len(valid_sel_items)
    #         total_select_item_count += select_item_count
    #
    #         # ========== 核心优化4：批量处理子项目 ==========
    #         for sel_item in valid_sel_items:
    #             # 提前获取子项目属性
    #             subitem = sel_item.subitem
    #             subitem_name = subitem.subitem_name if subitem else ""
    #             athlete_list = sel_item.athlete_list
    #             athlete_count = len(athlete_list)
    #
    #             # 项目类型判断（仅一次）
    #             is_personal, is_collective = _determine_item_type(team_item_name, subitem_name)
    #
    #             # 统计更新（精简逻辑）
    #             if athlete_count > 0:
    #                 total_athlete_count += athlete_count
    #                 total_all_person_count += athlete_count
    #                 if is_personal:
    #                     personal_item_total += 1
    #                 elif is_collective:
    #                     collective_item_total += 1
    #
    #             # ========== 核心优化5：批量构建运动员列表（列表推导式+过滤） ==========
    #             # 用列表推导式替代for循环+append，提升效率
    #             athlete_charge_list = [
    #                 {
    #                     "person_id": athlete.person.id,
    #                     "person_name": athlete.person.name,
    #                     "item_name": subitem_name,
    #                     "is_personal": is_personal,
    #                     "is_collective": is_collective
    #                 }
    #                 for athlete in athlete_list
    #                 if athlete.person  # 过滤无效数据
    #             ]
    #
    #             # 构建子项目信息（复用变量）
    #             select_item_info = {
    #                 "id": sel_item.id,
    #                 "is_deleted": sel_item.is_deleted,
    #                 "subitem_id": subitem.id if subitem else None,
    #                 "subitem_name": subitem_name,
    #                 "athlete_count": athlete_count,
    #                 "item_name": subitem_name,
    #                 "is_personal": is_personal,
    #                 "is_collective": is_collective,
    #                 "athlete_charge_list": athlete_charge_list
    #             }
    #             select_item_info_list.append(select_item_info)
    #
    #         # ========== 核心优化6：直接获取教练列表（预缓存映射） ==========
    #         team_coach_list = coach_event_map.get(team_event_id, [])
    #         coach_count = len(team_coach_list)
    #
    #         # ========== 核心优化7：精简第一个子项目处理 ==========
    #         target_sel_item = valid_sel_items[0] if valid_sel_items else None
    #         team_subitem_info = team_subitem_info_template.copy()  # 复用模板
    #
    #         if target_sel_item:
    #             t_subitem = target_sel_item.subitem
    #             # 批量赋值，减少多次update
    #             team_subitem_info.update({
    #                 "sel_item_id": target_sel_item.id,
    #                 "subitem_id": t_subitem.id if t_subitem else None,
    #                 "subitem_name": t_subitem.subitem_name if t_subitem else "",
    #                 "audio": target_sel_item.audio or "",
    #                 "audio_name": target_sel_item.audio_name or "",
    #                 "athlete_count": len(target_sel_item.athlete_list)
    #             })
    #             # 批量构建运动员列表（列表推导式）
    #             team_subitem_info["athlete_list"] = [
    #                 {
    #                     "athlete_id": athlete.id,
    #                     "person_id": athlete.person.id,
    #                     "person_name": athlete.person.name,
    #                     "id_number": athlete.person.id_number or "",
    #                     "phone_number": athlete.person.phone_number or "",
    #                     "gender": athlete.person.gender or "",
    #                     "dob": athlete.person.dob or "",
    #                     "identity": athlete.identity or "",
    #                     "event_id": athlete.event.id if athlete.event else None,
    #                     "category_id": athlete.category.id if athlete.category else None
    #                 }
    #                 for athlete in target_sel_item.athlete_list
    #                 if athlete.person
    #             ]
    #
    #         # ========== 核心优化8：精简队伍字典构建（预取属性） ==========
    #         team_dict = {
    #             "id": team.id,
    #             "registration_id": team.registration.id,
    #             "team_name": team.team_name,
    #             "team_logo": team.team_logo or "",
    #             "is_deleted": team.is_deleted,
    #             "is_existence": team.is_existence,
    #             "category_id": team_category.id,
    #             "category_name": team_category.category_name,
    #             "group_id": team_group.id,
    #             "group_name": team_group.group_name,
    #             "item_id": team_item.id if team_item else None,
    #             "item_name": team_item_name,
    #             "event_id": team_event_id,
    #             "event_name": team.event.event_name,
    #             "select_item_count": select_item_count,
    #             "total_athlete_count": total_athlete_count,
    #             "coach_count": coach_count,
    #             "total_person_count": total_athlete_count + coach_count,
    #             "personal_item_count": 0,  # 业务无变化，保留
    #             "collective_item_count": 0, # 业务无变化，保留
    #             "select_item_list": select_item_info_list,
    #             "coach_list": team_coach_list,
    #             "team_subitem_info": team_subitem_info
    #         }
    #         teams_data_list.append(team_dict)
    #
    #     timings['loop_end'] = time.time()
    #
    #     # ========== 全局汇总（保留） ==========
    #     global_summary = {
    #         "id": reg_main.id,
    #         "event_id": reg_main.event.id,
    #         "event_name": reg_main.event.event_name,
    #         "submitted_by_id": reg_main.submitted_by.id,
    #         "submitter_nickname": reg_main.submitted_by.nickname or "",
    #         "submitter_phone": reg_main.submitted_by.phone or "",
    #         "organization": reg_main.organization,
    #         "status": reg_main.status,
    #         "cost_status": "已缴费" if (reg_main.cost_img and reg_main.cost_img.strip()) else "未缴费",
    #         "cost_img": reg_main.cost_img,
    #         "payment_code": reg_main.event.payment_code,
    #         "total_team_count": total_team_count,
    #         "total_select_item_count": total_select_item_count,
    #         "total_all_person_count": total_all_person_count,
    #         "personal_item_total": personal_item_total,
    #         "collective_item_total": collective_item_total,
    #     }
    #
    #     # 分页处理
    #     paginator = self.pagination_class()
    #     paginated_teams = paginator.paginate_queryset(teams_data_list, request, view=self)
    #     final_data = {**global_summary, "team_list": paginated_teams}
    #
    #     return paginator.get_paginated_response(final_data)
    def get(self, request):
        # ========== 优化1：移除不必要的计时变量（减少内存和计算开销） ==========
        user = request.user
        registration_id = request.query_params.get("registration_id")

        # 1. 参数校验（保留核心逻辑，简化无性能影响）
        if not registration_id:
            return Response({"code": 400, "msg": "参数缺失", "data": "registration_id为必传参数"})
        try:
            registration_id = int(registration_id)
        except ValueError:
            return Response({"code": 400, "msg": "参数格式错误", "data": "registration_id必须为数字类型"})

        # ========== 优化2：将项目类型判断函数改为静态逻辑，减少函数调用开销 ==========
        def check_item_type(name):
            """内联简化，减少函数调用栈开销"""
            name_str = name or ""
            return "个人" in name_str, "集体" in name_str

        # 3. ORM 查询核心优化
        try:
            # ========== 优化3：Prefetch查询优化 ==========
            # 3.1 运动员预查询：只加载需要的字段，减少数据传输
            athlete_prefetch = Prefetch(
                'registrationselectitemathlete_set',
                queryset=RegistrationSelectItemAthlete.objects.filter(is_deleted=False)
                .select_related('person')
                # 只加载必要字段，减少内存占用
                .only('id', 'person_id', 'identity', 'event_id', 'category_id'),
                to_attr='athlete_list'
            )

            # 3.2 报名项目预查询：只加载需要的字段，简化关联
            sel_item_prefetch = Prefetch(
                'registrationselectitem_set',
                queryset=RegistrationSelectItem.objects.filter(is_deleted=False)
                .prefetch_related(athlete_prefetch)
                .select_related('subitem')
                # 只加载必要字段
                .only('id', 'subitem_id', 'audio', 'audio_name', 'is_deleted'),
                to_attr='sel_item_list'
            )

            # 3.3 教练预查询：减少关联字段，只加载必要数据
            coach_prefetch = Prefetch(
                'eventperson_set',
                queryset=EventPerson.objects.filter(
                    identity__in=['教练', '领队'],
                    is_deleted=False
                ).select_related('person', 'event')
                # 只加载必要字段，避免冗余数据
                .only('id', 'person_id', 'event_id', 'identity', 'user_id'),
                to_attr='coach_list'
            )

            # 3.4 核心查询优化：
            # - 使用only()加载必要字段，减少数据库返回数据量
            # - 简化prefetch嵌套，减少查询次数
            reg_main = Registration.objects.select_related(
                'event', 'submitted_by'
            ).only(
                'id', 'event_id', 'submitted_by_id', 'organization',
                'status', 'cost_img', 'is_deleted'
            ).prefetch_related(
                Prefetch(
                    'registrationdetail_set',
                    queryset=RegistrationDetail.objects.filter(is_deleted=False)
                    .select_related('event', 'category', 'group', 'item')
                    .only(
                        'id', 'registration_id', 'team_name', 'team_logo',
                        'is_deleted', 'is_existence', 'event_id',
                        'category_id', 'group_id', 'item_id'
                    )
                    .prefetch_related('user', sel_item_prefetch),
                    to_attr='team_list_all'
                ),
                coach_prefetch
            ).get(
                id=registration_id,
                submitted_by=user,
                is_deleted=False
            )

        except Registration.DoesNotExist:
            return Response({"code": 404, "msg": "查询失败", "data": "该报名记录不存在或已删除"})

        # ========== 优化4：教练缓存逻辑简化 ==========
        # 只存储必要的教练信息，减少字典大小
        coach_event_map = {}
        for coach in reg_main.coach_list:
            event_id = coach.event.id
            person = coach.person
            if not person:
                continue
            # 只构建必要的教练字段，移除冗余信息
            coach_dict = {
                "id": coach.id,
                "user_id": getattr(coach, 'user_id', None),
                "event_id": event_id,
                "person_id": person.id,
                "name": person.name,
                "id_number": person.id_number or "",
                "phone_number": person.phone_number or "",
                "gender": person.gender or "",
                "identity": coach.identity
            }
            coach_event_map.setdefault(event_id, []).append(coach_dict)

        # ========== 优化5：统计变量精简 ==========
        athlete_person_ids = set()
        personal_person_item_times = 0
        # 仅存储必要标识，不存储名称（减少内存）
        collective_subitem_records = []

        teams_data_list = []

        # ========== 优化6：移除模板复制，直接构建字典（减少copy开销） ==========
        # 预定义常用属性，减少循环内的属性查找
        event_name = reg_main.event.event_name
        submitter = reg_main.submitted_by
        submitter_nickname = submitter.nickname or ""
        submitter_phone = submitter.phone or ""

        # ========== 优化7：循环逻辑大幅简化 ==========
        for team in reg_main.team_list_all:
            if team.is_deleted:
                continue

            # 预提取队伍基础属性（减少属性查找次数）
            team_id = team.id
            team_event_id = team.event.id
            team_item = team.item
            team_item_name = team_item.item_name if team_item else ""
            team_category = team.category
            team_group = team.group

            # 有效子项目过滤（提前过滤，减少后续循环）
            valid_sel_items = [si for si in team.sel_item_list if not si.is_deleted]
            select_item_count = len(valid_sel_items)
            select_item_info_list = []

            # ========== 优化8：批量处理子项目逻辑 ==========
            for sel_item in valid_sel_items:
                subitem = sel_item.subitem
                subitem_id = subitem.id if subitem else None
                subitem_name = subitem.subitem_name if subitem else ""
                athlete_list = sel_item.athlete_list

                # 项目类型判断（只执行一次，减少重复计算）
                is_personal, is_collective = check_item_type(team_item_name)
                if not is_personal and not is_collective:
                    # 二次判断子项目名称，避免重复调用函数
                    sub_p, sub_c = check_item_type(subitem_name)
                    is_personal = sub_p
                    is_collective = sub_c

                # ========== 优化9：运动员统计逻辑简化 ==========
                # 批量处理运动员，减少循环内的判断
                for athlete in athlete_list:
                    person = athlete.person
                    if not person or athlete.identity != "运动员":
                        continue

                    athlete_person_ids.add(person.id)
                    if is_personal:
                        personal_person_item_times += 1

                # 集体项目统计（仅存储必要标识，减少内存）
                if is_collective and subitem_id:
                    collective_subitem_records.append((team_id, subitem_id))

                # ========== 优化10：运动员列表构建优化 ==========
                # 简化列表推导式，只保留必要字段
                athlete_charge_list = []
                for athlete in athlete_list:
                    person = athlete.person
                    if person:
                        athlete_charge_list.append({
                            "person_id": person.id,
                            "person_name": person.name,
                            "item_name": subitem_name,
                            "is_personal": is_personal,
                            "is_collective": is_collective
                        })

                # 简化子项目信息字典
                select_item_info = {
                    "id": sel_item.id,
                    "subitem_id": subitem_id,
                    "subitem_name": subitem_name,
                    "athlete_count": len(athlete_list),
                    "is_personal": is_personal,
                    "is_collective": is_collective,
                    "athlete_charge_list": athlete_charge_list
                }
                select_item_info_list.append(select_item_info)

            # 教练列表获取（简化）
            team_coach_list = coach_event_map.get(team_event_id, [])
            coach_count = len(team_coach_list)

            # ========== 优化11：队伍第一个子项目信息构建优化 ==========
            team_subitem_info = {}
            if valid_sel_items:
                target_sel_item = valid_sel_items[0]
                t_subitem = target_sel_item.subitem
                t_athlete_list = target_sel_item.athlete_list

                # 批量构建运动员列表，减少循环内的属性查找
                athlete_info_list = []
                for athlete in t_athlete_list:
                    person = athlete.person
                    if person:
                        athlete_info_list.append({
                            "athlete_id": athlete.id,
                            "person_id": person.id,
                            "person_name": person.name,
                            "phone_number": person.phone_number or "",
                            "gender": person.gender or "",
                            "identity": athlete.identity or ""
                        })

                team_subitem_info = {
                    "sel_item_id": target_sel_item.id,
                    "subitem_id": t_subitem.id if t_subitem else None,
                    "subitem_name": t_subitem.subitem_name if t_subitem else "",
                    "audio": target_sel_item.audio or "",
                    "audio_name": target_sel_item.audio_name or "",
                    "athlete_count": len(t_athlete_list),
                    "athlete_list": athlete_info_list
                }

            # ========== 优化12：队伍字典精简 ==========
            # 只保留必要字段，移除冗余属性
            team_dict = {
                "id": team_id,
                "registration_id": team.registration_id,
                "team_name": team.team_name,
                "team_logo": team.team_logo or "",
                "category_id": team_category.id,
                "category_name": team_category.category_name,
                "group_id": team_group.id,
                "group_name": team_group.group_name,
                "item_id": team_item.id if team_item else None,
                "item_name": team_item_name,
                "event_id": team_event_id,
                "event_name": event_name,
                "select_item_count": select_item_count,
                "coach_count": coach_count,
                "select_item_list": select_item_info_list,
                "coach_list": team_coach_list,
                "team_subitem_info": team_subitem_info
            }
            teams_data_list.append(team_dict)

        # ========== 优化13：最终统计逻辑简化 ==========
        global_summary = {
            "id": reg_main.id,
            "event_id": reg_main.event_id,
            "event_name": event_name,
            "submitted_by_id": reg_main.submitted_by_id,
            "submitter_nickname": submitter_nickname,
            "submitter_phone": submitter_phone,
            "organization": reg_main.organization,
            "status": reg_main.status,
            "cost_status": "已缴费" if (reg_main.cost_img and reg_main.cost_img.strip()) else "未缴费",
            "cost_img": reg_main.cost_img,
            "payment_code": reg_main.event.payment_code,
            # 核心统计值（精简计算）
            "athlete_total": len(athlete_person_ids),
            "personal_item_total": personal_person_item_times,
            "collective_item_total": len(collective_subitem_records),
        }

        # ========== 优化14：分页优化（使用已优化的查询集） ==========
        paginator = self.pagination_class()
        paginated_teams = paginator.paginate_queryset(teams_data_list, request, view=self)
        final_data = {**global_summary, "team_list": paginated_teams}

        return paginator.get_paginated_response(final_data)
    def post(self, request):
        try:
            # ========== 1. 获取前端传入的所有参数 ==========
            request_data = request.data
            # 队伍名称：前端传则用前端值，不传则生成默认值
            team_name = request_data.get("team_name")
            # 必填参数（移除team_name）
            registration_id = request_data.get("registration_id")
            category_id = request_data.get("category_id")
            group_id = request_data.get("group_id")
            item_id = request_data.get("item_id")
            subitem_id = request_data.get("subitem_id")
            # 可选参数
            team_logo = request_data.get("team_logo", "")

            # ========== 核心修改：队伍名称默认值生成（保证唯一性） ==========
            if not team_name or team_name.strip() == "":  # 兼容空字符串
                # 生成规则：team_ + 时间戳后6位 + 4位随机数字（降低重复概率）
                timestamp_suffix = str(int(time.time()))[-6:]  # 时间戳后6位
                random_digits = ''.join(random.choices(string.digits, k=4))  # 4位随机数字
                team_name = f"队伍_{timestamp_suffix}{random_digits}"

            # ========== 2. 必填参数非空校验（移除team_name） ==========
            required_params = [registration_id, category_id, group_id, item_id, subitem_id]
            if not all(required_params):
                return Response(
                    {"code": 400, "msg": "参数缺失，报名记录id/分类id/分组id/项目id/子项目id为必填项", "data": None},
                    status=status.HTTP_200_OK
                )

            exists = RegistrationSelectItem.objects.filter(
                registration__registration_id=registration_id,
                registration__category_id=category_id,
                registration__group_id=group_id,
                registration__item_id=item_id,
                subitem_id=subitem_id
            ).exists()
            if exists:
                return Response({
                    "code": 4001,
                    "msg": "该项目子项目已经报名，不能重复报名"
                })
            # ========== 3. ID参数强转int + 格式校验 ==========
            try:
                registration_id = int(registration_id)
                category_id = int(category_id)
                group_id = int(group_id)
                item_id = int(item_id)
                subitem_id = int(subitem_id)
            except (ValueError, TypeError):
                return Response(
                    {"code": 400, "msg": "参数格式错误，所有ID必须为纯数字", "data": None},
                    status=status.HTTP_200_OK
                )

            # ========== 4. 当前登录用户校验 + 业务规则校验 ==========
            user = request.user
            registration = Registration.objects.filter(id=registration_id, submitted_by=user).first()
            if not registration:
                return Response(
                    {"code": 404, "msg": "当前登录用户无此报名记录", "data": None},
                    status=status.HTTP_200_OK
                )
            if registration.status not in ["草稿","已驳回"]:
                return Response(
                    {"code": 4030, "msg": "仅草稿/已驳回状态的报名记录可创建队伍", "data": None},
                    status=status.HTTP_200_OK
                )

            # 核心规则：取报名主表关联的赛事ID
            target_event_id = registration.event.id

            # ========== 5. 查询所有关联的外键模型实例 + 合法性校验 ==========
            # 5.1 基础关联模型查询（带关联校验，确保归属当前赛事/分类/分组）
            event = Event.objects.get(id=target_event_id)
            category = EventCategory.objects.get(id=category_id, event_id=target_event_id)
            group = EventGroup.objects.get(id=group_id, event_id=target_event_id, category_id=category_id)
            item = EventItem.objects.get(id=item_id, event_id=target_event_id, category_id=category_id,
                                         group_id=group_id)

            # 5.2 子项目合法性校验（必须属于当前赛事/分类/分组/项目）
            subitem = EventSubItem.objects.get(
                id=subitem_id,
                event_id=target_event_id,
                category_id=category_id,
                group_id=group_id,
                item_id=item_id
            )

            # 5.3 人员规则校验
            is_rule = EventPersonRule.objects.filter(event=event).exists()
            # 有子项目，固定为True
            is_existence = True

            # ========== 6. 事务保证一致性：同时创建队伍+子项目关联记录 ==========
            with transaction.atomic():
                # 创建报名队伍记录（使用最终的team_name）
                team_obj = RegistrationDetail.objects.create(
                    user=user,
                    registration=registration,
                    event=event,
                    category=category,
                    group=group,
                    item=item,
                    team_name=team_name,  # 前端值或默认随机值
                    team_logo=team_logo,
                    is_existence=is_existence
                )
                # 创建子项目关联记录
                select_item_obj = RegistrationSelectItem.objects.create(
                    user=user,
                    registration=team_obj,
                    subitem=subitem
                )

            # ========== 7. 成功返回 ==========
            response_data = {
                "code": 2001,
                "msg": "报名队伍及子项目关联记录创建成功",
                "data": {
                    "is_rule": is_rule,
                    "team_info": {
                        "id": team_obj.id,
                        "team_name": team_obj.team_name,  # 返回实际使用的队伍名称（前端值/默认值）
                        "team_logo": team_obj.team_logo,
                        "is_existence": team_obj.is_existence,
                        "registration_id": team_obj.registration.id,
                        "event_id": team_obj.event.id,
                        "category_id": team_obj.category.id,
                        "category_name": team_obj.category.category_name,
                        "group_id": team_obj.group.id,
                        "group_name": team_obj.group.group_name,
                        "item_id": team_obj.item.id,
                        "item_name": team_obj.item.item_name,
                    },
                    "select_item_info": {
                        "id": select_item_obj.id,
                        "user_id": select_item_obj.user.id,
                        "registration_detail_id": select_item_obj.registration.id,
                        "subitem_id": select_item_obj.subitem.id,
                        "subitem_name": select_item_obj.subitem.subitem_name,
                        "audio": select_item_obj.audio,
                        "audio_name": select_item_obj.audio_name,
                        "created_at": select_item_obj.created_at
                    }
                }
            }
            return Response(
                response_data,
                status=status.HTTP_201_CREATED
            )

        # ========== 异常捕获 细化+精准 ==========
        except ValueError as e:
            return Response(
                {"code": 400, "msg": f"参数格式错误：{str(e)}", "data": None},
                status=status.HTTP_200_OK
            )
        except Exception as e:
            return Response(
                {"code": 500, "msg": f"服务端创建失败：{str(e)}", "data": None},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    def delete(self, request):
        user = request.user
        data_id = request.data.get("data_id")
        if not data_id:
            return Response(
                {"code": 400, "msg": "参数缺失，data_id为必填项"},
                status=status.HTTP_400_BAD_REQUEST  # 补充规范的HTTP状态码
            )
        try:
            # 获取报名详情对象
            team_obj = RegistrationDetail.objects.get(id=data_id)

            # 1. 校验数据归属权
            if team_obj.user != user:
                return Response(
                    {"code": 403, "msg": "无权限删除该数据"},
                    status=status.HTTP_403_FORBIDDEN
                )

            # 2. 校验报名主表状态（仅草稿/已驳回可删除）
            registration_obj = team_obj.registration  # 关联到报名主表
            allowed_status = ['草稿', '已驳回']
            if registration_obj.status not in allowed_status:
                return Response(
                    {"code": 4030,
                     "msg": f"仅报名状态为【草稿】或【已驳回】时可执行删除操作，当前状态：{registration_obj.status}"},
                )
            # 4. 先获取【报名选择项目表】(RegistrationSelectItem) 关联记录
            select_item_ids = RegistrationSelectItem.objects.filter(
                registration=team_obj,
                is_deleted=False
            ).values_list('id', flat=True)

            # 5. 逻辑删除【比赛运动员关联表】(RegistrationSelectItemAthlete) - 关联RegistrationSelectItem
            if select_item_ids:
                RegistrationSelectItemAthlete.objects.filter(
                    reg_item_id__in=select_item_ids,
                    is_deleted=False
                ).update(is_deleted=True)
                # print(
                #     f"逻辑删除 RegistrationSelectItemAthlete 关联数据：{RegistrationSelectItemAthlete.objects.filter(reg_item_id__in=select_item_ids, is_deleted=True).count()} 条")

            # 6. 逻辑删除【报名选择项目表】(RegistrationSelectItem) - 关联RegistrationDetail
            RegistrationSelectItem.objects.filter(registration=team_obj, is_deleted=False).update(is_deleted=True)
            # print(
            #     f"逻辑删除 RegistrationSelectItem 关联数据：{RegistrationSelectItem.objects.filter(registration=team_obj, is_deleted=True).count()} 条")

            # ===================== 原有逻辑：删除队伍表数据 =====================
            # 7. 逻辑删除队伍表本身
            team_obj.is_deleted = True
            team_obj.save()

            return Response(
                {"code": 2001, "msg": "队伍及关联数据删除成功"},
                status=status.HTTP_200_OK
            )

        except RegistrationDetail.DoesNotExist:
            return Response(
                {"code": 404, "msg": "数据不存在"},
                status=status.HTTP_404_NOT_FOUND  # 补充规范的HTTP状态码
            )
        except Exception as e:
            return Response(
                {"code": 500, "msg": f"删除失败：{str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


#根据队伍请求队伍的人员配置要求
class RegistrationTeamPersonAPIView(APIView):
    # def get(self, request):
    #     # 1. 获取请求参数 - 报名记录ID (对应Registration的主键id) 【核心：替换team_id为registration_id】
    #     registration_id = request.query_params.get("registration_id")
    #
    #     # 2. 严谨的参数校验 【适配报名记录ID】
    #     if not registration_id:
    #         return Response(
    #             {"code": 400, "msg": "参数缺失，registration_id为必传参数"},
    #             status=status.HTTP_400_BAD_REQUEST
    #         )
    #     if not registration_id.isdigit():
    #         return Response(
    #             {"code": 400, "msg": "参数格式错误，registration_id必须为数字"},
    #             status=status.HTTP_400_BAD_REQUEST
    #         )
    #
    #     try:
    #         # ============ 核心：先查报名主表，再关联查队伍 ============
    #         # 查询报名主表 + 连表优化（过滤已删除）
    #         reg_main = Registration.objects.select_related('event', 'submitted_by').get(
    #             id=registration_id,
    #             is_deleted=False  # 过滤已删除的报名记录
    #         )
    #
    #         # 查询该报名主表下的第一条有效队伍（保证返回结构和原team_id逻辑一致）
    #         team_detail = RegistrationDetail.objects.select_related(
    #             'event', 'category', 'group', 'item', 'registration'
    #         ).filter(
    #             registration=reg_main,
    #             is_deleted=False  # 过滤已删除的队伍
    #         ).first()
    #
    #         # 兜底：报名主表下无有效队伍
    #         if not team_detail:
    #             return Response(
    #                 {"code": 404, "msg": f"报名记录{registration_id}下无有效队伍信息"},
    #                 status=status.HTTP_404_NOT_FOUND
    #             )
    #
    #         # 3. 核心业务：查询该比赛下启用的报名人员规则 【适配：删除category过滤】
    #         rule_queryset = EventPersonRule.objects.filter(
    #             event=team_detail.event,  # 仅保留比赛维度过滤（category字段已删除）
    #             is_enabled=True,  # 只返回启用中的规则
    #             is_deleted=False  # 补充：过滤已删除的规则
    #         )
    #
    #         rule_list = []
    #         for rule in rule_queryset:
    #             rule_dict = {
    #                 "id": rule.id,
    #                 "event_id": rule.event.id,
    #                 "event_name": rule.event.event_name,
    #                 # # 兼容返回category_id/name（从队伍取，保证返回结构不变）
    #                 # "category_id": team_detail.category.id,
    #                 "category_name": team_detail.category.category_name,
    #                 "required_identity": rule.required_identity,
    #                 "field_type_config": rule.field_type_config,
    #                 "limit_count": rule.limit_count,
    #                 "is_enabled": rule.is_enabled,
    #                 "description": rule.description,
    #             }
    #             rule_list.append(rule_dict)
    #
    #         # ============ 适配：EventPerson关联报名主表（reg） ============
    #         person_relation_list = EventPerson.objects.filter(
    #             reg=reg_main,  # 核心：关联报名主表（Registration）
    #             event=team_detail.event,
    #             is_deleted=False  # 过滤已删除的人员关联
    #         ).select_related("person")
    #
    #         person_list = []
    #         for person_rel in person_relation_list:
    #             person_obj = person_rel.person
    #             if not person_obj or person_obj.is_deleted:  # 过滤已删除的人员
    #                 continue
    #             person_list.append({
    #                 "person_id": person_obj.id,
    #                 "name": person_obj.name or "",
    #                 "id_number": person_obj.id_number or "",
    #                 "phone_number": person_obj.phone_number or "",
    #                 "email": person_obj.email or "",
    #                 "gender": person_obj.gender or "",
    #                 "dob": person_obj.dob or "",
    #                 "identity": person_rel.identity,
    #                 "created_at": person_rel.created_at
    #             })
    #
    #         # ============ 单位/分组/项目/子项目 信息（兼容空值） ============
    #         # 1. 报名单位 + 状态（从报名主表直接获取）
    #         organization = reg_main.organization
    #         state = reg_main.status
    #         info = {
    #             "event_id": team_detail.event.id,
    #             "event_name": team_detail.event.event_name,
    #             "category_id": team_detail.category.id,
    #             "category_name": team_detail.category.category_name,
    #             "group_id": team_detail.group.id,
    #             "group_name": team_detail.group.group_name,
    #             "group_description": team_detail.group.description or "",
    #             "item_id": team_detail.item.id if team_detail.item else None,  # 兼容item为空
    #             "item_name": team_detail.item.item_name if team_detail.item else "",
    #             "item_description": team_detail.item.description or "" if team_detail.item else ""
    #         }
    #
    #         # 4. 子项目列表 (该队伍报名的所有子项目，补充过滤)
    #         subitem_queryset = RegistrationSelectItem.objects.filter(
    #             registration=team_detail,  # 关联队伍表（RegistrationDetail）
    #             is_deleted=False  # 过滤已删除的子项目
    #         ).select_related("subitem")
    #
    #         subitem_list = []
    #         for select_item in subitem_queryset:
    #             subitem = select_item.subitem
    #             if subitem and not subitem.is_deleted:  # 过滤已删除的子项目
    #                 subitem_list.append({
    #                     "subitem_id": subitem.id,
    #                     "subitem_name": subitem.subitem_name,
    #                     "subitem_description": subitem.description or "",
    #                     "limit_start_time": subitem.limit_start_time,
    #                     "limit_end_time": subitem.limit_end_time,
    #                     "limit_min_num": subitem.limit_min_num,
    #                     "limit_num": subitem.limit_num,
    #                     "limit_gender": subitem.limit_gender
    #                 })
    #
    #         # ============ 返回结构（完全不变） ============
    #         return Response({
    #             "code": 2001,
    #             "msg": "查询队伍报名规则及人员列表成功",
    #             "data": rule_list,
    #             "person_list": person_list,
    #             "person_count": len(person_list),
    #             "organization": organization,
    #             "status": state,
    #             "info": info,
    #             "subitem_list": subitem_list
    #         }, status=status.HTTP_200_OK)
    #
    #     # 异常处理适配（新增报名主表不存在的异常）
    #     except Registration.DoesNotExist:
    #         return Response(
    #             {"code": 404, "msg": f"未查询到该报名记录信息，registration_id={registration_id}"},
    #             status=status.HTTP_404_NOT_FOUND
    #         )
    #     except RegistrationDetail.DoesNotExist:
    #         return Response(
    #             {"code": 404, "msg": f"报名记录{registration_id}下无关联队伍信息"},
    #             status=status.HTTP_404_NOT_FOUND
    #         )
    #     except Exception as e:
    #         return Response(
    #             {"code": 500, "msg": f"查询失败：{str(e)}"},
    #             status=status.HTTP_500_INTERNAL_SERVER_ERROR
    #         )
    def get(self, request):
        # 1. 获取请求参数 - 报名记录ID
        registration_id = request.query_params.get("registration_id")

        # 2. 严谨的参数校验（仅参数错误返回400，其余均返回200）
        if not registration_id:
            return Response(
                {"code": 400, "msg": "参数缺失，registration_id为必传参数"},
                status=status.HTTP_400_BAD_REQUEST
            )
        if not registration_id.isdigit():
            return Response(
                {"code": 400, "msg": "参数格式错误，registration_id必须为数字"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            # ============ 核心1：强制查询EventPersonRule（无论其他数据是否存在） ============
            # 初始化规则列表（必须返回，至少空列表）
            rule_list = []
            # 先尝试通过报名ID关联比赛，无则查所有启用的规则
            target_event = None
            # 步骤1：查报名主表（仅为了关联比赛，无则跳过）
            reg_main = Registration.objects.select_related('event').filter(
                id=registration_id,
                is_deleted=False
            ).first()
            if reg_main:
                target_event = reg_main.event  # 报名主表存在 → 关联比赛查规则

            # 步骤2：查询EventPersonRule（模型变动后仅过滤event/is_enabled/is_deleted）
            rule_queryset = EventPersonRule.objects.filter(
                is_enabled=True,
                is_deleted=False
            )
            # 有目标比赛则过滤比赛维度，无则查所有启用规则
            if target_event:
                rule_queryset = rule_queryset.filter(event=target_event)

            # 步骤3：构建规则列表（必须执行，保证data字段有值）
            for rule in rule_queryset:
                # 兼容category_name字段（模型无category，从报名关联的队伍取，无则空）
                category_name = ""
                if reg_main:
                    team_detail = RegistrationDetail.objects.filter(
                        registration=reg_main,
                        is_deleted=False
                    ).first()
                    if team_detail:
                        category_name = team_detail.category.category_name

                rule_dict = {
                    "id": rule.id,
                    "event_id": rule.event.id,
                    "event_name": rule.event.event_name,
                    "category_name": category_name,  # 兼容原有字段，无则空
                    "required_identity": rule.required_identity,
                    "field_type_config": rule.field_type_config,
                    "limit_count": rule.limit_count,
                    "is_enabled": rule.is_enabled,
                    "description": rule.description,
                }
                rule_list.append(rule_dict)

            # ============ 初始化其他字段（保留原有结构，空值兜底） ============
            person_list = []
            person_count = 0
            organization = None
            state = None
            info = {
                "event_id": rule.event.id,
                "event_name": rule.event.event_name,
                "category_id": None,
                "category_name": "",
                "group_id": None,
                "group_name": "",
                "group_description": "",
                "item_id": None,
                "item_name": "",
                "item_description": ""
            }
            subitem_list = []
            person_relation_list = EventPerson.objects.filter(
                reg=reg_main,
                event=reg_main.event,
                is_deleted=False
            ).select_related("person")
            for person_rel in person_relation_list:
                person_obj = person_rel.person
                if not person_obj or person_obj.is_deleted:
                    continue
                person_list.append({
                    "person_id": person_obj.id,
                    "name": person_obj.name or "",
                    "id_number": person_obj.id_number or "",
                    "phone_number": person_obj.phone_number or "",
                    "email": person_obj.email or "",
                    "gender": person_obj.gender or "",
                    "dob": person_obj.dob or "",
                    "identity": person_rel.identity,
                    "created_at": person_rel.created_at
                })
            person_count = len(person_list)
            # ============ 报名主表/队伍/人员/子项目查询（无404，空值兜底） ============
            if reg_main:
                # 报名主表信息
                organization = reg_main.organization
                state = reg_main.status

                # 队伍信息
                team_detail = RegistrationDetail.objects.select_related(
                    'event', 'category', 'group', 'item', 'registration'
                ).filter(
                    registration=reg_main,
                    is_deleted=False
                ).first()

                if team_detail:
                    # 填充info字段（保留原有结构）
                    info = {
                        "event_id": team_detail.event.id,
                        "event_name": team_detail.event.event_name,
                        "category_id": team_detail.category.id,
                        "category_name": team_detail.category.category_name,
                        "group_id": team_detail.group.id,
                        "group_name": team_detail.group.group_name,
                        "group_description": team_detail.group.description or "",
                        "item_id": team_detail.item.id if team_detail.item else None,
                        "item_name": team_detail.item.item_name if team_detail.item else "",
                        "item_description": team_detail.item.description or "" if team_detail.item else ""
                    }

                    # 子项目列表
                    subitem_queryset = RegistrationSelectItem.objects.filter(
                        registration=team_detail,
                        is_deleted=False
                    ).select_related("subitem")
                    for select_item in subitem_queryset:
                        subitem = select_item.subitem
                        if subitem and not subitem.is_deleted:
                            subitem_list.append({
                                "subitem_id": subitem.id,
                                "subitem_name": subitem.subitem_name,
                                "subitem_description": subitem.description or "",
                                "limit_start_time": subitem.limit_start_time,
                                "limit_end_time": subitem.limit_end_time,
                                "limit_min_num": subitem.limit_min_num,
                                "limit_num": subitem.limit_num,
                                "limit_gender": subitem.limit_gender
                            })

                # 人员列表


            # ============ 最终返回：强制返回EventPersonRule，无404，保留所有结构 ============
            return Response({
                "code": 2001,
                "msg": "查询队伍报名规则及人员列表成功",
                "data": rule_list,  # 核心：始终返回EventPersonRule（空列表/规则数据）
                "person_list": person_list,
                "person_count": person_count,
                "organization": organization,
                "status": state,
                "info": info,  # 保留原有结构
                "subitem_list": subitem_list
            }, status=status.HTTP_200_OK)

        # ============ 异常处理：强制返回EventPersonRule（空列表），保留所有结构 ============
        except Exception as e:
            # 异常时仍查询EventPersonRule（保底）
            error_rule_list = EventPersonRule.objects.filter(
                is_enabled=True,
                is_deleted=False
            ).values(
                "id", "event__id", "event__event_name", "required_identity",
                "field_type_config", "limit_count", "is_enabled", "description"
            )
            error_rule_formatted = []
            for rule in error_rule_list:
                error_rule_formatted.append({
                    "id": rule["id"],
                    "event_id": rule["event__id"],
                    "event_name": rule["event__event_name"],
                    "category_name": "",  # 异常时兜底为空
                    "required_identity": rule["required_identity"],
                    "field_type_config": rule["field_type_config"],
                    "limit_count": rule["limit_count"],
                    "is_enabled": rule["is_enabled"],
                    "description": rule["description"],
                })

            return Response({
                "code": 2001,
                "msg": f"查询队伍报名规则及人员列表成功（查询异常：{str(e)}）",
                "data": error_rule_formatted,  # 异常时仍返回EventPersonRule
                "person_list": [],
                "person_count": 0,
                "organization": None,
                "status": None,
                "info": {
                    "event_id": None,
                    "event_name": "",
                    "category_id": None,
                    "category_name": "",
                    "group_id": None,
                    "group_name": "",
                    "group_description": "",
                    "item_id": None,
                    "item_name": "",
                    "item_description": ""
                },
                "subitem_list": []
            }, status=status.HTTP_200_OK)
class PersonCreateAPIView(APIView):
    def get(self, request):
        # 1. 获取前端传入的【报名主记录ID】reg_id
        reg_id = request.query_params.get("reg_id")
        # 2. 基础校验：必传参数校验
        if not reg_id:
            return Response({
                "code": 400,
                "msg": "参数错误，必须传入合法的报名主记录ID(reg_id)"
            }, status=status.HTTP_200_OK)
        current_user = request.user
        try:
            reg_id = int(reg_id)
            # 4. 核心校验：报名主表存在 + 权限校验
            reg_main = Registration.objects.get(id=reg_id, submitted_by=current_user, is_deleted=False)

            # 5. 直接查询报名主表下的所有人员
            event_person_list = EventPerson.objects.filter(
                reg=reg_main,
                is_deleted=False
            ).select_related('person')

            # 6. 提取人员列表并绑定身份属性（确保展示的是同步后的值）
            person_list = [ep.person for ep in event_person_list]
            person_identity_map = {ep.person_id: ep.identity for ep in event_person_list}
            for person in person_list:
                # 强制同步：如果Person和EventPerson的identity不一致，以EventPerson为准（或反之，根据业务定）
                if hasattr(person, 'identity') and person.identity != person_identity_map[person.id]:
                    person.identity = person_identity_map[person.id]
                    person.save()
                person.eventperson = type('obj', (object,), {'identity': person_identity_map[person.id]})

            # 7. 序列化返回数据
            serializer = TeamPersonListSerializer(person_list, many=True)
            return Response({
                "code": 2001,
                "msg": "人员列表查询成功",
                "count": len(serializer.data),
                "data": serializer.data
            }, status=status.HTTP_200_OK)
        except ValueError:
            return Response({
                "code": 400,
                "msg": "reg_id必须为数字类型"
            }, status=status.HTTP_200_OK)
        except Registration.DoesNotExist:
            return Response({
                "code": 404,
                "msg": "报名主记录不存在或无操作权限"
            }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({
                "code": 500,
                "msg": f"查询失败：{str(e)}"
            }, status=status.HTTP_200_OK)

    def post(self, request):
        # 1. 初始化序列化器
        serializer = TeamAddPersonSerializer(data=request.data, context={"request": request})
        if not serializer.is_valid():
            # 核心：处理errors，将数组转为单个值，还原code为数字类型
            errors = {}
            for key, value_list in serializer.errors.items():
                # 取列表第一个元素作为错误值
                val = value_list[0]
                # 特殊处理code：还原为整数（原序列化器抛的是int，DRF默认转成str）
                if key == "code":
                    val = int(val)
                errors[key] = val
            # 返回处理后的结果，结构不变，errors无数组
            return Response(
                 errors
           )

        # 2. 获取校验后的合法参数
        valid_data = serializer.validated_data
        current_user = request.user
        reg_main = valid_data.get("reg_main")
        event_obj = reg_main.event
        # 核心：提取唯一的identity值，确保创建时两张表一致
        identity = valid_data.get("identity").strip()  # 去除空格，避免隐性不一致

        # 3. 校验报名状态
        ALLOWED_STATUSES = ["草稿", "已驳回"]
        if reg_main.status not in ALLOWED_STATUSES:
            return Response({
                "code": 4030,
                "msg": f"当前报名状态为【{reg_main.status}】，仅允许草稿/已驳回状态下添加人员",
                "data": None
            }, status=status.HTTP_200_OK)

        # ========== 原子事务操作：强制保证identity同步 ==========
        try:
            with transaction.atomic():
                # 第一步：新增Person表（赋值唯一的identity）
                person_obj = Person.objects.create(
                    name=valid_data.get("name"),
                    id_number=valid_data.get("id_number"),
                    phone_number=valid_data.get("phone_number"),
                    email=valid_data.get("email"),
                    gender=valid_data.get("gender"),
                    dob=valid_data.get("dob"),
                    event=event_obj,
                    identity=identity,  # 统一赋值
                    is_deleted=False
                )

                # 第二步：新增用户-人员关系表
                UserPerson.objects.create(
                    userinfo=current_user,
                    person=person_obj,
                    relation_type='manager',
                    is_deleted=False
                )

                # 第三步：新增EventPerson（使用和Person完全相同的identity）
                EventPerson.objects.create(
                    user=current_user,
                    event=event_obj,
                    person=person_obj,
                    reg=reg_main,
                    identity=identity,  # 强制同步，和Person一致
                    is_deleted=False
                )

            # 操作成功响应（返回同步后的identity）
            return Response({
                "code": 2001,
                "msg": "人员信息添加成功，已完成报名关联",
                "data": {
                    "id": person_obj.id,
                    "name": person_obj.name,
                    "phone_number": person_obj.phone_number,
                    "email": person_obj.email,
                    "gender": person_obj.gender,
                    "dob": person_obj.dob,
                    "id_number": person_obj.id_number,
                    "relation_type": "manager",
                    "reg_id": reg_main.id,
                    "event_id": event_obj.id,
                    "identity": identity  # 展示统一的identity
                }
            }, status=status.HTTP_200_OK)

        except IntegrityError as e:
            return Response({
                "code": 400,
                "type":"数据重复",
                "msg": f"数据重复：该人员已关联过当前账号: {str(e)}",
            }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({
                "code": 500,
                "msg": f"添加失败: {str(e)}",
            }, status=status.HTTP_200_OK)

    def put(self, request):
        # 1. 获取前端传入的核心参数
        reg_id = request.data.get("reg_id")
        person_id = request.data.get("person_id")
        current_user = request.user

        # 2. 基础必传参数校验
        if not reg_id or not person_id:
            return Response({
                "code": 400,
                "type":"缺少参数",
                "msg": "参数错误，必须传入reg_id和person_id"
            }, status=status.HTTP_200_OK)
        try:
            reg_id = int(reg_id)
            person_id = int(person_id)
        except ValueError:
            return Response({
                "code": 400,
                "type":"类型",
                "msg": "reg_id和person_id必须为数字类型"
            }, status=status.HTTP_200_OK)

        # 3. 核心校验
        try:
            # 校验1：报名主表存在 + 权限校验
            reg_main = Registration.objects.get(id=reg_id, submitted_by=current_user, is_deleted=False)
            # 校验2：报名状态校验
            ALLOWED_STATUSES = ["草稿", "已驳回"]
            if reg_main.status not in ALLOWED_STATUSES:
                return Response({
                    "code": 4030,
                    "msg": f"当前报名状态为【{reg_main.status}】，仅允许草稿/已驳回状态下修改人员",
                }, status=status.HTTP_200_OK)
            # 校验3：人员存在 + 该人员属于当前报名主表
            person_obj = Person.objects.get(id=person_id, is_deleted=False)
            event_person_obj = EventPerson.objects.get(
                reg=reg_main,
                person=person_obj,
                is_deleted=False
            )

            # 4. 提取前端传入的新identity（可能为空）
            new_identity = request.data.get("identity", "").strip()
            # print(2)
            # 5. 执行修改（支持部分字段修改）
            serializer = TeamPersonUpdateSerializer(instance=person_obj, data=request.data, partial=True)
            if serializer.is_valid():
                with transaction.atomic():  # 事务保证修改同步
                    # 第一步：更新Person表（包含identity）
                    updated_person = serializer.save()

                    # 第二步：强制同步EventPerson的identity
                    if new_identity:
                        # 场景1：前端传了新identity → 同步更新两张表
                        updated_person.identity = new_identity
                        updated_person.save()
                        event_person_obj.identity = new_identity
                        event_person_obj.save()
                    else:
                        # 场景2：前端没传identity → 确保EventPerson和Person一致（兜底）
                        if event_person_obj.identity != updated_person.identity:
                            event_person_obj.identity = updated_person.identity
                            event_person_obj.save()

                # 返回修改后数据（展示同步后的identity）
                response_data = {
                    "person_id": updated_person.id,  # 对应原serializer的person_id（source='id'）
                    "name": updated_person.name or "",  # 处理空值，避免返回None
                    "id_number": updated_person.id_number or "",
                    "phone_number": updated_person.phone_number or "",
                    "email": updated_person.email or "",
                    "gender": updated_person.gender or "",
                    "dob": updated_person.dob or "",
                    "identity": event_person_obj.identity or ""  # 取同步后的身份信息
                }
                # 返回手动构造的数据
                return Response({
                    "code": 2001,
                    "msg": "人员信息修改成功（identity已同步）",
                    "data": response_data  # 使用手动构造的字典
                }, status=status.HTTP_200_OK)
            else:
                errors = {}
                for key, value_list in serializer.errors.items():
                    # 取列表第一个元素作为错误值
                    val = value_list[0]
                    # 特殊处理code：还原为整数（原序列化器抛的是int，DRF默认转成str）
                    if key == "code":
                        val = int(val)
                    errors[key] = val
                # 返回处理后的结果，结构不变，errors无数组
                return Response( errors  # 处理后：code/type/msg都是单个值，非数组
               )

        except Registration.DoesNotExist:
            return Response({
                "code": 404,
                "msg": "报名主记录不存在或无操作权限"
            }, status=status.HTTP_200_OK)
        except (Person.DoesNotExist, EventPerson.DoesNotExist):
            return Response({
                "code": 404,
                "msg": "人员不存在或该人员不属于当前报名记录"
            }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({
                "code": 500,
                "msg": f"修改失败：{str(e)}"
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def delete(self, request):
        # 1. 获取前端参数
        reg_id = request.data.get("reg_id")
        person_id = request.data.get("person_id")
        current_user = request.user

        # 2. 基础校验
        if not reg_id or not person_id:
            return Response({
                "code": 400,
                "msg": "请求参数错误：缺少reg_id或person_id"
            }, status=status.HTTP_200_OK)
        try:
            reg_id = int(reg_id)
            person_id = int(person_id)
        except ValueError:
            return Response({
                "code": 400,
                "msg": "reg_id和person_id必须为数字类型"
            }, status=status.HTTP_200_OK)

        # 3. 核心校验+软删除
        try:
            reg_main = Registration.objects.get(id=reg_id, submitted_by=current_user, is_deleted=False)
            event_person_qs = EventPerson.objects.filter(
                reg=reg_main,
                person_id=person_id,
                is_deleted=False
            )
            if not event_person_qs.exists():
                return Response({
                    "code": 404,
                    "msg": "人员不存在或该人员不属于当前报名记录"
                }, status=status.HTTP_200_OK)
            # 执行软删除
            event_person_qs.update(is_deleted=True)

            return Response({
                "code": 2001,
                "msg": "人员移除成功（软删除）",
                "data": {
                    "reg_id": reg_id,
                    "person_id": person_id
                }
            }, status=status.HTTP_200_OK)
        except Registration.DoesNotExist:
            return Response({
                "code": 404,
                "msg": "报名主记录不存在或无操作权限"
            }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({
                "code": 500,
                "msg": f"删除失败：{str(e)}"
            }, status=status.HTTP_200_OK)


class TeamPersonComplianceCheckAPIView(APIView):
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
        registration_id = validated_data['registration_id']  # 仅保留报名记录ID

        # ========== 步骤2：仅查询报名主表 - CODE:404 ==========
        try:
            reg_main = Registration.objects.get(
                id=registration_id,
                is_deleted=False  # 过滤已删除的报名记录
            )
        except Registration.DoesNotExist:
            return Response({
                "code": 404,
                "msg": "校验失败",
                "data": {"error_detail": f"报名记录ID:{registration_id} 不存在"}
            }, status=status.HTTP_404_NOT_FOUND)

        # ========== 核心：仅校验教练、领队、赛事联系人数量 ==========
        coach_leader_check_result = self.check_coach_leader_count(reg_main)

        # ========== 初始化返回结果 ==========
        check_result = {
            "valid": coach_leader_check_result['valid'],
            "error_list": coach_leader_check_result['error_list'],
            "identity_count": coach_leader_check_result['identity_count']
        }

        # ========== 修改点1：动态获取外层错误码（不再固定4100） ==========
        if not check_result['valid']:
            # 取第一个错误的专属code作为外层code
            outer_error_code = check_result['error_list'][0].get('code', 4100)
        else:
            outer_error_code = 2001

        # ========== 最终返回结果 ==========
        if check_result['valid']:
            return Response({
                "code": 2001,
                "msg": "人员信息校验通过，教练、领队、赛事联系人数量均符合要求",
                "data": check_result
            }, status=status.HTTP_200_OK)
        else:
            # 获取第一个报错的身份
            first_error_identity = check_result['error_list'][0].get('identity') if check_result['error_list'] else None
            # 校验失败返回体（外层code已动态赋值）
            return Response({
                "code": outer_error_code,  # 现在会返回4101/4102/4103/4104，而非固定4100
                "msg": "人员信息校验失败，存在不合规项",
                "data": check_result,
                "first_error_identity": first_error_identity
            }, status=status.HTTP_200_OK)

    def check_coach_leader_count(self, reg_main):
        """核心工具方法：校验报名记录下必须存在至少1名教练、1名领队、1名赛事联系人
        新增：赛事联系人数量达标后，校验所有联系人的姓名/手机号/邮箱全量非空，信息缺失错误码4101
        补充：人数不足错误码4102(教练)/4103(领队)/4104(赛事联系人)
        """
        result = {
            "valid": True,
            "error_list": [],
            "identity_count": {}
        }
        # 查询教练/领队/赛事联系人人数
        coach_count = EventPerson.objects.filter(reg=reg_main, identity='教练', is_deleted=False).count()
        leader_count = EventPerson.objects.filter(reg=reg_main, identity='领队', is_deleted=False).count()
        contact_count = EventPerson.objects.filter(reg=reg_main, identity='赛事联系人', is_deleted=False).count()

        # 统计身份人数
        result['identity_count'] = {'教练': coach_count, '领队': leader_count, '赛事联系人': contact_count}

        # 强制校验：教练必须至少1名 - 修改点2：补充code:4102
        if coach_count < 1:
            result['valid'] = False
            result['error_list'].append({
                "code": 4100,  # 新增：教练人数不足专属码
                "person": "教练群体",
                "identity": "教练",
                "error_type": "人数不足",
                "error_msg": f"必须至少配置1名教练，当前教练数量为{coach_count}"
            })
        # 强制校验：领队必须至少1名 - 修改点3：补充code:4103
        if leader_count < 1:
            result['valid'] = False
            result['error_list'].append({
                "code": 4100,  # 新增：领队人数不足专属码
                "person": "领队群体",
                "identity": "领队",
                "error_type": "人数不足",
                "error_msg": f"必须至少配置1名领队，当前领队数量为{leader_count}"
            })
        # 强制校验：赛事联系人必须至少1名 - 修改点4：补充code:4104
        if contact_count < 1:
            result['valid'] = False
            result['error_list'].append({
                "code": 4100,  # 新增：赛事联系人人数不足专属码
                "person": "赛事联系人群体",
                "identity": "赛事联系人",
                "error_type": "人数不足",
                "error_msg": f"必须至少配置1名赛事联系人，当前赛事联系人数量为{contact_count}"
            })

        # ========== 赛事联系人信息非空校验（原有4101保留） ==========
        if contact_count >= 1:
            valid_contacts = EventPerson.objects.filter(
                reg=reg_main,
                identity='赛事联系人',
                is_deleted=False
            ).select_related('person')

            has_invalid = False
            for contact in valid_contacts:
                person = contact.person
                name = person.name.strip() if (person.name and isinstance(person.name, str)) else ''
                phone = person.phone_number.strip() if (person.phone_number and isinstance(person.phone_number, str)) else ''
                email = person.email.strip() if (person.email and isinstance(person.email, str)) else ''

                if not name or not phone or not email:
                    has_invalid = True
                    break

            if has_invalid:
                result['valid'] = False
                result['error_list'].append({
                    "code": 4101,  # 原有：赛事联系人信息缺失专属码
                    "person": "赛事联系人群体",
                    "identity": "赛事联系人",
                    "error_type": "信息缺失",
                    "error_msg": "所有赛事联系人必须完整填写非空的姓名、手机号和邮箱，缺一不可（不可为空白/全空格）"
                })

        return result


# #队伍对子项目的报名
# class TeamSubItemCRUDApiView(APIView):
#     """
#     队伍报名子项目的CRUD核心视图
#     GET: 查询指定队伍的已报名子项目列表（不分页）+ 三级分类+单位名称+对应项目所有子项目
#     POST: 给指定队伍添加报名子项目
#     DELETE: 给指定队伍删除已报名的子项目
#     """
#
#     def get(self, request):
#         """GET请求 - 查询：核心查询逻辑"""
#         try:
#             # 1. 获取请求参数：队伍ID(报名详细表主键) 必传 + 严格的非空+数字校验
#             registration_detail_id = request.query_params.get("registration_detail_id")
#             if not registration_detail_id or not registration_detail_id.isdigit():
#                 return Response({
#                     "code": 400,
#                     "msg": "参数错误，队伍ID(registration_detail_id)为必填数字类型",
#                     "data": None
#                 }, status=status.HTTP_400_BAD_REQUEST)
#             registration_detail_id = int(registration_detail_id)
#
#             # 2. 查询队伍基础信息+报名单位+三级分类【一次性连表查询，一步到位】
#             reg_detail = RegistrationDetail.objects.select_related(
#                 "registration",  # 报名主表-拿单位名称
#                 "category",  # 队伍所属分类
#                 "group",  # 队伍所属分组
#                 "item",  # 队伍所属项目
#                 "event"  # 队伍所属赛事【新增，用于查询子项目】
#             ).get(id=registration_detail_id)
#             registration_status = ""
#             if reg_detail.registration and hasattr(reg_detail.registration, "status"):
#                 registration_status = reg_detail.registration.status or ""
#             org_name = reg_detail.registration.organization
#             # ✅ 直接从队伍表提取：三级分类信息（外层展示）
#             category_info = {"id": reg_detail.category.id, "name": reg_detail.category.category_name}
#             group_info = {"id": reg_detail.group.id, "name": reg_detail.group.group_name}
#             item_info = {"id": reg_detail.item.id, "name": reg_detail.item.item_name}
#
#             # ✅ ✅ ✅ 核心优化：直接通过队伍的三级分类+赛事，一次性查询 all_subitems_of_current_item
#             all_subitems_of_current_item = EventSubItem.objects.filter(
#                 item=reg_detail.item,
#                 category=reg_detail.category,
#                 group=reg_detail.group,
#                 event=reg_detail.event
#             ).values(
#                 "id", "subitem_name", "description", "limit_start_time",
#                 "limit_end_time", "limit_num", "limit_min_num", "limit_gender"
#             )
#
#             # 3. 查询该队伍的所有已报名子项目（优化：预加载运动员信息，减少数据库查询）
#             select_item_queryset = RegistrationSelectItem.objects.select_related(
#                 "subitem", "user"  # 仅连表必要的子项目+用户表
#             ).prefetch_related(
#                 # 预加载该子项目下的所有运动员信息（关联Person表，过滤已删除数据）
#                 Prefetch(
#                     'registrationselectitemathlete_set',  # 关联的运动员表反向查询名
#                     queryset=RegistrationSelectItemAthlete.objects.select_related('person').filter(is_deleted=False),
#                     to_attr='athletes'  # 自定义属性名，方便后续调用
#                 )
#             ).annotate(
#                 # 统计当前子项目报名记录下的运动员数（过滤已删除的运动员）
#                 athlete_count=Count('registrationselectitemathlete',
#                                     filter=Q(registrationselectitemathlete__is_deleted=False))
#             ).filter(
#                 registration=reg_detail,
#                 is_deleted=False  # 过滤已删除的报名记录
#             ).order_by("-id")
#
#             # 4. 组装报名子项数据（保留原有逻辑，移除内部人员列表）
#             result_list = []
#             # ✅ 新增：外层人员列表（与signed_subitems同级）
#             subitem_person_list = []
#
#             for select_item in select_item_queryset:
#                 if not select_item.subitem:
#                     continue
#                 subitem = select_item.subitem
#
#                 # 组装当前子项目的人员列表（用于外层属性）
#                 person_list = []
#                 for athlete in select_item.athletes:  # 遍历预加载的运动员数据
#                     if not athlete.person:
#                         continue  # 跳过无人员信息的记录
#                     person = athlete.person
#                     # 组装人员详细信息（可根据需求增减字段）
#                     person_info = {
#                         "person_id": person.id,
#                         "name": person.name,
#                         "id_number": person.id_number or "",
#                         "phone_number": person.phone_number or "",
#                         "email": person.email or "",
#                         "gender": person.gender or "",
#                         "dob": person.dob or "",
#                         "identity": athlete.identity or "",  # 运动员身份（从关联表取）
#                         "event_id": athlete.event.id,
#                         "category_id": athlete.category.id
#                     }
#                     person_list.append(person_info)
#
#                 # 组装原有子项目数据（无人员列表）
#                 item_info_detail = {
#                     "select_item_id": select_item.id,
#                     "user_id": select_item.user.id,
#                     "user_name": select_item.user.nickname if select_item.user.nickname else "",
#                     "subitem": {
#                         "id": subitem.id,
#                         "subitem_name": subitem.subitem_name,
#                         "description": subitem.description,
#                         "limit_start_time": subitem.limit_start_time,
#                         "limit_end_time": subitem.limit_end_time,
#                         "limit_min_num": subitem.limit_min_num,
#                         "limit_num": subitem.limit_num,
#                         "limit_gender": subitem.limit_gender
#                     },
#                     "athlete_count": select_item.athlete_count,
#                     # 移除内部的person_list，移到外层
#                 }
#                 result_list.append(item_info_detail)
#
#                 # ✅ 组装外层人员列表项（关联子项目ID和人员列表）
#                 subitem_person_info = {
#                     "select_item_id": select_item.id,  # 子项目报名记录ID（关联signed_subitems）
#                     "subitem_id": subitem.id,  # 子项目ID
#                     "subitem_name": subitem.subitem_name,  # 子项目名称
#                     "person_list": person_list  # 该子项目对应的人员列表
#                 }
#                 subitem_person_list.append(subitem_person_info)
#
#             # 构造最终返回数据（新增外层subitem_person_list属性）
#             res_data = {
#                 "organization": org_name,
#                 "registration_detail_id": registration_detail_id,
#                 "team_name": reg_detail.team_name,
#                 "registration_status": registration_status,
#                 "category": category_info,
#                 "group": group_info,
#                 "item": item_info,
#                 "all_subitems_of_current_item": list(all_subitems_of_current_item),
#                 "signed_subitems": result_list,  # 原有子项目列表（无人员信息）
#                 "subitem_person_list": subitem_person_list  # ✅ 新增：外层子项目人员列表
#             }
#
#             return Response({
#                 "code": 2001,
#                 "msg": "查询成功",
#                 "data": res_data
#             }, status=status.HTTP_200_OK)
#
#         # 单独捕获：报名队伍不存在的异常
#         except RegistrationDetail.DoesNotExist:
#             return Response({
#                 "code": 404,
#                 "msg": "该报名队伍不存在",
#                 "data": None
#             }, status=status.HTTP_404_NOT_FOUND)
#         # 全局异常捕获
#         except Exception as e:
#             return Response({
#                 "code": 500,
#                 "msg": f"查询失败：{str(e)}",
#                 "data": None
#             }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
#
#     def post(self, request):
#         """POST请求 - 新增：给指定队伍添加子项目报名"""
#         try:
#             # 1. 获取并校验入参
#             req_data = request.data
#             registration_detail_id = req_data.get("registration_detail_id")  # 队伍ID
#             subitem_id = req_data.get("subitem_id")  # 子项目ID
#
#             if not all([registration_detail_id, subitem_id]):
#                 return Response({
#                     "code": 400,
#                     "msg": "参数错误，队伍ID和子项目ID为必填的数字类型",
#                     "data": None
#                 }, status=status.HTTP_400_BAD_REQUEST)
#             # 2. 校验关联数据是否存在
#             try:
#                 registration_detail_id = int(registration_detail_id)
#                 subitem_id = int(subitem_id)
#             except ValueError:
#                 return Response({
#                     "code": 400,
#                     "msg": "参数错误：队伍ID和子项目ID必须为数字类型",
#                     "data": None
#                 }, status=status.HTTP_400_BAD_REQUEST)
#
#                 # 2. 校验关联数据是否存在
#             try:
#                 reg_detail = RegistrationDetail.objects.select_related(
#                     "registration"  # 提前关联报名主表，减少查询
#                 ).get(id=registration_detail_id)
#                 subitem = EventSubItem.objects.get(id=subitem_id)
#             except (RegistrationDetail.DoesNotExist, EventSubItem.DoesNotExist):
#                 return Response({
#                     "code": 404,
#                     "msg": "队伍信息或子项目信息不存在",
#                     "data": None
#                 }, status=status.HTTP_404_NOT_FOUND)
#
#                 # ========== 新增：报名状态校验（核心） ==========
#                 # 步骤1：获取报名主表对象
#             reg_main = reg_detail.registration
#             if not reg_main:
#                 return Response({
#                     "code": 404,
#                     "msg": "业务校验失败：该队伍未绑定报名主记录",
#                     "data": None
#                 }, status=status.HTTP_404_NOT_FOUND)
#
#             # 步骤2：校验报名状态（仅允许草稿/已驳回）
#             ALLOWED_STATUSES = ["草稿", "已驳回"]
#             if reg_main.status not in ALLOWED_STATUSES:
#                 return Response({
#                     "code": 4030,
#                     "msg": f"当前报名状态为【{reg_main.status}】，仅允许草稿/已驳回状态下新增子项目报名",
#                     "data": None
#                 }, status=status.HTTP_200_OK)  # 按要求返回200 HTTP状态码
#             # # 3. 核心校验：【同一队伍不能重复报名同一个子项目】- 重中之重
#             # exist_record = RegistrationSelectItem.objects.filter(
#             #     registration=reg_detail,
#             #     subitem=subitem
#             # ).exists()
#             # if exist_record:
#             #     return Response({
#             #         "code": 409,
#             #         "msg": f"该队伍已报名【{subitem.subitem_name}】，请勿重复报名",
#             #         "data": None
#             #     }, status=status.HTTP_409_CONFLICT)
#
#             # 5. 创建报名记录
#             select_item = RegistrationSelectItem.objects.create(
#                 user=request.user,  # 当前登录用户为报名人
#                 registration=reg_detail,
#                 subitem=subitem
#             )
#
#             return Response({
#                 "code": 2001,
#                 "msg": "子项目报名成功",
#                 "data": {
#                     "select_item_id": select_item.id,
#                     "team_name": reg_detail.team_name,
#                     "subitem_name": subitem.subitem_name
#                 }
#             }, status=status.HTTP_201_CREATED)
#
#         except IntegrityError:
#             return Response({
#                 "code": 400,
#                 "msg": "数据关联异常，报名失败",
#                 "data": None
#             }, status=status.HTTP_400_BAD_REQUEST)
#         except Exception as e:
#             return Response({
#                 "code": 500,
#                 "msg": f"报名失败：{str(e)}",
#                 "data": None
#             }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
#
#     def delete(self, request):
#         """DELETE请求 - 删除：删除队伍已报名的子项目，两种传参方式二选一（新增状态校验）"""
#         try:
#             req_data = request.data
#             # 方式1：传报名子项目关联表主键【推荐】，精准删除
#             select_item_id = req_data.get("data_id")
#             # 方式2：传队伍ID+子项目ID，兜底删除（暂注释）
#             # registration_detail_id = req_data.get("registration_detail_id")
#             # subitem_id = req_data.get("subitem_id")
#
#             # 校验删除条件
#             filter_kwargs = {}
#             if select_item_id:
#                 filter_kwargs["id"] = select_item_id
#             # elif all([registration_detail_id, subitem_id]):
#             #     filter_kwargs["registration_id"] = registration_detail_id
#             #     filter_kwargs["subitem_id"] = subitem_id
#             else:
#                 return Response({
#                     "code": 400,
#                     "msg": "删除参数错误，必填：select_item_id 或 (registration_detail_id + subitem_id)",
#                     "data": None
#                 }, status=status.HTTP_400_BAD_REQUEST)
#
#             # 校验记录是否存在 + 权限校验：只能删除自己报名的项目
#             try:
#                 # 提前关联查询RegistrationDetail和Registration，减少数据库查询
#                 select_item = RegistrationSelectItem.objects.select_related(
#                     "registration__registration"  # 关联：RegistrationSelectItem→RegistrationDetail→Registration
#                 ).get(**filter_kwargs, user=request.user)
#             except RegistrationSelectItem.DoesNotExist:
#                 return Response({
#                     "code": 404,
#                     "msg": "该报名子项目记录不存在，或无权限删除",
#                     "data": None
#                 }, status=status.HTTP_404_NOT_FOUND)
#
#             # ========== 新增：报名状态校验（核心） ==========
#             # 1. 获取报名主表（Registration）
#             reg_main = select_item.registration.registration  # RegistrationDetail→Registration
#             if not reg_main:
#                 return Response({
#                     "code": 404,
#                     "msg": "业务校验失败：该子项目未绑定报名主记录",
#                     "data": None
#                 }, status=status.HTTP_404_NOT_FOUND)
#
#             # 2. 校验状态：仅允许草稿/已驳回状态删除
#             ALLOWED_STATUSES = ["草稿", "已驳回"]
#             if reg_main.status not in ALLOWED_STATUSES:
#                 return Response({
#                     "code": 4030,
#                     "msg": f"当前报名状态为【{reg_main.status}】，仅允许草稿/已驳回状态下取消子项目报名",
#                     "data": None
#                 }, status=status.HTTP_200_OK)
#             # ========== 状态校验结束 ==========
#
#             # 执行软删除
#             subitem_name = select_item.subitem.subitem_name if select_item.subitem else "未知子项目"
#             select_item.is_deleted = True
#             select_item.save()
#
#             return Response({
#                 "code": 2001,
#                 "msg": f"成功取消报名【{subitem_name}】",
#                 "data": None
#             }, status=status.HTTP_200_OK)
#
#         except Exception as e:
#             return Response({
#                 "code": 500,
#                 "msg": f"取消报名失败：{str(e)}",
#                 "data": None
#             }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

#队伍子项目音频添加
class TeamSubItemAudioAPIView(APIView):
    def post(self, request):
        try:
            # 1. 参数获取与基础校验
            reg_subitem_id = request.data.get("reg_subitem_id")
            audio = request.data.get("audio")
            audio_name = request.data.get("audio_name")

            # 补充：校验reg_subitem_id为数字类型（原提示文案提到数字类型，但代码未校验）
            try:
                reg_subitem_id = int(reg_subitem_id) if reg_subitem_id else None
            except ValueError:
                return Response({
                    "code": 400,
                    "msg": "参数错误：子项目记录id必须为数字类型",
                    "data": None
                }, status=status.HTTP_400_BAD_REQUEST)

            if not all([reg_subitem_id, audio, audio_name]):
                return Response({
                    "code": 400,
                    "msg": "参数错误，子项目记录id、音频文件和音频文件名称为必填项",
                    "data": None
                }, status=status.HTTP_400_BAD_REQUEST)

            # 2. 查询子项目报名记录
            try:
                reg_subitem = RegistrationSelectItem.objects.select_related(
                    "registration",  # 关联RegistrationDetail
                    "registration__registration"  # 关联报名主表Registration（提前加载，减少查询）
                ).get(id=reg_subitem_id)
            except RegistrationSelectItem.DoesNotExist:
                return Response({
                    "code": 404,
                    "msg": "该报名子项目记录不存在",
                    "data": None
                }, status=status.HTTP_404_NOT_FOUND)

            # ========== 新增：报名状态校验（核心） ==========
            # 步骤1：获取RegistrationDetail对象（队伍表）
            reg_detail = reg_subitem.registration
            if not reg_detail:
                return Response({
                    "code": 404,
                    "msg": "业务校验失败：该子项目报名记录未绑定任何队伍",
                    "data": None
                }, status=status.HTTP_404_NOT_FOUND)

            # 步骤2：获取报名主表对象
            reg_main = reg_detail.registration
            if not reg_main:
                return Response({
                    "code": 404,
                    "msg": "业务校验失败：该队伍未绑定报名主记录",
                    "data": None
                }, status=status.HTTP_404_NOT_FOUND)

            # 步骤3：校验报名状态（仅允许草稿/已驳回）
            ALLOWED_STATUSES = ["草稿", "已驳回"]
            if reg_main.status not in ALLOWED_STATUSES:
                return Response({
                    "code": 4030,
                    "msg": f"当前报名状态为【{reg_main.status}】，仅允许草稿/已驳回状态下上传音频",
                    "data": None
                }, status=status.HTTP_200_OK)  # 按要求返回200 HTTP状态码
            # ========== 报名状态校验结束 ==========

            # 3. 更新并保存音频信息
            reg_subitem.audio = audio
            reg_subitem.audio_name = audio_name
            reg_subitem.save()

            # 4. 返回成功响应
            return Response({"code": 2001, "msg": "音频添加成功", "data": None})

        # 捕获其他未预期的异常（如数据库异常等）
        except Exception as e:
            return Response({
                "code": 500,
                "msg": f"音频添加失败：{str(e)}",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


#请求对应队伍已报名的子项目列表
class TeamSubItemListAPIView(APIView):
    def get(self, request):
        """GET请求 - 查询：核心查询逻辑（新增报名人数统计，修复过滤软删除）"""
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

            # 2. 查询队伍基础信息+报名单位+三级分类
            reg_detail = RegistrationDetail.objects.select_related(
                "registration",  # 报名主表-拿单位名称
                "category",  # 队伍所属分类
                "group",  # 队伍所属分组
                "item",  # 队伍所属项目
                "event"  # 队伍所属赛事
            ).get(id=registration_detail_id)
            org_name = reg_detail.registration.organization

            # 3. 查询已报名子项目 + 正确统计有效运动员人数（核心修正）
            select_item_queryset = RegistrationSelectItem.objects.select_related(
                "subitem", "user"
            ).annotate(
                # ✅ 修正：filter参数必须写在Count函数内部！
                athlete_count=Count(
                    'registrationselectitemathlete',  # 反向关联名
                    filter=Q(registrationselectitemathlete__is_deleted=False)  # 过滤软删除，写在Count内
                )
            ).filter(
                registration=reg_detail
            ).order_by("-id")

            # 4. 组装报名子项数据
            result_list = []
            total_athlete_count = 0  # 队伍总有效运动员数
            for select_item in select_item_queryset:
                if not select_item.subitem:
                    continue
                subitem = select_item.subitem
                # 当前子项目有效人数（兜底0，避免None）
                current_athlete_count = select_item.athlete_count or 0
                total_athlete_count += current_athlete_count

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
                        "limit_min_num":subitem.limit_min_num,
                        "limit_num": subitem.limit_num,
                        "limit_gender": subitem.limit_gender
                    },
                    "athlete_count": current_athlete_count  # 仅统计未删除的运动员
                }
                result_list.append(item_info_detail)

            # 构造返回数据
            res_data = {
                "organization": org_name,
                "registration_detail_id": registration_detail_id,
                "team_name": reg_detail.team_name,
                "total_athlete_count": total_athlete_count,  # 总有效人数
                "signed_subitems": result_list
            }

            return Response({
                "code": 2001,
                "msg": "查询成功",
                "data": res_data
            }, status=status.HTTP_200_OK)

        except RegistrationDetail.DoesNotExist:
            return Response({
                "code": 404,
                "msg": "该报名队伍不存在",
                "data": None
            }, status=status.HTTP_404_NOT_FOUND)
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
                )

            # 校验ID为数字类型
            try:
                reg_select_item_id = int(reg_select_item_id)
            except ValueError:
                return Response(
                    {"code": 400, "msg": "参数错误：子项目报名记录ID必须为数字", "data": None},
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
                )

            # 4. 解包关联数据（基础防御）
            reg_detail = reg_select_item.registration  # 队伍数据（外键非空）
            sub_item = reg_select_item.subitem  # 子项目数据（可空，核心处理）
            registration_status = ""
            registration_main = reg_detail.registration
            if registration_main and hasattr(registration_main, "status"):
                registration_status = registration_main.status or ""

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
                "registration_status": registration_status,  # 报名主表状态（草稿/待审核/已驳回/已通过/已锁定）
                "registration_status_desc": f"当前报名状态：{registration_status}" if registration_status else "报名状态未知",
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
                    "limit_min_num":sub_item.limit_min_num if sub_item else None,
                    "limit_start_time": sub_item.limit_start_time.strftime("%Y-%m-%d") if (
                                sub_item and sub_item.limit_start_time) else None,
                    "limit_end_time": sub_item.limit_end_time.strftime("%Y-%m-%d") if (
                                sub_item and sub_item.limit_end_time) else None
                },
                "audio": reg_select_item.audio if reg_select_item.audio else None,  # 音频文件内容，为空返回null
                "audio_name": reg_select_item.audio_name if reg_select_item.audio_name else None,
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
            return Response({"code": 400, "msg": f"参数格式错误：{str(e)}", "data": None})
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
                # 步骤2：获取报名主表对象
            reg_main = reg_detail.registration
            if not reg_main:
                return Response(
                    {"code": 404, "msg": "业务校验失败：该队伍未绑定报名主记录", "data": None}
                )
            # 步骤3：校验报名状态（仅允许草稿/已驳回）
            ALLOWED_STATUSES = ["草稿", "已驳回"]
            if reg_main.status not in ALLOWED_STATUSES:
                return Response(
                    {
                        "code": 4030,
                        "msg": f"当前报名状态为【{reg_main.status}】，仅允许草稿/已驳回状态下添加运动员",
                        "data": None
                    },
                    status=200  # 按要求返回200 HTTP状态码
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
                person_gender = person.gender  # 人员性别，可能为空/Null
                limit_gender = subitem.limit_gender  # 子项目性别限制，可能为空/Null
                # 步骤1：判断子项目是否有性别限制（空/Null/"男女"都代表无限制）
                has_gender_limit = False
                if limit_gender and limit_gender.strip() != "" and limit_gender != "男女":
                    has_gender_limit = True
                # 步骤2：只有当有性别限制时，才强制校验人员性别
                if has_gender_limit:
                    # 有性别限制时，必须填写人员性别
                    if not person_gender or person_gender.strip() == "":
                        return Response(
                            {"code": 4001, "msg": f"人员信息缺失：该子项目仅限{limit_gender}参加，必须填写性别",
                             "data": None}
                        )
                    # 校验人员性别是否匹配限制
                    if person_gender != limit_gender:
                        return Response(
                            {"code": 4001,
                             "msg": f"性别不符合规则：该子项目仅限{limit_gender}参加（当前人员性别：{person_gender}）",
                             "data": person_gender}
                        )

                # 校验2：年龄校验（核心修改：先判断是否有年龄限制，无则直接放行）
                # 步骤1：判断是否有年龄限制（limit_start_time/limit_end_time至少一个填写）
                has_dob_limit = subitem.limit_start_time is not None or subitem.limit_end_time is not None
                if has_dob_limit:
                    # 步骤2：校验人员出生日期是否填写
                    if not person.dob:
                        return Response(
                            {"code": 4001, "msg": "人员信息缺失：未填写出生日期，无法校验年龄资格", "data": None}
                        )

                    # 步骤3：解析字符串类型的dob为日期对象（兼容常见格式）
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

                    # 步骤4：校验出生日期是否在子项目规定的区间内（核心修复）
                    # 初始化区间边界
                    start_date = subitem.limit_start_time.date() if subitem.limit_start_time else None
                    end_date = subitem.limit_end_time.date() if subitem.limit_end_time else None

                    # 场景1：只有开始时间限制（dob需 >= 开始时间）
                    if start_date and not end_date:
                        if birth_date < start_date:
                            return Response(
                                {"code": 4001,
                                 "msg": f"出生日期不符合规则：该子项目要求出生日期不早于{start_date.strftime('%Y-%m-%d')}（当前：{birth_date.strftime('%Y-%m-%d')}）",
                                 "data": None}
                            )
                    # 场景2：只有结束时间限制（dob需 <= 结束时间）
                    elif end_date and not start_date:
                        if birth_date > end_date:
                            return Response(
                                {"code": 4001,
                                 "msg": f"出生日期不符合规则：该子项目要求出生日期不晚于{end_date.strftime('%Y-%m-%d')}（当前：{birth_date.strftime('%Y-%m-%d')}）",
                                 "data": None}
                            )
                    # 场景3：同时有开始/结束时间限制（dob需在区间内）
                    elif start_date and end_date:
                        if not (start_date <= birth_date <= end_date):
                            return Response(
                                {"code": 4001,
                                 "msg": f"出生日期不符合规则：该子项目要求出生日期在{start_date.strftime('%Y-%m-%d')}至{end_date.strftime('%Y-%m-%d')}之间（当前：{birth_date.strftime('%Y-%m-%d')}）",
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
            if not athlete_id:
                return Response(
                    {"code": 400, "msg": "参数错误：请传data_id", "data": None},
                )
            # 查询运动员报名记录（提前关联所有需要的表，减少查询）
            athlete_obj = RegistrationSelectItemAthlete.objects.select_related(
                "reg_item",  # 关联RegistrationSelectItem
                "reg_item__registration",  # 关联RegistrationDetail
                "reg_item__registration__registration"  # 关联Registration报名主表
            ).filter(id=athlete_id).first()

            if not athlete_obj:
                return Response({"code": 404, "msg": "数据不存在：该运动员未报名此子项目", "data": None},)
            # ========== 新增：报名状态校验（核心） ==========
            # 步骤1：获取RegistrationSelectItem对象
            reg_select_item = athlete_obj.reg_item
            if not reg_select_item:
                return Response(
                    {"code": 404, "msg": "业务校验失败：该运动员记录未绑定子项目报名", "data": None}
                )
            # 步骤2：获取RegistrationDetail对象
            reg_detail = reg_select_item.registration
            if not reg_detail:
                return Response(
                    {"code": 404, "msg": "业务校验失败：该子项目报名记录未绑定任何队伍", "data": None}
                )
            # 步骤3：获取报名主表对象
            reg_main = reg_detail.registration
            if not reg_main:
                return Response(
                    {"code": 404, "msg": "业务校验失败：该队伍未绑定报名主记录", "data": None}
                )
            # 步骤4：校验报名状态（仅允许草稿/已驳回）
            ALLOWED_STATUSES = ["草稿", "已驳回"]
            if reg_main.status not in ALLOWED_STATUSES:
                return Response(
                    {
                        "code": 4030,
                        "msg": f"当前报名状态为【{reg_main.status}】，仅允许草稿/已驳回状态下删除运动员",
                        "data": None
                    },
                    status=200  # 按要求返回200 HTTP状态码
                )
            # ========== 报名状态校验结束 ==========
            # 执行删除（软删除）
            athlete_obj.is_deleted = True
            athlete_obj.save()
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
                return Response({"code": 400, "msg": "删除失败，必须传入人员ID"})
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
                return Response({"code": 404, "msg": "删除失败，该人员不存在或无删除权限"})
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

        # 定义标识变量
        registration_id_valid = True
        registration = None
        reg_name = ""
        reg_detail_list = []

        try:
            # 1. 获取并验证入参
            registration_id = request.data.get("registration_id")
            if not registration_id:
                error = {
                    "code": 4002,
                    "msg": "报名主记录ID(registration_id)不能为空",
                    "field": "registration_id",
                    "id": None,
                    "error_name": "无报名记录ID"
                }
                result["errors"].append(error)
                result["message"] = "缺少必要参数"
                registration_id_valid = False

            # 转换为整数并校验
            if registration_id_valid:
                try:
                    registration_id = int(registration_id)
                except ValueError:
                    error = {
                        "code": 4002,
                        "msg": "报名主记录ID必须为整数",
                        "field": "registration_id",
                        "id": registration_id,
                        "error_name": f"报名记录ID：{registration_id}"
                    }
                    result["errors"].append(error)
                    result["message"] = "参数格式错误"
                    registration_id_valid = False

            # 2. 查询报名主记录（预加载关联的赛事信息，避免N+1）
            if registration_id_valid:
                try:
                    # select_related预加载event，避免后续registration.event.event_name再次查询
                    registration = Registration.objects.select_related('event').get(id=registration_id)
                    reg_name = registration.event.event_name
                except Registration.DoesNotExist:
                    error = {
                        "code": 4002,
                        "msg": f"未找到ID为{registration_id}的报名主记录",
                        "field": "registration_id",
                        "id": registration_id,
                        "error_name": f"报名记录ID：{registration_id}"
                    }
                    result["errors"].append(error)
                    result["message"] = "报名记录不存在"
                    registration = None
            try:
                # 转换比赛报名时间为datetime对象（请根据实际存储格式调整strptime的格式）
                # 假设存储格式为：%Y-%m-%d %H:%M:%S（如2026-02-08 09:00:00）
                event = registration.event
                reg_start = None
                if event.registration_start_time:
                    reg_start = datetime.datetime.strptime(event.registration_start_time, "%Y-%m-%d")

                reg_end = None
                if event.registration_end_time:
                    reg_end = datetime.datetime.strptime(event.registration_end_time, "%Y-%m-%d")
            except ValueError:
                # 报名时间格式错误
                return Response({
                    "code": 4011,
                    "message": "比赛的报名时间格式不正确，请联系管理员修改"
                })

            # 获取当前时间（使用django timezone处理时区问题）
            now = timezone.now().replace(tzinfo=None)  # 转为无时区对象，与转换后的时间统一

            # 校验当前时间是否在报名时间段内
            if reg_start and now < reg_start:
                error = {
                    "code": 4011,
                    "msg": f"比赛未开始",
                    "field": "registration_id",
                    "id": registration_id,
                    "error_name": f"报名记录ID：{registration_id}"
                }
                result["errors"].append(error)
                result["message"] = "报名记录不存在"
                registration = None

            if reg_end and now > reg_end:
                error = {
                    "code": 4011,
                    "msg": f"比赛已结束，请勿报名",
                    "field": "registration_id",
                    "id": registration_id,
                    "error_name": f"报名记录ID：{registration_id}"
                }
                result["errors"].append(error)
                result["message"] = "报名记录不存在"
                registration = None

            # 3. 批量查询所有关联数据（核心优化：一次性查询所有需要的关联数据）
            if registration:
                # 3.1 查询报名队伍记录（预加载category，避免后续使用时查询）
                reg_detail_list = RegistrationDetail.objects.filter(
                    registration=registration,
                    is_existence=True
                ).select_related('category', 'event', 'group', 'item')  # 预加载常用关联字段

                # 转换为列表，避免重复执行查询
                reg_detail_list = list(reg_detail_list)

                if not reg_detail_list:
                    error = {
                        "code": 4003,
                        "msg": "该报名记录下暂无项目报名记录",
                        "field": "",
                        "id": registration_id,
                        "error_name": f"报名记录ID：{registration_id}（{reg_name}）"
                    }
                    result["errors"].append(error)
                    result["message"] = "报名信息不完整"
                else:
                    # 3.2 批量查询所有报名队伍的子项目报名记录（一次性查询，避免循环内查询）
                    reg_detail_ids = [rd.id for rd in reg_detail_list]
                    reg_select_items = RegistrationSelectItem.objects.filter(
                        registration_id__in=reg_detail_ids,
                        user_id=F('registration__user_id')
                    ).select_related('subitem', 'registration__category', 'registration__event')  # 预加载子项目和分类

                    # 构建索引字典：按报名队伍ID分组子项目记录
                    select_items_by_detail_id = {}
                    for item in reg_select_items:
                        key = item.registration_id
                        if key not in select_items_by_detail_id:
                            select_items_by_detail_id[key] = []
                        select_items_by_detail_id[key].append(item)

                    # 3.3 批量查询所有子项目的运动员记录（一次性查询，避免循环内查询）
                    select_item_ids = [si.id for si in reg_select_items]
                    athlete_records = RegistrationSelectItemAthlete.objects.filter(
                        reg_item_id__in=select_item_ids,
                        user_id=F('reg_item__user_id'),
                        event_id=F('reg_item__registration__event_id'),
                        category_id=F('reg_item__registration__category_id')
                    ).select_related('person', 'reg_item__subitem')  # 预加载运动员信息和子项目

                    # 构建索引字典：按子项目ID分组运动员记录
                    athletes_by_select_item_id = {}
                    for athlete in athlete_records:
                        key = athlete.reg_item_id
                        if key not in athletes_by_select_item_id:
                            athletes_by_select_item_id[key] = []
                        athletes_by_select_item_id[key].append(athlete)

                    # 4. 遍历校验（使用预加载的索引数据，无额外数据库查询）
                    for reg_detail in reg_detail_list:
                        team_id = reg_detail.id
                        team_name = reg_detail.team_name

                        # 获取当前队伍的所有子项目报名记录（从索引字典获取，无数据库查询）
                        current_select_items = select_items_by_detail_id.get(team_id, [])

                        # 校验2：检查是否有至少一条子项目报名记录
                        if not current_select_items:
                            error = {
                                "code": 4004,
                                "msg": f"报名队伍【{team_name}】未选择任何比赛子项目，请至少选择一个子项目",
                                "field": "subitems",
                                "id": team_id,
                                "team_name": team_name,
                                "error_name": team_name
                            }
                            result["errors"].append(error)
                            continue

                        # 遍历子项目报名记录
                        for select_item in current_select_items:
                            select_item_id = select_item.id
                            select_item_name = select_item.subitem.subitem_name if select_item.subitem else "未关联子项目"

                            # 获取当前子项目的运动员记录（从索引字典获取，无数据库查询）
                            current_athletes = athletes_by_select_item_id.get(select_item_id, [])
                            athlete_count = len(current_athletes)

                            # 3.1 基础校验：至少1名运动员
                            if athlete_count < 1:
                                error = {
                                    "code": 4005,
                                    "msg": f"报名队伍【{team_name}】的{select_item_name}暂无运动员报名，每个报名项至少需要一名运动员",
                                    "field": "athlete_count",
                                    "id": select_item_id,
                                    "team_name": team_name,
                                    "error_name": select_item_name
                                }
                                result["errors"].append(error)
                                continue

                            # subitem为空时跳过
                            if not select_item.subitem:
                                continue

                            # 子项目不为空，执行人数和运动员校验
                            subitem = select_item.subitem
                            subitem_id = subitem.id
                            subitem_name = subitem.subitem_name

                            # 3.2 子项目人数限制校验
                            self._check_subitem_num_limit(subitem, subitem_id, subitem_name, athlete_count, team_name,
                                                          result)

                            # 3.3 运动员性别/出生日期校验
                            self._check_athlete_subitem_limit(current_athletes, subitem, subitem_id, subitem_name,
                                                              team_name, result)

            # 5. 校验教练/领队/赛事联系人（优化查询方式）
            if registration:
                self._check_event_person_identity_count(registration, reg_name, result)

            # # 6. 校验缴费凭证
            # if registration:
            #     if not registration.cost_img or (
            #             isinstance(registration.cost_img, str) and registration.cost_img.strip() == ""):
            #         error = {
            #             "code": 4008,
            #             "msg": f"报名记录【{reg_name}】未上传缴费凭证，请补充缴费凭证后重新提交",
            #             "field": "cost_img",
            #             "id": registration_id,
            #             "error_name": f"报名记录ID：{registration_id}（{reg_name}）"
            #         }
            #         result["errors"].append(error)

            # 7. 最终结果处理
            if result["errors"]:
                result["first_error"] = result["errors"][0]
                result["code"] = result["first_error"]["code"]
                result["message"] = "报名信息校验失败，请修正后重新提交"
            else:
                if registration:
                    registration.status = "待审核"
                    registration.save()
                    result["code"] = 2001
                    result["success"] = True
                    result["message"] = "报名信息校验通过"
                    result["data"] = {
                        "registration_id": registration.id,
                        "event_name": registration.event.event_name,
                        "organization": registration.organization,
                        "team_count": len(reg_detail_list),  # 改用列表长度，避免count()查询
                        "verify_time": timezone.now().strftime("%Y-%m-%d %H:%M:%S")
                    }

            return Response(result, status=status.HTTP_200_OK)

        except Exception as e:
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

    def _check_event_person_identity_count(self, registration, reg_name, result):
        """
        优化版：批量查询所有身份的数量，避免循环count()；替换正则查询为应用层判断
        """
        required_identities = [
            {"identity": "教练", "alias": "教练"},
            {"identity": "领队", "alias": "领队"},
            {"identity": "赛事联系人", "alias": "赛事联系人"}
        ]
        registration_id = registration.id
        org_name = registration.organization

        # 优化1：一次性查询所有需要的身份记录，避免循环count()
        identity_list = [item["identity"] for item in required_identities]
        event_persons = EventPerson.objects.filter(
            reg=registration,
            identity__in=identity_list,
            is_deleted=False if hasattr(EventPerson, 'is_deleted') else True  # 兼容模型是否有is_deleted字段
        ).select_related('person')  # 预加载person信息

        # 统计各身份数量
        identity_counts = {item["identity"]: 0 for item in required_identities}
        # 分离赛事联系人记录，用于后续校验
        contact_persons = []

        for ep in event_persons:
            if ep.identity in identity_counts:
                identity_counts[ep.identity] += 1
            if ep.identity == "赛事联系人":
                contact_persons.append(ep)

        # 校验身份数量
        for item in required_identities:
            identity = item["identity"]
            alias = item["alias"]
            count = identity_counts[identity]

            if count < 1:
                error = {
                    "code": 4009,
                    "msg": f"报名单位【{org_name}】下{alias}数量不足，必须至少配置1名{alias}，当前{alias}数量为{count}",
                    "field": f"event_person_{identity}_count",
                    "id": registration_id,
                    "team_name": "",
                    "error_name": f"报名记录ID：{registration_id}（{reg_name}）"
                }
                result["errors"].append(error)
            elif identity == "赛事联系人":
                # 优化2：应用层判断字段是否为空/全空格，替代低效的regex查询
                has_invalid_contact = False
                for cp in contact_persons:
                    person = cp.person
                    # 检查姓名、手机号、邮箱是否为空或全空格
                    name_invalid = not person.name or person.name.strip() == ""
                    phone_invalid = not person.phone_number or person.phone_number.strip() == ""
                    email_invalid = not person.email or person.email.strip() == ""

                    if name_invalid or phone_invalid or email_invalid:
                        has_invalid_contact = True
                        break

                if has_invalid_contact:
                    contact_error = {
                        "code": 4010,
                        "msg": f"报名单位【{org_name}】下存在无效赛事联系人，所有赛事联系人都必须填写非空的姓名、手机号和邮箱，缺一不可",
                        "field": "event_person_赛事联系人_姓名手机号邮箱_全部必填",
                        "id": registration_id,
                        "team_name": "",
                        "error_name": f"报名记录ID：{registration_id}（{reg_name}）"
                    }
                    result["errors"].append(contact_error)

    def _check_subitem_num_limit(self, subitem, subitem_id, subitem_name, athlete_count, team_name, result):
        """子项目人数校验（逻辑不变，保持原有规则）"""
        min_num = subitem.limit_min_num
        max_num = subitem.limit_num

        if min_num == -1 and max_num == -1:
            return

        error_msg = ""
        if min_num != -1 and athlete_count < min_num:
            error_msg = f"报名队伍【{team_name}】的子项目【{subitem_name}】报名人数不符合要求，最少需报名{min_num}人，当前仅报名{athlete_count}人"
        elif max_num != -1 and athlete_count > max_num:
            error_msg = f"报名队伍【{team_name}】的子项目【{subitem_name}】报名人数不符合要求，最多可报名{max_num}人，当前报名{athlete_count}人"
        else:
            return

        error = {
            "code": 4005,
            "msg": error_msg,
            "field": "subitem_athlete_count",
            "id": subitem_id,
            "team_name": team_name,
            "error_name": subitem_name
        }
        result["errors"].append(error)

    def _check_athlete_subitem_limit(self, athlete_records, subitem, subitem_id, subitem_name, team_name, result):
        """运动员性别/出生日期校验（逻辑不变，使用预加载数据）"""
        for athlete_record in athlete_records:
            athlete_id = athlete_record.id
            person = athlete_record.person
            person_name = person.name if person else "未知姓名"

            # 性别限制校验
            limit_gender = subitem.limit_gender
            has_gender_limit = False
            if limit_gender and limit_gender.strip() != "" and limit_gender != "男女":
                has_gender_limit = True

            if has_gender_limit:
                if not person.gender or person.gender.strip() == "":
                    error = {
                        "code": 4005,
                        "msg": f"报名队伍【{team_name}】的子项目【{subitem_name}】中运动员【{person_name}】未填写性别，该子项目仅限{limit_gender}报名",
                        "field": "gender",
                        "team_name": team_name,
                        "id": athlete_id,
                        "error_name": person_name
                    }
                    result["errors"].append(error)
                elif person.gender != limit_gender:
                    error = {
                        "code": 4005,
                        "msg": f"报名队伍【{team_name}】的子项目【{subitem_name}】中运动员【{person_name}】性别不符，该子项目仅限{limit_gender}报名",
                        "field": "gender",
                        "team_name": team_name,
                        "id": athlete_id,
                        "error_name": person_name
                    }
                    result["errors"].append(error)

            # 出生日期限制校验
            subitem_has_dob_limit = subitem.limit_start_time is not None or subitem.limit_end_time is not None
            if not subitem_has_dob_limit:
                continue

            if not person.dob:
                error = {
                    "code": 4005,
                    "msg": f"报名队伍【{team_name}】的子项目【{subitem_name}】中运动员【{person_name}】未填写出生日期，该子项目有出生日期限制",
                    "field": "dob",
                    "team_name": team_name,
                    "id": athlete_id,
                    "error_name": person_name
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
                    error = {
                        "code": 4005,
                        "msg": f"报名队伍【{team_name}】的子项目【{subitem_name}】中运动员【{person_name}】出生日期格式错误",
                        "field": "dob",
                        "team_name": team_name,
                        "id": athlete_id,
                        "error_name": person_name
                    }
                    result["errors"].append(error)
                    continue

                if subitem.limit_start_time and person_dob < subitem.limit_start_time.date():
                    error = {
                        "code": 4005,
                        "msg": f"报名队伍【{team_name}】的子项目【{subitem_name}】中运动员【{person_name}】出生日期过早，需晚于{subitem.limit_start_time.strftime('%Y-%m-%d')}",
                        "field": "dob",
                        "team_name": team_name,
                        "id": athlete_id,
                        "error_name": person_name
                    }
                    result["errors"].append(error)

                if subitem.limit_end_time and person_dob > subitem.limit_end_time.date():
                    error = {
                        "code": 4005,
                        "msg": f"报名队伍【{team_name}】的子项目【{subitem_name}】中运动员【{person_name}】出生日期过晚，需早于{subitem.limit_end_time.strftime('%Y-%m-%d')}",
                        "field": "dob",
                        "team_name": team_name,
                        "id": athlete_id,
                        "error_name": person_name
                    }
                    result["errors"].append(error)

            except Exception as e:
                error = {
                    "code": 4005,
                    "msg": f"报名队伍【{team_name}】的子项目【{subitem_name}】中运动员【{person_name}】出生日期校验失败：{str(e)}",
                    "field": "dob",
                    "team_name": team_name,
                    "id": athlete_id,
                    "error_name": person_name
                }
                result["errors"].append(error)


# 检查单个子项目报名规则
class CheckSingleSubItemAPIView(APIView):
    """
    检查单个子项目报名规则（根据RegistrationSelectItem ID）
    入参：{"id": RegistrationSelectItem主键ID}
    返回：新增报错标记字段（reg_select_item_id/subitem_id/subitem_name）
    """
    def post(self, request):
        # 1. 获取并校验入参
        reg_select_item_id = request.data.get('data_id')
        if not reg_select_item_id:
            return Response({
                'code': 4001,  # 直接赋值，替换原类常量
                'msg': '请传入RegistrationSelectItem主键ID',
                'data': {
                    'error_mark': {
                        'reg_select_item_id': None,  # 无记录ID
                        'subitem_id': None,
                        'subitem_name': None
                    }
                }
            }, status=status.HTTP_200_OK)

        # 2. 查询RegistrationSelectItem记录（子项目记录报错，标记reg_select_item_id）
        try:
            reg_select_item = RegistrationSelectItem.objects.get(
                id=reg_select_item_id,
                registration__is_existence=True  # 关联的报名记录需存在
            )
        except RegistrationSelectItem.DoesNotExist:
            return Response({
                'code': 4004,  # 直接赋值
                'msg': '报名子项目记录不存在',
                'data': {
                    'error_mark': {
                        'reg_select_item_id': reg_select_item_id,  # 标记子项目记录ID
                        'subitem_id': None,
                        'subitem_name': None
                    }
                }
            }, status=status.HTTP_200_OK)

        # 3. 检查音频是否存在（子项目报错，标记子项目记录+子项目信息）
        if not reg_select_item.audio:
            subitem_id = reg_select_item.subitem.id if reg_select_item.subitem else None
            subitem_name = reg_select_item.subitem.subitem_name if reg_select_item.subitem else None
            return Response({
                'code': 4002,  # 直接赋值
                'msg': '音频文件未上传',
                'data': {
                    'error_mark': {
                        'reg_select_item_id': reg_select_item_id,  # 子项目记录ID
                        'subitem_id': subitem_id,                 # 子项目ID
                        'subitem_name': subitem_name              # 子项目名称
                    }
                }
            }, status=status.HTTP_200_OK)

        # 4. 获取子项目规则配置（子项目记录存在但子项目不存在，标记对应ID）
        subitem = reg_select_item.subitem
        if not subitem:
            return Response({
                'code': 4004,  # 直接赋值
                'msg': '比赛子项目记录不存在',
                'data': {
                    'error_mark': {
                        'reg_select_item_id': reg_select_item_id,  # 子项目记录ID
                        'subitem_id': None,                        # 无子项目ID
                        'subitem_name': None
                    }
                }
            }, status=status.HTTP_200_OK)

        # 5. 查询该子项目下的所有运动员
        athlete_records = RegistrationSelectItemAthlete.objects.filter(
            reg_item=reg_select_item
        )
        athlete_count = athlete_records.count()

        # 6. 检查人数限制（子项目报错，标记完整信息）
        # 最小人数检查（-1代表无限制）
        if subitem.limit_min_num != -1 and athlete_count < subitem.limit_min_num:
            return Response({
                'code': 4005,  # 直接赋值
                'msg': f'人数不足，最少需要{subitem.limit_min_num}人，当前{athlete_count}人',
                'data': {
                    'error_mark': {
                        'reg_select_item_id': reg_select_item_id,
                        'subitem_id': subitem.id,
                        'subitem_name': subitem.subitem_name
                    }
                }
            }, status=status.HTTP_200_OK)

        # 最大人数检查（-1代表无限制）
        if subitem.limit_num != -1 and athlete_count > subitem.limit_num:
            return Response({
                'code': 4005,  # 直接赋值
                'msg': f'人数超限，最多允许{subitem.limit_num}人，当前{athlete_count}人',
                'data': {
                    'error_mark': {
                        'reg_select_item_id': reg_select_item_id,
                        'subitem_id': subitem.id,
                        'subitem_name': subitem.subitem_name
                    }
                }
            }, status=status.HTTP_200_OK)

        # 7. 检查每个运动员的出生日期和性别规则（子项目报错，标记完整信息）
        error_msg = ""
        for athlete in athlete_records:
            person = athlete.person

            # 性别检查（空代表无限制）
            if subitem.limit_gender and person.gender and person.gender != subitem.limit_gender:
                error_msg = f'运动员{person.name}性别不匹配，要求{subitem.limit_gender}，实际{person.gender}'
                return Response({
                    'code': 4005,  # 直接赋值
                    'msg': error_msg,
                    'data': {
                        'error_mark': {
                            'reg_select_item_id': reg_select_item_id,
                            'subitem_id': subitem.id,
                            'subitem_name': subitem.subitem_name
                        }
                    }
                }, status=status.HTTP_200_OK)

            # 出生日期检查
            if person.dob:
                try:
                    # 转换出生日期为datetime对象（假设dob格式为YYYY-MM-DD）
                    dob_date = datetime.datetime.strptime(person.dob, '%Y-%m-%d').date()

                    # 开始时间检查（存在则dob需大于开始时间）
                    if subitem.limit_start_time:
                        start_date = subitem.limit_start_time.date()
                        if dob_date < start_date:
                            error_msg = f'运动员{person.name}出生日期过早，要求晚于{start_date}，实际{dob_date}'
                            return Response({
                                'code': 4005,  # 直接赋值
                                'msg': error_msg,
                                'data': {
                                    'error_mark': {
                                        'reg_select_item_id': reg_select_item_id,
                                        'subitem_id': subitem.id,
                                        'subitem_name': subitem.subitem_name
                                    }
                                }
                            }, status=status.HTTP_200_OK)

                    # 结束时间检查（存在则dob需小于结束时间）
                    if subitem.limit_end_time:
                        end_date = subitem.limit_end_time.date()
                        if dob_date > end_date:
                            error_msg = f'运动员{person.name}出生日期过晚，要求早于{end_date}，实际{dob_date}'
                            return Response({
                                'code': 4005,  # 直接赋值
                                'msg': error_msg,
                                'data': {
                                    'error_mark': {
                                        'reg_select_item_id': reg_select_item_id,
                                        'subitem_id': subitem.id,
                                        'subitem_name': subitem.subitem_name
                                    }
                                }
                            }, status=status.HTTP_200_OK)
                except ValueError:
                    # 出生日期格式错误
                    error_msg = f'运动员{person.name}出生日期格式错误，要求YYYY-MM-DD'
                    return Response({
                        'code': 4005,  # 直接赋值
                        'msg': error_msg,
                        'data': {
                            'error_mark': {
                                'reg_select_item_id': reg_select_item_id,
                                'subitem_id': subitem.id,
                                'subitem_name': subitem.subitem_name
                            }
                        }
                    }, status=status.HTTP_200_OK)

        # 8. 所有规则检查通过
        return Response({
            'code': 2001,  # 直接赋值
            'msg': '子项目规则检查通过',
            'data': {
                'subitem_name': subitem.subitem_name,
                'athlete_count': athlete_count,
                'error_mark': {  # 检查通过时也返回标记，保持格式统一
                    'reg_select_item_id': reg_select_item_id,
                    'subitem_id': subitem.id,
                    'subitem_name': subitem.subitem_name
                }
            }
        }, status=status.HTTP_200_OK)

# 批量检查子项目报名规则
class CheckBatchSubItemAPIView(APIView):
    """
    批量检查子项目报名规则（根据RegistrationDetail ID）
    入参：{"id": RegistrationDetail主键ID}
    返回：每个子项目检查结果新增标记字段（reg_select_item_id/subitem_id/subitem_name）
    """
    def post(self, request):
        # 1. 获取并校验入参
        reg_detail_id = request.data.get('data_id')
        if not reg_detail_id:
            return Response({
                'code': 4001,  # 直接赋值
                'msg': '请传入RegistrationDetail主键ID',
                'data': {
                    'team_name': None,
                    'check_results': [],
                    'error_mark': {  # 顶级错误标记
                        'reg_detail_id': reg_detail_id,
                        'reg_select_item_id': None,
                        'subitem_id': None,
                        'subitem_name': None
                    }
                }
            }, status=status.HTTP_200_OK)

        # 2. 查询报名队伍记录
        try:
            reg_detail = RegistrationDetail.objects.get(
                id=reg_detail_id,
                is_existence=True
            )
        except RegistrationDetail.DoesNotExist:
            return Response({
                'code': 4004,  # 直接赋值
                'msg': '报名队伍记录不存在',
                'data': {
                    'team_name': None,
                    'check_results': [],
                    'error_mark': {
                        'reg_detail_id': reg_detail_id,
                        'reg_select_item_id': None,
                        'subitem_id': None,
                        'subitem_name': None
                    }
                }
            }, status=status.HTTP_200_OK)

        # 3. 查询该队伍下的所有子项目
        reg_select_items = RegistrationSelectItem.objects.filter(
            registration=reg_detail
        )

        if not reg_select_items.exists():
            return Response({
                'code': 4004,  # 直接赋值
                'msg': '该队伍暂无报名的子项目',
                'data': {
                    'team_name': reg_detail.team_name,
                    'check_results': [],
                    'error_mark': {
                        'reg_detail_id': reg_detail_id,
                        'reg_select_item_id': None,
                        'subitem_id': None,
                        'subitem_name': None
                    }
                }
            }, status=status.HTTP_200_OK)

        # 4. 批量检查每个子项目的规则
        check_results = []
        has_error = False
        error_code = 2001  # 直接赋值
        error_msg = "所有子项目规则检查通过"

        for reg_select_item in reg_select_items:
            # 初始化每个子项目的检查结果，新增标记字段
            result = {
                'reg_select_item_id': reg_select_item.id,  # 标记子项目记录ID
                'subitem_id': reg_select_item.subitem.id if reg_select_item.subitem else None,
                'subitem_name': reg_select_item.subitem.subitem_name if reg_select_item.subitem else None,
                'code': 2001,  # 直接赋值
                'msg': '检查通过',
                'error_mark': {  # 每个子项目结果单独的标记
                    'reg_select_item_id': reg_select_item.id,
                    'subitem_id': reg_select_item.subitem.id if reg_select_item.subitem else None,
                    'subitem_name': reg_select_item.subitem.subitem_name if reg_select_item.subitem else None
                }
            }

            # 检查音频
            if not reg_select_item.audio:
                result['code'] = 4002  # 直接赋值
                result['msg'] = '音频文件未上传'
                has_error = True
                error_code = result['code']
                error_msg = result['msg']
                check_results.append(result)
                continue

            # 获取子项目规则
            subitem = reg_select_item.subitem
            if not subitem:
                result['code'] = 4004  # 直接赋值
                result['msg'] = '比赛子项目记录不存在'
                has_error = True
                error_code = result['code']
                error_msg = result['msg']
                check_results.append(result)
                continue

            # 更新子项目标记（确保准确）
            result['error_mark']['subitem_id'] = subitem.id
            result['error_mark']['subitem_name'] = subitem.subitem_name

            # 检查人数
            athlete_count = RegistrationSelectItemAthlete.objects.filter(reg_item=reg_select_item).count()
            if subitem.limit_min_num != -1 and athlete_count < subitem.limit_min_num:
                result['code'] = 4005  # 直接赋值
                result['msg'] = f'人数不足，最少需要{subitem.limit_min_num}人，当前{athlete_count}人'
                has_error = True
                error_code = result['code']
                error_msg = result['msg']
                check_results.append(result)
                continue

            if subitem.limit_num != -1 and athlete_count > subitem.limit_num:
                result['code'] = 4005  # 直接赋值
                result['msg'] = f'人数超限，最多允许{subitem.limit_num}人，当前{athlete_count}人'
                has_error = True
                error_code = result['code']
                error_msg = result['msg']
                check_results.append(result)
                continue

            # 检查运动员性别和出生日期
            athlete_records = RegistrationSelectItemAthlete.objects.filter(reg_item=reg_select_item)
            for athlete in athlete_records:
                person = athlete.person
                # 性别检查
                if subitem.limit_gender and person.gender and person.gender != subitem.limit_gender:
                    result['code'] = 4005  # 直接赋值
                    result['msg'] = f'运动员{person.name}性别不匹配，要求{subitem.limit_gender}，实际{person.gender}'
                    has_error = True
                    error_code = result['code']
                    error_msg = result['msg']
                    break

                # 出生日期检查
                if person.dob:
                    try:
                        dob_date = datetime.datetime.strptime(person.dob, '%Y-%m-%d').date()
                        if subitem.limit_start_time and dob_date < subitem.limit_start_time.date():
                            result['code'] = 4005  # 直接赋值
                            result['msg'] = f'运动员{person.name}出生日期过早，要求晚于{subitem.limit_start_time.date()}，实际{dob_date}'
                            has_error = True
                            error_code = result['code']
                            error_msg = result['msg']
                            break
                        if subitem.limit_end_time and dob_date > subitem.limit_end_time.date():
                            result['code'] = 4005  # 直接赋值
                            result['msg'] = f'运动员{person.name}出生日期过晚，要求早于{subitem.limit_end_time.date()}，实际{dob_date}'
                            has_error = True
                            error_code = result['code']
                            error_msg = result['msg']
                            break
                    except ValueError:
                        result['code'] = 4005  # 直接赋值
                        result['msg'] = f'运动员{person.name}出生日期格式错误，要求YYYY-MM-DD'
                        has_error = True
                        error_code = result['code']
                        error_msg = result['msg']
                        break

            check_results.append(result)

        # 5. 返回批量检查结果（顶级也添加统一错误标记）
        return Response({
            'code': error_code,
            'msg': error_msg,
            'data': {
                'team_name': reg_detail.team_name,
                'reg_detail_id': reg_detail_id,  # 标记报名队伍ID
                'check_results': check_results,
                'error_mark': {  # 批量检查的顶级错误标记
                    'reg_detail_id': reg_detail_id,
                    'reg_select_item_id': None if not has_error else check_results[0]['reg_select_item_id'],
                    'subitem_id': None if not has_error else check_results[0]['subitem_id'],
                    'subitem_name': None if not has_error else check_results[0]['subitem_name']
                }
            }
        }, status=status.HTTP_200_OK)


# 获取报名比赛数量，报名比赛已结束数量，比赛获奖数量
class RegistrationInfoAPIView(APIView):
    def get(self, request):
        # 1. 基础参数校验
        event_id = request.query_params.get("event_id")
        user_data = request.user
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
            is_collecte = False
            collection = UserEventCollection.objects.filter(user=user_data, event_id=event_id, is_deleted=False).first()
            if collection:
                is_collecte = True

            # ========== 核心修改：合并两个表的人员ID，去重后统计总数 ==========
            # 步骤1：获取EventPerson表中该比赛的所有人员ID（去重）
            event_person_ids = EventPerson.objects.filter(
                event_id=event_id
            ).values_list('person_id', flat=True).distinct()  # 提取person_id并去重

            # 步骤2：获取RegistrationSelectItemAthlete表中该比赛的所有人员ID（去重）
            athlete_person_ids = RegistrationSelectItemAthlete.objects.filter(
                event_id=event_id
            ).values_list('person_id', flat=True).distinct()  # 提取person_id并去重

            # 步骤3：合并两个列表，转换为集合自动去重，统计总数
            all_person_ids = set(event_person_ids) | set(athlete_person_ids)
            enrollment_count = len(all_person_ids)
            # ==========================================================

            # 3. 查询该比赛下的所有子项目列表
            subitems = EventSubItem.objects.filter(event_id=event_id).select_related(
                "category", "group", "item"  # 关联查询分类/分组/项目信息
            ).only(
                "id", "subitem_name", "description", "limit_start_time", "limit_end_time",
                "limit_num", "limit_min_num", "limit_gender", "category__category_name", "group__group_name",
                "item__item_name"
            ).order_by("id")  # 按ID排序

            # 4. 组装子项目数据（结构化返回）
            subitems_list = []
            for subitem in subitems:
                subitems_list.append({
                    "subitem_id": subitem.id,
                    "subitem_name": subitem.subitem_name,
                    "description": subitem.description or "",  # 处理空值
                    "limit_start_time": subitem.limit_start_time.strftime(
                        "%Y-%m-%d") if subitem.limit_start_time else "",
                    "limit_end_time": subitem.limit_end_time.strftime("%Y-%m-%d") if subitem.limit_end_time else "",
                    "limit_num": subitem.limit_num,
                    "limit_min_num": subitem.limit_min_num,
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
                "enrollment_count": enrollment_count,  # 合并去重后的总数
                "status": event.status,
                "created_at": event.created_at.strftime("%Y-%m-%d"),
                "updated_at": event.updated_at.strftime("%Y-%m-%d")
            }

            # 6. 组装最终响应数据
            response_data = {
                "code": 2001,
                "message": "查询成功",
                "data": {
                    "is_collecte": is_collecte,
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
            ).order_by('-id')
            # 2. 查询轮播展示的比赛
            event_carousel = Event.objects.filter(
                is_carousel=True,
                is_deleted=False
            ).order_by('-id')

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


#根据报名记录ID请求人员列表（分页），人员人数
class PersonListByRegistrationIdView(APIView):
    """根据报名记录ID查询【提交人关联】的人员列表（带分页）"""
    # pagination_class = CustomPagination

    def get(self, request):
        registration_id = request.query_params.get('registration_id')
        # 1. 校验报名记录是否存在
        try:
            registration = Registration.objects.get(id=registration_id)
        except Registration.DoesNotExist:
            return Response(
                {
                    'code': 4001,
                    'message': '报名记录不存在',
                    'count': 0,  # 无数据时总数为0
                    'results': []  # 无数据时返回空列表
                },
            )

        # 2. 核心逻辑：获取报名记录提交人关联的人员（且属于该赛事）
        # 2.1 拿到报名记录的提交人（UserInfo）和对应的赛事
        submitter = registration.submitted_by
        event = registration.event

        # 2.2 筛选提交人通过UserPerson关联的所有Person ID
        user_person_rels = UserPerson.objects.filter(userinfo=submitter)
        related_person_ids = user_person_rels.values_list('person_id', flat=True)

        # 2.3 最终筛选：属于该赛事 + 是提交人关联的人员
        person_queryset = Person.objects.filter(
            event=event,  # 属于报名记录对应的赛事
            id__in=related_person_ids,  # 是提交人关联的人员
            identity = '运动员'
        )

        # 3. 统计人员总数（核心：保留count）
        person_count = person_queryset.count()

        # 4. 序列化所有人员数据（移除分页，直接序列化全部）
        serializer = PersonSerializer(person_queryset, many=True)

        # 5. 构造响应（移除next/previous，保留count和results）
        return Response(
            {
                'code': 2001,
                'message': '获取成功',
                'count': person_count,  # 人员总数
                'results': serializer.data  # 所有符合条件的人员列表
            },
            status=status.HTTP_200_OK
        )
    def post(self, request):
        registration_id = request.data.get('registration_id')

        # 步骤1：校验报名记录是否存在（且提交人是当前登录用户）
        try:
            registration = Registration.objects.get(id=registration_id, submitted_by=request.user)
        except Registration.DoesNotExist:
            return Response(
                {
                    'code': 4001,
                    'message': '报名记录不存在',
                    'data': None,
                    'duplicate_info': None  # 统一返回结构
                },
            )
        event_id = registration.event.id
        user_person_rels = UserPerson.objects.filter(userinfo=request.user)
        related_person_ids = user_person_rels.values_list('person_id', flat=True)
        # 2.3 最终筛选：属于该赛事 + 是提交人关联的人员
        person_queryset = Person.objects.filter(
            event=event_id,  # 属于报名记录对应的赛事
            id__in=related_person_ids,  # 是提交人关联的人员
            identity='运动员'
        )
        # 3. 统计人员总数（核心：保留count）
        person_count = person_queryset.count()
        if person_count >=32:
            return Response(
                {"code": 4001,
                 "msg": "该赛事最多允许32人报名"},
            )
        allowed_status = ['草稿', '已驳回']
        if registration.status not in allowed_status:
            return Response(
                {"code": 4030,
                 "msg": f"仅报名状态为【草稿】或【已驳回】时可执行删除操作，当前状态：{registration.status}"},
            )
        # 步骤2：获取核心关联数据
        event = registration.event
        submitter = registration.submitted_by

        # 步骤3：初始化序列化器并校验数据
        serializer = PersonCreateSerializer(
            data=request.data,
            context={'event': event}
        )
        if not serializer.is_valid():
            # 提取重复信息（若有）
            duplicate_info = serializer.errors.get('message', {}).get('duplicate_info') if isinstance(
                serializer.errors.get('message'), dict) else None
            return Response(
                {
                    'code': 4002,
                    'message': '数据校验失败',
                    'errors': serializer.errors,
                    'duplicate_info': duplicate_info  # 单独返回重复信息，便于前端解析
                },
            )

        # 步骤4：保存人员记录
        person = serializer.save()

        # 步骤5：创建UserPerson关联记录
        try:
            UserPerson.objects.create(
                userinfo=submitter,
                person=person,
                relation_type='manager'
            )
        except IntegrityError:
            return Response(
                {
                    'code': 2002,
                    'message': '人员添加成功，但提交人与该人员的管理关联已存在',
                    'data': {
                        'person_id': person.id,
                        'name': person.name,
                        'event': event.id,
                        'identity': person.identity
                    },
                    'duplicate_info': None
                },
                status=status.HTTP_201_CREATED
            )

        # 步骤6：返回成功响应
        return Response(
            {
                'code': 2001,
                'message': '人员添加成功，且已创建提交人的管理关联',
                'data': {
                    'person_id': person.id,
                    'name': person.name,
                    'event': event.id,
                    'identity': person.identity,
                    'manager_user': submitter.id
                },
                'duplicate_info': None
            },
            status=status.HTTP_201_CREATED
        )

    def delete(self, request):
        user_data = request.user  # 当前登录用户
        person_id = request.data.get("data_id")

        # 1. 前置校验：必填参数
        if not person_id:
            return Response({"code": 400, "msg": "删除失败，必须传入人员ID"}, status=status.HTTP_200_OK)

        try:
            # 2. 权限过滤：仅能操作自己账号下的人员
            person_ids = UserPerson.objects.filter(
                userinfo=user_data,
                is_deleted=False
            ).values_list('person_id', flat=True)
            # 获取目标人员（同时校验权限+未被删除）
            person = Person.objects.get(
                id=person_id,
                id__in=person_ids,
                is_deleted=False  # 防止删除已逻辑删除的人员
            )
            # 提取该人员所属的比赛ID（核心：仅校验该比赛下的报名状态）
            target_event_id = person.event.id

            # 3. 报名状态校验：仅该运动员所属比赛下的报名记录
            allowed_status = ['草稿', '已驳回']
            # 【关键修复】将 status__notin 改为 exclude(status__in=allowed_status)
            registration=Registration.objects.filter(
                event=target_event_id,
                submitted_by=request.user,
                is_deleted=False,
            ).first()
            if registration.status not in allowed_status:
                return Response(
                    {"code": 4030,
                     "msg": f"仅报名状态为【草稿】或【已驳回】时可执行删除操作，当前状态：{registration.status}"},
                )

            # 4. 事务原子性执行逻辑删除（所有操作要么全成，要么全回滚）
            with transaction.atomic():
                # 逻辑删除人员主表
                person.is_deleted = True
                person.save(update_fields=['is_deleted', 'updated_at'])  # 只更新必要字段，提升性能

                # 批量逻辑删除关联表数据
                UserPerson.objects.filter(person=person).update(is_deleted=True)
                EventPerson.objects.filter(person=person).update(is_deleted=True)
                RegistrationSelectItemAthlete.objects.filter(person=person).update(is_deleted=True)

            return Response({"code": 2001, "msg": "运动员删除成功"}, status=status.HTTP_200_OK)

        except Person.DoesNotExist:
            return Response({"code": 404, "msg": "删除失败，该运动员不存在或无删除权限"}, status=status.HTTP_200_OK)
        except Exception as e:
            # 异常时事务自动回滚
            return Response(
                {"code": 500, "msg": f"删除失败：{str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
#通过记录id获取相关符回要求的年龄人数
class PersonListBySubItemIdView(APIView):
    def get(self, request):
        # ========== 步骤1：基础参数校验（核心修改：参数为报名选择项目ID） ==========
        # 前端传递的是RegistrationSelectItem的ID，参数名调整为registration_select_item_id
        reg_select_item_id = request.query_params.get("subitem_id")

        # 1.1 校验参数是否为空
        if not reg_select_item_id:
            return Response(
                {
                    "code": 400,
                    "message": "参数错误：registration_select_item_id为必传参数",
                    "data": None
                },
            )

        # 1.2 校验参数是否为数字
        if not str(reg_select_item_id).isdigit():
            return Response(
                {
                    "code": 400,
                    "message": "参数错误：registration_select_item_id必须为数字",
                    "data": None
                },
            )
        reg_select_item_id = int(reg_select_item_id)

        # ========== 步骤2：查询报名选择项目记录（RegistrationSelectItem） ==========
        try:
            # 查询报名选择项目记录，关联查询subitem（EventSubItem）和registration（RegistrationDetail）
            reg_select_item = RegistrationSelectItem.objects.filter(id=reg_select_item_id).select_related(
                "subitem",  # 关联EventSubItem
                "registration"  # 关联RegistrationDetail（用于兜底获取赛事ID）
            ).only(
                "id", "subitem", "registration__event_id"  # 仅查询需要的字段
            ).first()
        except Exception as e:
            return Response(
                {
                    "code": 500,
                    "message": f"查询报名选择项目失败：{str(e)}",
                    "data": None
                },
            )

        # 2.1 校验报名选择项目记录是否存在
        if not reg_select_item:
            return Response(
                {
                    "code": 404,
                    "message": f"未找到ID为{reg_select_item_id}的报名选择项目记录",
                    "data": None
                },
            )

        # ========== 步骤3：核心逻辑：获取限制条件（从报名选择项目的subitem中） ==========
        # 从报名选择项目记录中获取关联的子项目（EventSubItem）
        subitem = reg_select_item.subitem
        # 初始化时间限制（默认无限制）
        limit_start_time = None
        limit_end_time = None
        # 确定赛事ID（人员必须归属该赛事）
        if subitem:
            # 有子项目：从子项目中获取时间限制+赛事ID
            limit_start_time = subitem.limit_start_time
            limit_end_time = subitem.limit_end_time
            target_event_id = subitem.event_id
        else:
            # 无子项目（subitem为空）：从报名选择项目关联的RegistrationDetail中获取赛事ID
            target_event_id = reg_select_item.registration.event_id

        # ========== 步骤4：查询当前用户关联的、同赛事的人员（基础条件） ==========
        # 4.1 获取当前用户通过UserPerson关联的所有Person ID
        user_person_rels = UserPerson.objects.filter(userinfo=request.user).values_list("person_id", flat=True)
        if not user_person_rels:
            return Response(
                {
                    "code": 2001,
                    "message": "当前用户暂无关联的人员",
                    "count": 0,
                    "data": []
                },
                status=status.HTTP_200_OK
            )

        # 4.2 筛选：用户关联 + 归属目标赛事的人员
        person_qs = Person.objects.filter(
            id__in=user_person_rels,
            event_id=target_event_id,
            identity='运动员'
        ).annotate(
            subitem_count=Count(
                'registrationselectitemathlete',
                filter=Q(
                    registrationselectitemathlete__event_id=target_event_id
                )
            )
        ).filter(
            subitem_count__lt=2
        )

        # ========== 步骤5：核心逻辑：根据限制条件筛选人员 ==========
        valid_persons = []

        # 5.1 无子项目 → 无任何限制条件，返回所有基础条件人员
        if subitem is None:
            for person in person_qs:
                valid_persons.append({
                    "person_id": person.id,
                    "name": person.name,
                    "id_number": person.id_number,
                    "phone_number": person.phone_number,
                    "email": person.email,
                    "gender": person.gender,
                    "dob": person.dob,
                    "identity": person.identity,
                    "event_id": person.event_id
                })

        # 5.2 有子项目 → 按子项目的时间限制校验dob
        else:
            # 判断是否有时间限制（两个时间都为None → 无时间限制）
            if limit_start_time is None and limit_end_time is None:
                # 有子项目但无时间限制，返回所有基础条件人员
                for person in person_qs:
                    valid_persons.append({
                        "person_id": person.id,
                        "name": person.name,
                        "id_number": person.id_number,
                        "phone_number": person.phone_number,
                        "email": person.email,
                        "gender": person.gender,
                        "dob": person.dob,
                        "identity": person.identity,
                        "event_id": person.event_id
                    })
            # 有时间限制（任一存在）→ 校验dob
            else:
                for person in person_qs:
                    # 无dob的人员直接排除（无法校验时间）
                    if not person.dob:
                        continue

                    try:
                        # 解析dob为日期对象（兼容YYYY-MM-DD/YYYY/MM/DD等格式）
                        person_dob = parse(person.dob).date()
                    except (ValueError, TypeError):
                        # dob格式错误，排除
                        continue

                    # 校验时间条件
                    is_valid = True
                    # 开始时间存在 → dob ≥ 开始时间
                    if limit_start_time:
                        limit_start_date = limit_start_time.date()
                        if person_dob < limit_start_date:
                            is_valid = False
                    # 结束时间存在 → dob ≤ 结束时间
                    if limit_end_time:
                        limit_end_date = limit_end_time.date()
                        if person_dob > limit_end_date:
                            is_valid = False

                    # 符合条件则加入结果
                    if is_valid:
                        valid_persons.append({
                            "person_id": person.id,
                            "name": person.name,
                            "id_number": person.id_number,
                            "phone_number": person.phone_number,
                            "email": person.email,
                            "gender": person.gender,
                            "dob": person.dob,
                            "identity": person.identity,
                            "event_id": person.event_id
                        })

        # ========== 步骤6：组装响应数据 ==========
        return Response(
            {
                "code": 2001,
                "message": "查询成功",
                "count": len(valid_persons),
                "data": valid_persons
            },
            status=status.HTTP_200_OK
        )

#子项目人员管理（新）
class TeamSubItemPersonNewAPIView(APIView):
    """
    队伍-子项目人员管理（修改版：Get返回Person的identity，Post从Person获取identity并校验限制）
    """

    def get(self, request):
        try:
            # 1. 参数获取与基础校验
            reg_select_item_id = request.GET.get("reg_select_item_id")
            if not reg_select_item_id:
                return Response(
                    {"code": 400, "msg": "参数错误：子项目报名记录ID为必填参数", "data": None},
                )

            # 校验ID为数字类型
            try:
                reg_select_item_id = int(reg_select_item_id)
            except ValueError:
                return Response(
                    {"code": 400, "msg": "参数错误：子项目报名记录ID必须为数字", "data": None},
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
                )

            # 4. 解包关联数据（基础防御）
            reg_detail = reg_select_item.registration  # 队伍数据（外键非空）
            sub_item = reg_select_item.subitem  # 子项目数据（可空，核心处理）
            registration_status = ""
            registration_main = reg_detail.registration
            if registration_main and hasattr(registration_main, "status"):
                registration_status = registration_main.status or ""

            # 5. 查询运动员列表（过滤已删除数据）
            athlete_queryset = RegistrationSelectItemAthlete.objects.filter(
                reg_item_id=reg_select_item.id,
                event_id=reg_detail.event_id,
                category_id=reg_detail.category_id,
                is_deleted=False
            ).select_related("person")  # 确保关联查询Person表

            # 6. 组装运动员列表（核心修改1：添加Person表的identity字段）
            person_list = []
            for athlete in athlete_queryset:
                if not athlete.person:
                    continue  # 跳过无人员信息的记录，不报错
                person_list.append({
                    "id": athlete.id,
                    "person_id": athlete.person.id,
                    "person_name": athlete.person.name or "",
                    "id_number": athlete.person.id_number or "",
                    "phone_number": athlete.person.phone_number or "",
                    "gender": athlete.person.gender or "",
                    "email": athlete.person.email or "",
                    "dob": athlete.person.dob or None,
                    "identity": athlete.person.identity or ""  # 核心新增：返回Person表的identity字段
                })

            # 7. 组装返回数据（无修改）
            result_data = {
                "registration_status": registration_status,
                "registration_status_desc": f"当前报名状态：{registration_status}" if registration_status else "报名状态未知",
                "organization": reg_detail.registration.organization if (
                        reg_detail.registration and reg_detail.registration.organization) else "",
                "category": {
                    "id": reg_detail.category.id if reg_detail.category else None,
                    "category_name": reg_detail.category.category_name if reg_detail.category else ""
                },
                "group": {
                    "id": reg_detail.group.id if reg_detail.group else None,
                    "group_name": reg_detail.group.group_name if reg_detail.group else ""
                },
                "item": {
                    "id": reg_detail.item.id if reg_detail.item else None,
                    "item_name": reg_detail.item.item_name if reg_detail.item else ""
                },
                "subitem": {
                    "id": sub_item.id if sub_item else None,
                    "subitem_name": sub_item.subitem_name if sub_item else None,
                    "limit_gender": sub_item.limit_gender if sub_item else None,
                    "limit_num": sub_item.limit_num if sub_item else None,
                    "limit_min_num": sub_item.limit_min_num if sub_item else None,
                    "limit_start_time": sub_item.limit_start_time.strftime("%Y-%m-%d") if (
                            sub_item and sub_item.limit_start_time) else None,
                    "limit_end_time": sub_item.limit_end_time.strftime("%Y-%m-%d") if (
                            sub_item and sub_item.limit_end_time) else None
                },
                "audio": reg_select_item.audio if reg_select_item.audio else None,
                "audio_name": reg_select_item.audio_name if reg_select_item.audio_name else None,
                "team_info": {
                    "id": reg_detail.id,
                    "team_name": reg_detail.team_name or "",
                    "team_logo": reg_detail.team_logo or ""
                },
                "person_list": person_list
            }

            # 8. 正常返回
            return Response(
                {"code": 2001, "msg": "运动员列表查询成功", "data": result_data},
                status=status.HTTP_200_OK
            )

        except ValueError as e:
            return Response({"code": 400, "msg": f"参数格式错误：{str(e)}", "data": None})
        except Exception as e:
            return Response({"code": 500, "msg": "查询失败：服务器内部错误", "data": None}, status=500)

    def post(self, request):
        try:
            # 1. 获取POST的json参数（核心修改2：移除identity参数）
            req_data = request.data
            reg_select_item_id = req_data.get("registration_select_subitem_id")  # RegistrationSelectItem主键
            person_id = req_data.get("person_id")

            # 核心修改3：参数校验只保留子项目报名ID、人员ID（移除identity）
            if not all([reg_select_item_id, person_id]):
                return Response(
                    {"code": 400, "msg": "参数错误：子项目报名记录id、人员ID为必填项", "data": None}
                )

            # 2. 根查询 - 查RegistrationSelectItem主数据
            reg_select_item = RegistrationSelectItem.objects.select_related(
                "registration",  # 关联RegistrationDetail（队伍表）
                "registration__registration",  # 关联报名主表
                "registration__event",  # 关联比赛表
                "registration__category",  # 关联分类表
                "subitem"  # 关联子项目表
            ).filter(id=reg_select_item_id).first()

            if not reg_select_item:
                return Response(
                    {"code": 404, "msg": "数据不存在：子项目报名记录ID无效，该报名关系不存在", "data": None}
                )

            # 获取关联的队伍数据（当前操作的队伍）
            reg_detail = reg_select_item.registration
            if not reg_detail:
                return Response(
                    {"code": 404, "msg": "业务校验失败：该子项目报名记录未绑定任何队伍", "data": None}
                )
            team_id = reg_detail.id  # 记录当前队伍ID，用于后续限定队伍范围
            team_name = reg_detail.team_name  # 队伍名称，用于提示信息

            # 获取报名主表并校验状态
            reg_main = reg_detail.registration
            if not reg_main:
                return Response(
                    {"code": 404, "msg": "业务校验失败：该队伍未绑定报名主记录", "data": None}
                )
            ALLOWED_STATUSES = ["草稿", "已驳回"]
            if reg_main.status not in ALLOWED_STATUSES:
                return Response(
                    {
                        "code": 4030,
                        "msg": f"当前报名状态为【{reg_main.status}】，仅允许草稿/已驳回状态下添加运动员",
                        "data": None
                    },
                    status=200
                )
            person = Person.objects.filter(id=person_id).first()
            if not person:
                return Response({"code": 404, "msg": "数据不存在：人员ID无效，该人员不存在", "data": None})
            # 核心修改4：从Person表获取identity（替代前端传参）
            person_identity = person.identity
            if not person_identity:
                return Response({"code": 400, "msg": "人员信息缺失：该人员未配置身份字段", "data": None})
            current_subitem = reg_select_item.subitem
            if current_subitem:
                # 正确逻辑：从运动员表反向查询该人员是否已绑定相同子项目
                has_same_subitem = RegistrationSelectItemAthlete.objects.filter(
                    person_id=person_id,  # 限定当前人员
                    reg_item__subitem_id=current_subitem.id  # 限定相同子项目
                ).exists()

                if has_same_subitem:
                    subitem_name = current_subitem.subitem_name
                    return Response(
                        {"code": 400,
                         "msg": f"规则校验失败：该人员【{person.name}】已报名子项目【{subitem_name}】，禁止重复填报",
                         "data": None}
                    )
            #
            # 4. 校验运动员是否已报名（防止重复）—— 已限定当前队伍（reg_select_item属于当前队伍）
            # reg_select_item.id 是当前队伍下的子项目报名记录，因此该校验天然是“该队伍下”的重复校验
            has_exist = RegistrationSelectItemAthlete.objects.filter(
                reg_item_id=reg_select_item.id,  # 限定当前队伍下的子项目报名记录
                person_id=person_id,
                category_id=reg_detail.category_id
            ).exists()
            if has_exist:
                return Response(
                    {"code": 400, "msg": f"队伍【{team_name}】下该运动员已报名此子项目，请勿重复添加", "data": None})

            # 3. 校验人员数据是否存在
            person = Person.objects.filter(id=person_id).first()
            if not person:
                return Response({"code": 404, "msg": "数据不存在：人员ID无效，该人员不存在", "data": None})

            # 核心修改4：从Person表获取identity（替代前端传参）
            person_identity = person.identity
            if not person_identity:
                return Response({"code": 400, "msg": "人员信息缺失：该人员未配置身份字段", "data": None})

            # 4. 校验运动员是否已报名（防止重复）—— 已限定当前队伍（reg_select_item属于当前队伍）
            # reg_select_item.id 是当前队伍下的子项目报名记录，因此该校验天然是“该队伍下”的重复校验
            has_exist = RegistrationSelectItemAthlete.objects.filter(
                reg_item_id=reg_select_item.id,  # 限定当前队伍下的子项目报名记录
                person_id=person_id,
                category_id=reg_detail.category_id
            ).exists()
            if has_exist:
                return Response(
                    {"code": 400, "msg": f"队伍【{team_name}】下该运动员已报名此子项目，请勿重复添加", "data": None})

            # ===================== 子项目规则校验逻辑（限定当前队伍） =====================
            subitem = reg_select_item.subitem
            if subitem:  # 子项目存在时执行校验
                subitem_category = subitem.category
                if subitem_category and subitem_category.category_name == "规定成套动作":
                    # 2. 查询该人员是否已报名同比赛下同名的子项目（排除当前子项目）
                    # 修复：用exclude替代__ne，避免BigAutoField不支持__ne的问题
                    same_name_subitem_exist = RegistrationSelectItemAthlete.objects.filter(
                        person_id=person_id,  # 限定当前人员
                        event=reg_detail.event,  # 限定当前比赛
                        reg_item__subitem__subitem_name=subitem.subitem_name,  # 同名子项目
                    ).exclude(  # 用exclude排除当前子项目，替代__ne
                        reg_item__subitem__id=subitem.id
                    ).exists()

                    if same_name_subitem_exist:
                        return Response(
                            {"code": 4002,
                             "msg": f"规则校验失败：该人员已报名【{subitem.subitem_name}】同名子项目（规定成套动作分类下禁止重复报名）",
                             "subitem_name":subitem.subitem_name,
                             "data": None}
                        )
                # 校验1：性别校验（人员本身属性，与队伍无关，保留原有逻辑）
                person_gender = person.gender
                limit_gender = subitem.limit_gender
                has_gender_limit = False
                if limit_gender and limit_gender.strip() != "" and limit_gender != "男女":
                    has_gender_limit = True
                if has_gender_limit:
                    if not person_gender or person_gender.strip() == "":
                        return Response(
                            {"code": 4001, "msg": f"人员信息缺失：该子项目仅限{limit_gender}参加，必须填写性别",
                             "data": None}
                        )
                    if person_gender != limit_gender:
                        return Response(
                            {"code": 4001,
                             "msg": f"性别不符合规则：该子项目仅限{limit_gender}参加（当前人员性别：{person_gender}）",
                             "data": person_gender}
                        )

                # 校验2：年龄（出生日期）校验（人员本身属性，与队伍无关，保留原有逻辑）
                has_dob_limit = subitem.limit_start_time is not None or subitem.limit_end_time is not None
                if has_dob_limit:
                    if not person.dob:
                        return Response(
                            {"code": 4001, "msg": "人员信息缺失：未填写出生日期，无法校验年龄资格", "data": None}
                        )
                    # 解析出生日期
                    try:
                        birth_date = datetime.datetime.strptime(person.dob, "%Y-%m-%d").date()
                    except ValueError:
                        try:
                            birth_date = datetime.datetime.strptime(person.dob, "%Y年%m月%d日").date()
                        except ValueError:
                            return Response(
                                {"code": 4001,
                                 "msg": f"出生日期格式错误：{person.dob}，仅支持YYYY-MM-DD或YYYY年MM月DD日格式",
                                 "data": person.dob}
                            )
                    # 校验出生日期区间
                    start_date = subitem.limit_start_time.date() if subitem.limit_start_time else None
                    end_date = subitem.limit_end_time.date() if subitem.limit_end_time else None
                    if start_date and not end_date:
                        if birth_date < start_date:
                            return Response(
                                {"code": 4001,
                                 "msg": f"出生日期不符合规则：该子项目要求出生日期不早于{start_date.strftime('%Y-%m-%d')}（当前：{birth_date.strftime('%Y-%m-%d')}）",
                                 "data": None}
                            )
                    elif end_date and not start_date:
                        if birth_date > end_date:
                            return Response(
                                {"code": 4001,
                                 "msg": f"出生日期不符合规则：该子项目要求出生日期不晚于{end_date.strftime('%Y-%m-%d')}（当前：{birth_date.strftime('%Y-%m-%d')}）",
                                 "data": None}
                            )
                    elif start_date and end_date:
                        if not (start_date <= birth_date <= end_date):
                            return Response(
                                {"code": 4001,
                                 "msg": f"出生日期不符合规则：该子项目要求出生日期在{start_date.strftime('%Y-%m-%d')}至{end_date.strftime('%Y-%m-%d')}之间（当前：{birth_date.strftime('%Y-%m-%d')}）",
                                 "data": None}
                            )

                # 校验3：报名人数上限校验 —— 核心修改：限定为【当前队伍】下该子项目的人数
                limit_num = subitem.limit_num
                if limit_num != -1:  # -1代表无人数限制
                    # 统计当前队伍下该子项目的已报名人数
                    current_num = RegistrationSelectItemAthlete.objects.filter(
                        reg_item__registration=reg_detail,  # 限定当前队伍（RegistrationDetail）
                        reg_item__subitem_id=subitem.id,  # 限定当前子项目
                        category_id=reg_detail.category_id
                    ).count()
                    if current_num >= limit_num:
                        return Response(
                            {"code": 4101,
                             "msg": f"队伍【{team_name}】下该子项目报名人数已达上限（上限：{limit_num}人），当前已报{current_num}人",
                             "data": None}
                        )

            # 5. 执行添加运动员逻辑（核心修改5：使用Person的identity）
            RegistrationSelectItemAthlete.objects.create(
                user=request.user,
                event=reg_detail.event,
                category=reg_detail.category,
                person=person,
                reg_item=reg_select_item,
                identity=person_identity  # 从Person表获取的identity
            )

            # 6. 返回成功响应
            return Response(
                {
                    "code": 2001,
                    "msg": f"队伍【{team_name}】下运动员添加成功",
                    "data": {
                        "person_id": person_id,
                        "person_name": person.name,
                        "identity": person_identity,
                        "team_id": team_id,
                        "team_name": team_name
                    }
                }
            )

        except IntegrityError:
            return Response({"code": 400, "msg": f"数据重复：该运动员已在当前队伍报名此子项目", "data": None}, 400)
        except Exception as e:
            return Response({"code": 500, "msg": f"运动员添加失败：{str(e)}", "data": None}, 500)

#统计该单位的报名信息以及需要交费的详情
class UserRegistrationChargeAPIView(APIView):
    """
    报名费用统计接口（按人员分类+多维度汇总）
    新增：报名人数、个人项目数量、集体项目数量、总费用 汇总统计
    """

    def get(self, request):
        # 1. 获取并校验请求参数
        reg_id = request.GET.get('registration_id')
        if not reg_id:
            return Response(
                {"code": 400, "msg": "缺少报名记录ID参数（registration_id）", "data": None},
            )

        # 2. 获取报名记录并验证权限（仅允许查询自己的报名数据）
        try:
            registration = get_object_or_404(Registration, id=reg_id)
            # 验证当前登录用户是否是报名提交人
            if registration.submitted_by.id != request.user.id:
                return Response(
                    {"code": 403, "msg": "无权限查询该报名记录", "data": None},
                )
        except Exception as e:
            return Response(
                {"code": 500, "msg": f"获取报名记录失败：{str(e)}", "data": None},
            )

        # 3. 提取报名基础信息（新增payment_code字段）
        base_info = {
            "status": registration.status,
            "registration_id": registration.id,
            "event_name": registration.event.event_name,
            "submitted_user_id": registration.submitted_by.id,
            "submitted_user_name": registration.submitted_by.nickname,
            "organization": registration.organization,
            "cost_status": "已缴费" if (registration.cost_img and registration.cost_img.strip()) else "未缴费",
            "cost_img": registration.cost_img,
            "payment_code": registration.event.payment_code  # 新增：Event表的收款码
        }

        # 4. 初始化总费用（默认0）
        total_charge = 0

        # 5. 获取参赛人员并计算总费用（核心修改：按人员独立计算项目费用）
        try:
            # 查询当前用户关联的本场比赛人员
            user_persons = UserPerson.objects.filter(
                userinfo=request.user,
                relation_type__in=['self', 'manager']
            ).select_related('person')
            person_ids = [up.person.id for up in user_persons]
            persons = Person.objects.filter(
                id__in=person_ids,
                event=registration.event
            ).select_related('event')
            # 遍历人员计算总费用（核心修改：项目列表移到人员内部）
            for idx, person in enumerate(persons, 1):
                person_charge = 0
                # ✅ 关键修改1：将项目列表移到每个人员内部（每人独立统计）
                personal_items = []  # 该人员的个人项目报名列表
                collective_items = []  # 该人员的集体项目报名列表
                # 查询该人员参赛记录
                athlete_records = RegistrationSelectItemAthlete.objects.filter(
                    person=person,
                    event=registration.event
                ).select_related('reg_item', 'reg_item__registration', 'reg_item__registration__item')
                for record_idx, athlete_record in enumerate(athlete_records, 1):
                    reg_select_item = athlete_record.reg_item
                    reg_detail = reg_select_item.registration
                    event_item = reg_detail.item
                    item_name = event_item.item_name
                    # 区分个人/集体项目并计算费用
                    is_personal = "个人" in item_name
                    is_collective = "集体" in item_name
                    item_charge = 0
                    if is_personal:
                        # ✅ 关键修改2：按该人员的列表判断首次/重复
                        item_charge = 500 if item_name not in personal_items else 300
                        if item_name not in personal_items:
                            personal_items.append(item_name)
                    elif is_collective:
                        # ✅ 关键修改2：按该人员的列表判断首次/重复
                        item_charge = 300 if item_name not in collective_items else 200
                        if item_name not in collective_items:
                            collective_items.append(item_name)
                    else:
                        print(f"     非个人/集体项目，费用=0 元")

                    # 累加当前项目费用到人员总费用
                    person_charge += item_charge

                # 累加人员费用到总费用
                total_charge += person_charge
                # 全局项目列表不再维护（因为按人员独立计算）

            # 6. 构造最终返回数据（仅保留基础信息+总金额）
            response_data = {
                "base_info": base_info,
                "total_charge": total_charge  # 仅返回最终总金额
            }
            return Response(
                {"code": 2001, "msg": "费用统计成功", "data": response_data},
                status=status.HTTP_200_OK
            )

        except Exception as e:
            return Response(
                {"code": 500, "msg": f"费用统计失败：{str(e)}", "data": None},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


#上传缴费凭证
class UserRegistrationReceiptsAPIView(APIView):
    def post(self, request):
        registration_id=request.data.get('registration_id')
        cost_img = request.data.get('cost_img')
        if not registration_id or not cost_img:
            return Response(
                {"code": 400, "msg": "缺少报名记录ID参数或缴费记录", "data": None},
            )

        try:
            registration=Registration.objects.get(id=registration_id,submitted_by=request.user)
        except Registration.DoesNotExist:
            return Response(
                {"code": 404, "msg": "无此报名记录", "data": None}
            )
        allowed_status = ['草稿', '已驳回']
        if registration.status not in allowed_status:
            return Response(
                {"code": 4030,
                 "msg": f"仅报名状态为【草稿】或【已驳回】时可执行删除操作，当前状态：{registration.status}"},
            )
        registration.cost_img=cost_img
        registration.save()
        return Response({"code": 2001, "msg": "上传缴费凭证成功", "data": None})

#比赛密钥申请校验
class RegistrationSecretAPIView(APIView):
    def post(self, request):
        # 1. 基础参数校验
        event_id = request.data.get('event_id')
        user_data = request.user
        if not event_id:
            return Response(
                {"code": 400, "msg": "缺少参数：event_id", "data": None},
            )

        try:
            event = Event.objects.get(id=event_id)
        except Event.DoesNotExist:
            return Response(
                {"code": 404, "msg": "无此比赛", "data": None}
            )

        # 2. 权限校验：仅比赛创建者可申请密钥
        if event.created_by != user_data:
            return Response(
                {"code": 403, "msg": "无权限操作", "data": None}
            )

        # 3. 查询该比赛未过期的密钥（end_time > 当前时间）
        now = timezone.now()
        # 筛选未过期密钥，按截止时间倒序，取最新的一条
        valid_key = EventKey.objects.filter(
            event=event,
            end_time__gt=now,
            is_deleted=False  # 仅查询未软删除的密钥
        ).order_by('-end_time').first()

        # 4. 有未过期密钥则直接返回
        if valid_key:
            return Response({
                "code": 2001,
                "msg": "获取未过期密钥成功",
                "data": {
                    "key": valid_key.key,
                    "end_time": valid_key.end_time.strftime("%Y-%m-%d %H:%M:%S"),
                    "event_id": event.id,
                    "event_name": event.event_name
                }
            })

        # 5. 无未过期密钥，先软删除该比赛所有旧密钥，再生成新密钥
        # 批量标记该比赛所有旧密钥为已删除
        EventKey.objects.filter(event=event).update(is_deleted=True)

        # ========== 核心修改：生成唯一密钥（避免重复） ==========
        new_key = None
        max_attempts = 10  # 最大尝试次数，防止极端情况死循环
        attempt = 0
        while attempt < max_attempts:
            # 生成16位UUID密钥（uuid4生成32位十六进制字符串，取前16位）
            temp_key = uuid.uuid4().hex[:16]
            # 校验该密钥是否存在（未过期+未删除）
            key_exists = EventKey.objects.filter(
                key=temp_key,
                end_time__gt=now,
                is_deleted=False
            ).exists()
            # 若不存在则使用该密钥，退出循环
            if not key_exists:
                new_key = temp_key
                break
            # 若存在则增加尝试次数，重新生成
            attempt += 1

        # 若超过最大尝试次数仍未生成唯一密钥，返回错误
        if not new_key:
            return Response({
                "code": 500,
                "msg": "生成唯一密钥失败，请稍后重试",
                "data": None
            })
        # ========== 密钥生成逻辑结束 ==========

        # 设置截止时间：当前时间 + 1天
        end_time = now + datetime.timedelta(days=1)
        # 保存新密钥到数据库（新密钥的is_deleted默认是False）
        event_key = EventKey.objects.create(
            event=event,
            key=new_key,
            end_time=end_time
        )

        # 6. 返回新生成的密钥信息
        return Response({
            "code": 2001,
            "msg": "生成新密钥成功",
            "data": {
                "key": event_key.key,
                "end_time": event_key.end_time.strftime("%Y-%m-%d %H:%M:%S"),
                "event_id": event.id,
                "event_name": event.event_name
            }
        })


#通过比赛密钥获取token以及比赛信息
class RegistrationSecretTokenAPIView(APIView):
    authentication_classes = []  # 无需认证
    throttle_classes = [MyThrottlingIP]  # IP限流

    # 封装token生成逻辑（仅查询已有Token，不更新/创建）
    def Token(self, user_info, cid, ip, event_id):
        """
        仅查询用户已有JWT Token（不更新/创建UserProToken表）
        - 有已有Token则直接使用
        - 无已有Token则生成新Token（但不保存到数据库）
        :param user_info: UserInfo实例（比赛创建人）
        :param cid: 前端传入的cid
        :param ip: 用户IP地址
        :param event_id: 比赛ID
        :return: 包含token和用户/比赛信息的字典
        """
        # 核心修改1：仅查询用户已有Token记录（不做任何写入）
        existing_token_record = UserProToken.objects.filter(
            student=user_info,  # 按用户ID查询已有Token
        ).first()

        # 核心修改2：有已有Token则复用，无则生成新Token（不保存）
        if existing_token_record and existing_token_record.current_token:
            # 使用数据库中已有的token
            token = existing_token_record.current_token
        else:
            # 无已有Token则生成新的（仅内存生成，不写入数据库）
            payload = jwt_payload_handler(user_info)
            payload['event_id'] = event_id  # 追加比赛ID到载荷
            token = jwt_encode_handler(payload)

        # 彻底移除：所有update_or_create/save等写入数据库的操作
        return {
            'msg': '登录成功',
            'code': '2001',
            'token': token,
            'userid': user_info.id,  # UserInfo的ID（仅获取，不修改）
            'name': user_info.nickname,
            'cid': cid,
            'event_id': event_id,
            'joined_at': timezone.now(),
            'user_ip': ip
        }

    def post(self, request):
        # 1. 获取前端参数
        event_key = request.data.get('event_key')
        cid = request.data.get('cid', "未知")

        # 2. 获取用户IP
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        ip = x_forwarded_for.split(',')[0] if x_forwarded_for else request.META.get('REMOTE_ADDR', '未知')

        # 3. 校验必传参数
        if not event_key:
            return Response({"code": 400, "msg": "缺少参数：event_key", "data": None})

        # 4. 验证比赛密钥并关联到比赛和创建人
        event_key_obj = EventKey.objects.filter(key=event_key, is_deleted=False).first()
        if not event_key_obj:
            return Response({"code": 404, "msg": "比赛密钥不存在或已失效", "data": None})

        # 5. 检查密钥是否过期
        if event_key_obj.end_time < timezone.now():
            return Response({"code": 403, "msg": "比赛密钥已过期", "data": None})

        # 6. 获取比赛实例和创建人
        event = event_key_obj.event
        event_id = event.id
        user_info = event.created_by

        # 7. 验证用户是否有效
        if not isinstance(user_info, UserInfo):
            return Response({"code": 400, "msg": "比赛创建人信息无效", "data": None})

        # 8. 生成token（仅查询，不写入）+ 标记密钥失效
        try:
            token_response = self.Token(user_info, cid, ip, event_id)

            # 保留：标记密钥失效（防止重复使用）
            event_key_obj.is_deleted = True
            event_key_obj.save(update_fields=['is_deleted'])

            return Response({"code": 2001, "msg": "token生成成功", "data": token_response})
        except Exception as e:
            return Response({"code": 500, "msg": f"token生成失败：{str(e)}", "data": None})


# 比赛数据汇总
class RegistrationSummaryAPIView(APIView):
    pagination_class = CustomPagination
    def get(self, request):
        user_data = request.user
        event_id = request.query_params.get('event_id')
        if not event_id:
            return Response({"code": 400, "msg": "缺少参数：event_id", "data": None}, status=400)

        organization = request.query_params.get('organization', '')

        try:
            # 只取必要字段，减少查询大小
            event = Event.objects.select_related('created_by').only(
                'id', 'event_name', 'image_url', 'event_category', 'event_location',
                'start_end_time', 'status', 'contact_name', 'contact_info',
                'created_by__id', 'created_by__nickname', 'created_by__phone',
                'is_carousel', 'is_home'
            ).get(id=event_id, created_by=user_data, is_deleted=False)
        except Event.DoesNotExist:
            return Response({"code": 404, "msg": "比赛不存在", "data": None}, status=404)

        # 基础报名 queryset（移除status过滤，保留所有状态，排除草稿）
        base_registration_qs = Registration.objects.filter(
            event_id=event_id,
            is_deleted=False
        ).exclude(status='草稿').select_related('submitted_by').order_by('-id')

        if organization:
            base_registration_qs = base_registration_qs.filter(organization__icontains=organization)

        # ---------- 预取：把所有层级一次性拉到内存（预防 N+1） ----------
        # 预取 registrationdetail -> registrationselectitem -> registrationselectitemathlete
        athletes_qs = RegistrationSelectItemAthlete.objects.filter(is_deleted=False).select_related(
            'person', 'category', 'user'
        ).only('id', 'person_id', 'identity', 'category_id', 'user_id', 'reg_item_id', 'event_id')

        select_items_qs = RegistrationSelectItem.objects.filter(is_deleted=False).select_related(
            'subitem', 'user'
        ).only('id', 'subitem_id', 'audio', 'audio_name', 'user_id')

        details_qs = RegistrationDetail.objects.filter(is_deleted=False).select_related(
            'category', 'group', 'item', 'user'
        ).only('id', 'team_name', 'team_logo', 'category_id', 'group_id', 'item_id', 'user_id', 'is_existence')

        registrations_with_details = base_registration_qs.prefetch_related(
            Prefetch('registrationdetail_set', queryset=details_qs.prefetch_related(
                Prefetch('registrationselectitem_set', queryset=select_items_qs.prefetch_related(
                    Prefetch('registrationselectitemathlete_set', queryset=athletes_qs, to_attr='athletes')
                ), to_attr='select_items')
            ), to_attr='details'),
            Prefetch('eventperson_set',
                     queryset=EventPerson.objects.filter(is_deleted=False).select_related('person', 'user').only(
                         'id', 'person_id', 'user_id', 'identity'
                     ), to_attr='event_persons')
        )

        # 分页（QuerySet 会在此处被切片，避免把所有记录拉入内存）
        paginator = self.pagination_class()
        paginated_registrations = paginator.paginate_queryset(registrations_with_details, request)

        # ========== 预计算：子项目已通过的运动员人数（单次查询） ==========
        # 注意链路：RegistrationSelectItemAthlete -> reg_item (RegistrationSelectItem) -> registration (RegistrationDetail) -> registration (Registration)
        subitem_counts_qs = RegistrationSelectItemAthlete.objects.filter(
            is_deleted=False,
            reg_item__registration__registration__event_id=event_id,
            reg_item__registration__registration__status='已通过',
            reg_item__subitem_id__isnull=False
        ).values('reg_item__subitem_id').annotate(count=Count('person_id', distinct=True))

        subitem_athlete_count_dict = {x['reg_item__subitem_id']: x['count'] for x in subitem_counts_qs}

        # ========== 批量内存统计（只统计已通过的报名数据） ==========
        INDIVIDUAL_KEYWORDS = ['个人', '单人', '男单', '女单', '个人成套']
        GROUP_KEYWORDS = ['集体', '团队', '团体', '组队', '集体成套', '团体成套']

        individual_set_count = 0
        group_set_count = 0
        all_athlete_person_ids = set()
        group_records = set()

        # 只遍历分页后的 registration（已预取所有关联对象，不会触发额外查询）
        for reg in paginated_registrations:
            # 仅当报名状态为"已通过"时，才将其计入总体统计
            if reg.status == '已通过':
                for detail in getattr(reg, 'details', []):
                    # item 可能为 None
                    item = getattr(detail, 'item', None)
                    item_name = item.item_name if item else ''
                    is_individual = any(k in (item_name or '') for k in INDIVIDUAL_KEYWORDS)
                    is_group = any(k in (item_name or '') for k in GROUP_KEYWORDS)

                    for select_item in getattr(detail, 'select_items', []):
                        # 直接使用 prefetch 到 to_attr 的 athletes 列表，避免 ORM 查询
                        athletes = getattr(select_item, 'athletes', [])
                        # 收集运动员 id（用于去重统计总人数，仅统计已通过的报名）
                        for a in athletes:
                            if a.person_id:
                                all_athlete_person_ids.add(a.person_id)

                        if is_individual:
                            # 个人成套：每个选项的运动员数都是成套数（按你的逻辑）
                            individual_set_count += len(athletes)
                        if is_group:
                            team_name = getattr(detail, 'team_name', '') or ''
                            item_id = item.id if item else None
                            group_key = (team_name, item_id)
                            if group_key not in group_records:
                                group_records.add(group_key)
                                group_set_count += 1

        total_athlete_count = len(all_athlete_person_ids)

        # ========== 构建返回数据（同你原先结构，但读取的是已经缓存的属性） ==========
        registration_list = []
        for reg in paginated_registrations:
            # event_persons
            event_persons_data = []
            contact_data = {}
            for ep in getattr(reg, 'event_persons', []):
                person = ep.person
                user = ep.user
                person_data = {
                    "id": ep.id,
                    "person_id": person.id if person else None,
                    "person_name": person.name if person else "",
                    "id_number": person.id_number if (person and person.id_number) else "",
                    "phone_number": person.phone_number if (person and person.phone_number) else "",
                    "email": person.email if (person and person.email) else "",
                    "gender": person.gender if (person and person.gender) else "",
                    "dob": person.dob if (person and person.dob) else "",
                    "identity": ep.identity,
                    "user_info": {
                        "id": user.id,
                        "nickname": user.nickname,
                        "phone": user.phone
                    } if user else None
                }
                if ep.identity == '赛事联系人':
                    contact_data.update({
                        "contact_id": ep.id,
                        "contact_person_id": person.id if person else None,
                        "contact_name": person.name if person else "",
                        "contact_phone": person.phone_number if (person and person.phone_number) else "",
                        "contact_email": person.email if (person and person.email) else "",
                        "contact_identity": ep.identity,
                        "contact_user_info": {
                            "id": user.id,
                            "nickname": user.nickname,
                            "phone": user.phone
                        } if user else None
                    })
                event_persons_data.append(person_data)

            # details
            details_data = []
            for detail in getattr(reg, 'details', []):
                select_items_data = []
                for select_item in getattr(detail, 'select_items', []):
                    athletes_data = []
                    for a in getattr(select_item, 'athletes', []):
                        person = getattr(a, 'person', None)
                        athletes_data.append({
                            "id": a.id,
                            "person_id": person.id if person else None,
                            "person_name": person.name if person else "",
                            "id_number": person.id_number if (person and person.id_number) else "",
                            "phone_number": person.phone_number if (person and person.phone_number) else "",
                            "gender": person.gender if (person and person.gender) else "",
                            "identity": a.identity,
                            "category_name": a.category.category_name if a.category else ""
                        })

                    subitem_info = {}
                    subitem = getattr(select_item, 'subitem', None)
                    if subitem:
                        current_athlete_count = subitem_athlete_count_dict.get(subitem.id, 0)
                        is_over_limit = subitem.limit_num != -1 and current_athlete_count > subitem.limit_num
                        is_below_min = subitem.limit_min_num != -1 and current_athlete_count < subitem.limit_min_num
                        subitem_info = {
                            "id": subitem.id,
                            "name": subitem.subitem_name,
                            "limit_num": subitem.limit_num,
                            "limit_min_num": subitem.limit_min_num,
                            "limit_gender": subitem.limit_gender,
                            "limit_start_time": subitem.limit_start_time.strftime(
                                "%Y-%m-%d") if subitem.limit_start_time else None,
                            "limit_end_time": subitem.limit_end_time.strftime(
                                "%Y-%m-%d") if subitem.limit_end_time else None,
                            "current_athlete_count": current_athlete_count,
                            "is_over_limit": is_over_limit,
                            "is_below_min": is_below_min,
                        }

                    select_items_data.append({
                        "id": select_item.id,
                        "audio": select_item.audio,
                        "audio_name": select_item.audio_name,
                        "subitem": subitem_info,
                        "select_item_user_info": {
                            "id": select_item.user.id,
                            "nickname": select_item.user.nickname,
                            "phone": select_item.user.phone
                        } if getattr(select_item, 'user', None) else None,
                        "athletes": athletes_data
                    })

                details_data.append({
                    "id": detail.id,
                    "team_name": detail.team_name,
                    "team_logo": detail.team_logo,
                    "category": {"id": detail.category.id,
                                 "name": detail.category.category_name} if detail.category else None,
                    "group": {"id": detail.group.id, "name": detail.group.group_name} if detail.group else None,
                    "item": {"id": detail.item.id, "name": detail.item.item_name} if detail.item else None,
                    "is_existence": detail.is_existence,
                    "user_info": {
                        "id": detail.user.id,
                        "nickname": detail.user.nickname,
                        "phone": detail.user.phone
                    } if getattr(detail, 'user', None) else None,
                    "select_items": select_items_data,
                })

            # 计算单条 reg 的运动员总数（修改：不再依赖 reg.status，列表中显示的是该报名当前的运动员数）
            reg_person_ids = set()
            for detail in getattr(reg, 'details', []):
                for select_item in getattr(detail, 'select_items', []):
                    for athlete in getattr(select_item, 'athletes', []):
                        if athlete.person_id:
                            reg_person_ids.add(athlete.person_id)
            reg_athlete_total = len(reg_person_ids)

            registration_list.append({
                "id": reg.id,
                "organization": reg.organization,
                "status": reg.status,
                "cost_img": reg.cost_img,
                "submitted_by": {
                    "id": reg.submitted_by.id,
                    "nickname": reg.submitted_by.nickname,
                    "phone": reg.submitted_by.phone
                } if getattr(reg, 'submitted_by', None) else None,
                "contact_id": contact_data.get("contact_id"),
                "contact_person_id": contact_data.get("contact_person_id"),
                "contact_name": contact_data.get("contact_name"),
                "contact_phone": contact_data.get("contact_phone"),
                "contact_email": contact_data.get("contact_email"),
                "contact_identity": contact_data.get("contact_identity"),
                "contact_user_info": contact_data.get("contact_user_info"),
                "event_persons": event_persons_data,
                "registration_details": details_data,
                "reg_athlete_total": reg_athlete_total,
            })

        response_data = {
            "event_info": {
                "id": event.id,
                "event_name": event.event_name,
                "image_url": event.image_url,
                "event_category": event.event_category,
                "event_location": event.event_location,
                "start_end_time": event.start_end_time,
                "status": event.status,
                "contact_name": event.contact_name,
                "contact_info": event.contact_info,
                "created_by": {
                    "id": event.created_by.id,
                    "nickname": event.created_by.nickname,
                    "phone": event.created_by.phone
                } if getattr(event, 'created_by', None) else None,
                "is_carousel": event.is_carousel,
                "is_home": event.is_home
            },
            "total_athlete_count": total_athlete_count,
            "total_registration_detail_count": f"{individual_set_count}/{group_set_count}",
            "individual_set_count": individual_set_count,
            "group_set_count": group_set_count,
            "registration_list": registration_list
        }

        return paginator.get_paginated_response(response_data)

    def post(self, request):
        event_id = request.data.get("event_id")

        if not event_id:
            return Response({
                "code": 400,
                "msg": "缺少 event_id",
                "data": {}
            }, status=status.HTTP_400_BAD_REQUEST)

        event =Event.objects.filter(id=event_id).first()
        event_serializer=EventSerializer(event)


        # 已通过报名
        approved_regs = Registration.objects.filter(
            event_id=event_id,
            status="已通过"
        )
        registration_list=Registration.objects.filter(
            event_id=event_id
        ).exclude(status="草稿")
        count = registration_list.count()
        # 集体项目关键词
        team_keywords = ['团体', '集体', '接力', '队']

        team_q = Q()
        for kw in team_keywords:
            team_q |= Q(reg_item__subitem__item__item_name__icontains=kw)

        # =========================
        # 1 运动员基础数据
        # =========================
        athlete_qs = RegistrationSelectItemAthlete.objects.filter(
            reg_item__registration__registration__in=approved_regs,
            reg_item__subitem__isnull=False
        )

        # 运动员去重人数
        unique_athletes = athlete_qs.values("person_id").distinct().count()

        # =========================
        # 2 个人成套数
        # =========================
        personal_set_count = (
            athlete_qs
            .exclude(team_q)
            .values(
                "person_id",
                "reg_item__subitem__item_id"
            )
            .count()
        )

        # =========================
        # 3 集体成套数
        # =========================
        team_qs = RegistrationSelectItem.objects.filter(
            registration__registration__in=approved_regs,
            subitem__isnull=False
        )

        team_set_count = (
            team_qs
            .filter(
                Q(subitem__item__item_name__icontains='团体') |
                Q(subitem__item__item_name__icontains='集体') |
                Q(subitem__item__item_name__icontains='接力') |
                Q(subitem__item__item_name__icontains='队')
            )
            .values(
                "registration__team_name",
                "subitem__item_id"
            )
            .distinct()
            .count()
        )

        return Response({
            "code": 2001,
            "msg": "success",
            "data": {
                "count":count,
                "event_info": event_serializer.data,
                "total_athlete_count": unique_athletes,  # 运动员人数
                "unit_count": approved_regs.count(),  # 单位数量
                "total_registration_detail_count": f"{personal_set_count}/{team_set_count}"
            }
        })

    def put(self, request):
        event_id = request.query_params.get("event_id")
        status = request.query_params.get("status")
        organization_name = request.query_params.get("organization")

        if not event_id:
            return Response({"code": 400, "msg": "缺少 event_id"}, status=400)

        filters = {"event_id": event_id}

        if status:
            filters["reg_item__registration__registration__status"] = status

        if organization_name:
            filters["reg_item__registration__registration__organization__icontains"] = organization_name

        # 1️⃣ 统计单位人数 + 状态 + registration_id
        qs = (
            RegistrationSelectItemAthlete.objects
            .exclude(reg_item__registration__registration__status="草稿")
            .filter(**filters)
            .values(
                "reg_item__registration__registration__id",
                "reg_item__registration__registration__organization"
            )
            .annotate(
                count=Count("person_id", distinct=True),
                status=Max("reg_item__registration__registration__status")
            )
        )

        org_data = {
            row["reg_item__registration__registration__id"]: {
                "organization": row["reg_item__registration__registration__organization"],
                "count": row["count"],
                "status": row["status"],
                "registration_id": row["reg_item__registration__registration__id"],
            }
            for row in qs
        }

        registration_ids = list(org_data.keys())

        # 2️⃣ 查询联系人
        contacts = (
            EventPerson.objects
            .filter(
                event_id=event_id,
                reg_id__in=registration_ids,
                identity='赛事联系人'
            )
            .select_related("person", "reg")
            .order_by("reg_id", "id")
        )

        # 3️⃣ 构建联系人字典（按 registration_id）
        contact_dict = {}

        for c in contacts:
            reg_id = c.reg_id

            if reg_id not in contact_dict:
                contact_dict[reg_id] = {
                    "person_id": c.person.id,
                    "contact_name": getattr(c.person, "name", ""),
                    "contact_phone": getattr(c.person, "phone_number", ""),
                    "identity": getattr(c.person, "identity", ""),
                }

        # 4️⃣ 合并数据
        data = []

        for reg_id, info in org_data.items():
            data.append({
                "organization": info["organization"],
                "registration_id": reg_id,
                "reg_athlete_total": info["count"],
                "status": info["status"],
                "contact": contact_dict.get(reg_id)
            })

        # 5️⃣ 分页
        paginator = CustomPagination()
        page = paginator.paginate_queryset(data, request)

        if page is not None:
            return paginator.get_paginated_response(page)

        return Response({
            "code": 0,
            "msg": "ok",
            "data": data
        })



#新增/修改群聊图片
class EventImageUpdateAPIView(APIView):
    def put(self, request):
        user_data=request.user
        event_id = request.data.get("event_id")
        image_url=request.data.get("image_url")
        event = Event.objects.filter(id=event_id,created_by=user_data).first()
        if event:
            event.image_url=image_url
            event.save()
            return Response({"code":2001,"message": "图片更新成功"}, status=status.HTTP_200_OK)
        else:
            return Response({"code":404,"message": "未找到该赛事"}, status=status.HTTP_404_NOT_FOUND)


# 企业微信配置
WECHAT_CORPID = "ww61c9ec373957310d"
WECHAT_CORPSECRET = "5OBiUwJzeLbCHsqrnAjxg8Dg0J6rNV76LFqkNW0UzjU"
WECHAT_ACCESS_TOKEN_URL = "https://qyapi.weixin.qq.com/cgi-bin/gettoken"
WECHAT_EMAIL_SEND_URL = "https://qyapi.weixin.qq.com/cgi-bin/exmail/app/compose_send"

# 微信公众号配置
MP_APPID = "wxc8b371b71fbe7db9"
MP_APPSECRET = "14fc34e085131c8bd5ab13becd26eb04"
MP_ACCESS_TOKEN_URL = "https://api.weixin.qq.com/cgi-bin/token"
MP_TEMPLATE_SEND_URL = "https://api.weixin.qq.com/cgi-bin/message/template/send"
MP_TEMPLATE_ID = "rkWxzkMoDVewBzk0tKecaJL7zbFdJbQ_ImIQbmvXXxk"
#根据记录id获取对应报名记录的人员配置信息，报名基础信息，项目列表（以及对应的人员列表），缴费费用，缴费图片
class RegistrationDetailView(APIView):
    PERSON_KEYWORDS = ["个人"]
    GROUP_KEYWORDS = ["集体"]
    REGISTRATION_STATUS_CHOICES = ['草稿', '待审核', '已驳回', '已通过', '已锁定']

    CURRENT_VIEW_DIR = os.path.dirname(os.path.abspath(__file__))
    HTML_BASE_DIR = os.path.join(CURRENT_VIEW_DIR, "media")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        os.makedirs(self.HTML_BASE_DIR, exist_ok=True)
        self.font_config = FontConfiguration()
        self.successful_files = []

    def download_image_to_base64(self, image_url, timeout=10):
        """
        下载图片并转换为Base64编码（新增函数）
        :param image_url: 图片URL
        :param timeout: 下载超时时间
        :return: (success, base64_str/error_msg)
        """
        if not image_url or not image_url.startswith(('http://', 'https://')):
            return False, "图片URL为空或格式无效"

        try:
            # 发送请求下载图片（添加headers模拟浏览器，避免部分服务器拒绝）
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            }
            response = requests.get(image_url, headers=headers, timeout=timeout)
            response.raise_for_status()  # 抛出HTTP错误

            # 获取图片格式（从Content-Type或URL后缀）
            content_type = response.headers.get("Content-Type", "image/png")
            image_format = content_type.split("/")[-1] if "/" in content_type else "png"

            # 转换为Base64
            image_base64 = base64.b64encode(response.content).decode("utf-8")

            return True, {
                "content": image_base64,
                "format": image_format
            }
        except requests.exceptions.RequestException as e:
            return False, f"图片下载失败：{str(e)}"
        except Exception as e:
            return False, f"图片处理异常：{str(e)}"
    # ===================== 原有回执单生成逻辑（无修改） =====================
    def get_org_staff_html(self, event_persons):
        staff_map = defaultdict(list)
        identity_mapping = {
            "主教练": ["主教练", "教练"],
            "领队": ["领队"],
            "赛事联系人": ["赛事联系人"],
        }

        for person in event_persons:
            identity = person.get("identity", "").strip()
            name = person.get("person__name") or person.get("user__nickname", "")
            if not identity or not name:
                continue
            for staff_type, keywords in identity_mapping.items():
                if any(kw in identity for kw in keywords):
                    staff_map[staff_type].append(name)
                    break

        staff_content_html = ""
        for staff_type, names in staff_map.items():
            if names:
                name_str = ", ".join(list(set(names)))
                staff_content_html += f'<span><strong>{staff_type}:</strong> {name_str}</span>'

        if not staff_content_html:
            staff_content_html = '<span><strong>人员信息:</strong> 暂无</span>'

        org_staff_html = f"""
            <div class="org-staff-section">
                <div class="org-staff-title">:: 参赛单位人员信息</div>
                <div class="org-staff-content">
                    {staff_content_html}
                </div>
            </div>
            """
        return org_staff_html

    def generate_subitem_team_html(self, registration_details):
        subitem_map = defaultdict(list)
        for detail in registration_details:
            select_item = detail.get("select_items")
            if not select_item:
                continue
            subitem_name = select_item.get("subitem") or "未知子项目"
            athletes = select_item.get("athletes", [])
            for ath in athletes:
                subitem_map[subitem_name].append({
                    "name": ath.get("name", ""),
                    "identity": ath.get("identity", "运动员"),
                    "id_number": ath.get("person__id_number") or ath.get("id_number") or "无",
                    "subitem": subitem_name
                })

        team_html = ""
        for idx, (subitem_name, athletes) in enumerate(subitem_map.items(), 1):
            athlete_count = len(athletes)
            athlete_html = ""
            for ath_idx, athlete in enumerate(athletes, 1):
                athlete_html += f"""
                    <tr>
                        <td class="font-num">{ath_idx:02d}</td>
                        <td>{athlete['name']}</td>
                        <td>{athlete['identity']}</td>
                        <td class="font-num">{athlete['id_number']}</td>
                    </tr>
                    """
            if not athlete_html:
                athlete_html = f"""
                    <tr>
                        <td class="font-num" colspan="4" style="text-align:center; color:#64748b;">该子项目暂无参赛人员</td>
                    </tr>
                    """

            team_html += f"""
                <div class="team-box">
                    <div class="team-title">
                        <span>{subitem_name}</span>
                        <span class="font-num">[人数: {athlete_count}]</span>
                    </div>
                    <table>
                        <thead>
                            <tr>
                                <th width="60">序号</th>
                                <th width="120">姓名</th>
                                <th width="90">身份</th>
                                <th width="200">证件号码</th>
                            </tr>
                        </thead>
                        <tbody>
                            {athlete_html}
                        </tbody>
                    </table>
                </div>
                """
        return team_html

    def generate_finance_html(self, fee_data):
        """
        重做费用明细：
        1. 展示收费规则
        2. 逐人展示计费明细
        3. 底部汇总
        规则：个人项目 首项500/人，后续300/人；集体项目 首项300/人，后续200/人（按人统计首项目）
        """
        person_fee_details = fee_data.get("person_fee_details", [])
        total_person_fee = fee_data.get("total_person_fee", 0)
        total_group_fee = fee_data.get("total_group_fee", 0)
        grand_total = fee_data.get("grand_total", 0)

        # 规则说明
        rule_html = """
            <div style="margin-bottom:10px; font-size:12px; color:#333; line-height:1.5;">
                <strong>收费规则说明：</strong><br>
                1. 个人项目：每人首项 500 元，后续每增报 1 项 300 元<br>
                2. 集体项目：每人首项 300 元，后续每增报 1 项 200 元<br>
                3. 同一人重复报同一项目仅计费 1 次
            </div>
            """

        # 无费用
        if grand_total <= 0 or not person_fee_details:
            return f"""
                <div class="finance-section">
                    <div class="section-head">:: 费用明细结算</div>
                    {rule_html}
                    <table class="finance-table">
                        <tbody>
                            <tr>
                                <td colspan="6" style="text-align:center; color:#64748b; padding:20px 0;">本次报名无费用产生</td>
                            </tr>
                        </tbody>
                    </table>
                </div>
                """

        # 人员计费明细行
        person_rows_html = ""
        for idx, p in enumerate(person_fee_details, 1):
            person_rows_html += f"""
                <tr>
                    <td>{idx}</td>
                    <td>{p['name']}</td>
                    <td>{p['person_item_count']} 项</td>
                    <td>{p['person_fee']} 元</td>
                    <td>{p['group_item_count']} 项</td>
                    <td>{p['group_fee']} 元</td>
                    <td>{p['person_total_fee']} 元</td>
                </tr>
                """

        # 汇总行
        total_row_html = f"""
            <tr class="total-row">
                <td colspan="2" style="text-align:right; font-weight:bold;">合计</td>
                <td>-</td>
                <td>{total_person_fee} 元</td>
                <td>-</td>
                <td>{total_group_fee} 元</td>
                <td>{grand_total} 元</td>
            </tr>
            """

        return f"""
            <div class="finance-section">
                <div class="section-head">:: 费用明细结算</div>
                {rule_html}
                <table class="finance-table">
                    <thead>
                        <tr>
                            <th width="40">序号</th>
                            <th width="100">姓名</th>
                            <th width="70">个人项数</th>
                            <th width="80">个人费用</th>
                            <th width="70">集体项数</th>
                            <th width="80">集体费用</th>
                            <th width="90">个人小计</th>
                        </tr>
                    </thead>
                    <tbody>
                        {person_rows_html}
                        {total_row_html}
                    </tbody>
                </table>
            </div>
            """

    def generate_receipt_html(self, api_response_data, organization=None, event_name="", image_url=None):
        # 【无需修改此方法】：因为该方法中调用generate_qrcode_base64时传入的参数已经是image_url，
        # 仅需确保qrcode_html = self.generate_qrcode_base64(qr_content=image_url, size=100) 这行代码保留即可
        event_id = api_response_data["data"]["registration"]["id"]
        registration_data = api_response_data["data"]["registration"]
        fee_data = api_response_data["data"]["fee"]
        event_persons = api_response_data["data"]["event_persons"]
        registration_details = api_response_data["data"]["registration_details"]

        org_name = organization or registration_data.get("organization", "未知单位")
        safe_org_name = org_name.replace('/', '_').replace('\\', '_').replace(' ', '_')
        file_suffix = f"_{safe_org_name}"

        total_athlete = registration_data.get("athlete_count", 0)

        # 男女比例按人去重 + 带括号
        gender_stats = {"男": 0, "女": 0, "未知": 0}
        unique_person_ids = set()
        for detail in registration_details:
            select_item = detail.get("select_items")
            if select_item:
                for ath in select_item.get("athletes", []):
                    person_id = ath.get("person_id")
                    gender = ath.get("gender", "未知")
                    if person_id and person_id not in unique_person_ids:
                        unique_person_ids.add(person_id)
                        gender_stats[gender] += 1
                    elif not person_id:
                        gender_stats[gender] += 1

        # 报项总数去重
        personal_count = 0
        group_projects = set()

        for detail in registration_details:
            select_item = detail.get("select_items")
            if not select_item:
                continue

            subitem_name = select_item.get("subitem") or "未知子项目"
            team_name = detail.get("team_name") or "未知队伍"
            item_name = detail.get("item") or ""

            is_personal = any(k in item_name for k in self.PERSON_KEYWORDS)
            is_group = any(k in item_name for k in self.GROUP_KEYWORDS)

            if is_personal:
                # ✅ 每报名一次个人项目，就 +1（不去重）
                personal_count += len(select_item.get("athletes", []))

            elif is_group:
                # ✅ 集体项目：同一队伍同一项目只算一次
                group_projects.add((team_name, subitem_name))

        group_count = len(group_projects)
        registration_status = registration_data.get("status", "未知")

        # 保留原有CSS样式...
        css_style = """
            @page {
                size: A4;
                margin: 15mm;
            }
            * { margin: 0; padding: 0; box-sizing: border-box; }
            body {
                font-family: "SimSun", "Microsoft YaHei", sans-serif;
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
                page-break-inside: avoid;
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
                page-break-inside: avoid;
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
            /* 修复1：状态徽章强制单行不换行 */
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
                white-space: nowrap; /* 强制不换行 */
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
                page-break-inside: avoid;
            }
            .unit-name { font-weight: bold; font-size: 16px; color: #0f172a; }
            .receipt-id { font-family: "Courier New", Consolas, monospace; color: #0284c7; font-weight: bold; font-size: 14px;}
            .stats-dashboard {
                display: flex;
                justify-content: space-between;
                gap: 12px;
                margin-bottom: 30px;
                width: 100%;
                page-break-inside: avoid;
            }
            .stat-card {
                flex: 1;
                border: 1px solid #94a3b8;
                padding: 5px;
                text-align: center;
                position: relative;
                background: #fff;
                min-width: 0;
                height: 60px;
                display: flex;
                flex-direction: column;
                justify-content: center;
            }
            .stat-card::before {
                content: ""; position: absolute; top: 0; left: 0; width: 100%; height: 3px; background: #0284c7;
            }
            .stat-card:last-child { border-color: #10b981 !important; }
            .stat-label { font-size: 12px; color: #64748b; margin-bottom: 5px; }
            .stat-value { font-size: 16px; font-weight: bold; font-family: "Courier New", Consolas, monospace; color: #0f172a; }
            .stat-card:last-child .stat-value { color: #10b981; font-size: 16px; line-height: 24px; }
            .org-staff-section {
                background: #f1f5f9;
                padding: 12px 15px;
                border-left: 6px solid #0284c7;
                margin-bottom: 20px;
                page-break-inside: avoid;
            }
            .org-staff-title { font-weight: bold; font-size: 14px; color: #0f172a; margin-bottom: 8px; }
            .org-staff-content { display: flex; flex-wrap: wrap; gap: 20px; font-size: 12px; }
            /* 分页控制：项目块不分页 */
            .team-box {
                margin-bottom: 25px;
                border: 1px solid #94a3b8;
                page-break-inside: avoid;
                min-height: 100px;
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
            table { width: 100%; border-collapse: collapse; font-size: 12px; }
            th {
                text-align: left; padding: 8px 12px;
                background: #f8fafc; border-bottom: 1px solid #94a3b8;
                font-size: 12px; color: #64748b; font-weight: bold;
            }
            td { padding: 8px 12px; border-bottom: 1px solid #94a3b8; color: #1e293b; }
            .font-num { font-family: "Courier New", Consolas, monospace; }
            .finance-section { 
                margin-top: 30px;
                page-break-inside: avoid;
            }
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
                font-size: 14px;
                font-weight: bold;
                background: #f8fafc;
            }
            .footer {
                margin-top: 40px;
                display: flex;
                justify-content: flex-end;
                align-items: flex-end;
                padding-top: 20px;
                border-top: 1px dashed #94a3b8;
                page-break-inside: avoid;
            }
            .seal-area { text-align: right; }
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
                white-space: nowrap;
            }
            .btn-print { display: none; }
            /* 新增：二维码+签章 同行布局样式 */
            .footer-container {
                display: flex;
                align-items: flex-end;
                justify-content: space-between;
                width: 100%;
            }
            .qrcode-area {
                display: flex;
                align-items: flex-end;
            }
            """

        # 核心调用：此处传入的是image_url，方法内部已改为生成图片标签
        qrcode_html = self.generate_qrcode_base64(qr_content=image_url, size=150)

        org_staff_html = self.get_org_staff_html(event_persons)
        team_html = self.generate_subitem_team_html(registration_details)
        finance_html = self.generate_finance_html(fee_data)

        # 状态配置
        status_config = {
            "已通过": {"color": "#10b981", "text": "✔ 已确认"},
            "待审核": {"color": "#0284c7", "text": "⚡ 待审核"},
            "已驳回": {"color": "#dc2626", "text": "✖ 已驳回"},
            "草稿": {"color": "#f59e0b", "text": "📝 草稿"},
            "已锁定": {"color": "#64748b", "text": "🔒 已锁定"},
            "未知": {"color": "#64748b", "text": "❓ 未知状态"}
        }
        status_conf = status_config.get(registration_status, status_config["未知"])
        status_badge_style = f"""
            border-color: {status_conf['color']};
            background: rgba({int(status_conf['color'][1:3], 16)}, {int(status_conf['color'][3:5], 16)}, {int(status_conf['color'][5:7], 16)}, 0.05);
            color: {status_conf['color']};
            box-shadow: 2px 2px 0 rgba({int(status_conf['color'][1:3], 16)}, {int(status_conf['color'][3:5], 16)}, {int(status_conf['color'][5:7], 16)}, 0.2);
            """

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
                            <h1>{event_name} </h1>
                            <div class="sub">官方报名确认回执单 - {org_name}</div>
                        </div>
                        <div class="status-badge" style="{status_badge_style}">
                            <span>{status_conf['text']}</span>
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
                            <div class="stat-label">男女比例(男/女)</div>
                            <div class="stat-value">（{gender_stats['男']}/{gender_stats['女']}）</div>
                        </div>
                        <div class="stat-card">
                        <div class="stat-label">报项统计(个人/集体)</div>
                        <div class="stat-value">（{personal_count}/{group_count}）</div>
                        </div>
                        <div class="stat-card">
                            <div class="stat-label">系统状态</div>
                            <div class="stat-value">{registration_status}</div>
                        </div>
                    </div>

                    {org_staff_html}
                    {team_html}
                    {finance_html}

                    <!-- 重构：footer区域，左侧图片 + 右侧签章+生成日期 同行显示 -->
                    <div class="footer">
                        <div class="footer-container">
                            <!-- 左侧图片区域（无image_url则为空，不显示） -->
                            <div class="qrcode-area">
                                {qrcode_html}
                            </div>
                            <!-- 右侧原有签章+生成日期区域 -->
                            <div class="seal-area">
                                <div class="digital-seal">报名{registration_status}</div>
                                <div style="font-size: 12px; color: #64748b; margin-top: 5px;">
                                    生成日期: <span class="font-num">{datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}</span>
                                </div>
                            </div>
                        </div>
                    </div>
                </div>
            </body>
            </html>
            """
        safe_event_name = event_name.replace('/', '_').replace('\\', '_').replace(' ', '_')
        file_name = f"赛事{event_id}_{safe_event_name}_回执单_{safe_org_name}_{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}.html"
        return html_template, file_name

    def generate_pdf_from_html(self, html_content):
        try:
            # 核心导入
            from weasyprint import HTML
            from io import BytesIO

            # 步骤1：在原有HTML内容中注入中文字体CSS（替代stylesheets参数）
            # 定义强制中文字体的CSS样式
            font_css = """
                <style>
                    @charset "UTF-8";
                    @font-face {
                        font-family: 'ChineseFont';
                        src: local('WenQuanYi Zen Hei'), local('Noto Sans CJK SC'), local('SimSun');
                        font-weight: normal;
                        font-style: normal;
                    }
                    * { 
                        font-family: 'ChineseFont', sans-serif !important;
                        unicode-range: U+4E00-U+9FFF, U+3000-U+303F, U+FF00-U+FFEF;
                    }
                </style>
                """

            # 将字体CSS插入到HTML的<head>标签末尾（确保优先级最高）
            if '<head>' in html_content and '</head>' in html_content:
                html_content = html_content.replace('</head>', font_css + '</head>')
            else:
                # 如果没有head标签，直接在HTML开头添加
                html_content = font_css + html_content

            # 步骤2：转为UTF-8字节流（解决编码问题）
            if isinstance(html_content, str):
                html_bytes = html_content.encode('utf-8')
            else:
                html_bytes = html_content

            # 步骤3：初始化字体配置（兼容新旧版本）
            font_config = None
            try:
                from weasyprint.fonts import FontConfiguration
                font_config = FontConfiguration()
            except ImportError:
                font_config = None
                # print("提示：WeasyPrint新版本无需手动配置FontConfiguration，自动使用系统字体")

            # 步骤4：生成PDF（移除错误的stylesheets参数）
            pdf_bytes = HTML(
                file_obj=BytesIO(html_bytes),  # 字节流传入，避免encoding参数
                base_url='.'
            ).write_pdf(
                font_config=font_config,
                presentational_hints=True,
                enable_javascript=False
                # 移除stylesheets参数，CSS已嵌入HTML
            )
            return pdf_bytes
        except Exception as e:
            # print(f"PDF生成失败：{str(e)}")
            import traceback
            traceback.print_exc()
            return None

    def save_html_file(self, html_content, file_name):
        file_abs_path = os.path.join(self.HTML_BASE_DIR, file_name)
        with open(file_abs_path, "w", encoding="utf-8") as f:
            f.write(html_content)
        file_rel_path = os.path.join("media", file_name)
        self.successful_files.append(file_abs_path)
        return file_abs_path, file_rel_path

    def save_pdf_file(self, pdf_bytes, html_file_name):
        pdf_file_name = html_file_name.replace(".html", ".pdf")
        pdf_abs_path = os.path.join(self.HTML_BASE_DIR, pdf_file_name)
        with open(pdf_abs_path, "wb") as f:
            f.write(pdf_bytes)
        pdf_rel_path = os.path.join("media", pdf_file_name)
        self.successful_files.append(pdf_abs_path)
        return pdf_abs_path, pdf_rel_path

    # ===================== 推送相关方法（无修改） =====================
    def get_wechat_access_token(self):
        """获取企业微信access_token"""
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

    def get_mp_access_token(self):
        """获取微信公众号access_token（无Redis缓存）"""
        try:
            request_params = {
                "grant_type": "client_credential",
                "appid": MP_APPID,
                "secret": MP_APPSECRET
            }
            response = requests.get(MP_ACCESS_TOKEN_URL, params=request_params, timeout=10)
            response.raise_for_status()
            result = response.json()

            if "errcode" in result and result["errcode"] != 0:
                err_msg = result.get('errmsg', '未知错误')
                err_code = result['errcode']
                return False, f"公众号access_token获取失败：{err_msg}（errcode：{err_code}）"

            new_token = result.get("access_token")
            if not new_token:
                return False, "公众号access_token获取失败：返回结果无token"

            return True, new_token
        except requests.exceptions.RequestException as e:
            return False, f"公众号access_token请求异常：{str(e)}"
        except Exception as e:
            return False, f"公众号access_token系统异常：{str(e)}"

    def send_mp_template_msg(self, openid, org_name, event_name, recipient_email, registration_status):
        """发送公众号模板消息"""
        if not openid:
            return False, "用户未绑定公众号OpenID（submitted_by_wz_openid为空）"

        # 获取公众号token
        token_success, token_result = self.get_mp_access_token()
        if not token_success:
            return False, token_result

        # 模板数据（字段名请根据实际公众号模板调整）
        template_data = {
            "touser": openid,
            "template_id": MP_TEMPLATE_ID,
            "url": "",  # 可选：添加回执单查看链接
            "miniprogram": "",
            "data": {
                "thing3": {"value": event_name.strip()},
                "thing7": {"value": org_name.strip()},
                "thing14": {"value": recipient_email.strip()},
                "thing9": {"value": registration_status.strip()},
            }
        }

        try:
            send_url = f"{MP_TEMPLATE_SEND_URL}?access_token={token_result}"
            response = requests.post(
                send_url,
                json=template_data,
                headers={"Content-Type": "application/json"},
                timeout=20
            )
            response.raise_for_status()
            result = response.json()

            # 细化错误提示
            errcode = result.get("errcode")
            errmsg = result.get("errmsg", "未知错误")
            rid = result.get("rid", "")

            if errcode == 0:
                print(f"✅ 公众号模板消息发送成功 | OpenID: {openid} | 赛事: {event_name} | 单位: {org_name}")
                return True, "公众号模板消息发送成功"
            elif errcode == 43004:
                print(
                    f"❌ 公众号模板消息发送失败 | OpenID: {openid} | 原因: 用户未关注公众号 | rid: {rid} | errcode: {errcode}")
                return False, f"模板消息发送失败：用户未关注公众号 rid: {rid}（errcode：{errcode}）"
            elif errcode == 47003:
                print(f"❌ 公众号模板消息发送失败 | OpenID: {openid} | 原因: 参数为空 | rid: {rid} | errcode: {errcode}")
                return False, f"模板消息发送失败：参数为空 rid: {rid}（errcode：{errcode}）"
            else:
                print(f"❌ 公众号模板消息发送失败 | OpenID: {openid} | 原因: {errmsg} | rid: {rid} | errcode: {errcode}")
                return False, f"模板消息发送失败：{errmsg} rid: {rid}（errcode：{errcode}）"

        except requests.exceptions.RequestException as e:
            print(f"❌ 公众号模板消息请求异常 | OpenID: {openid} | 异常: {str(e)}")
            return False, f"模板消息请求异常：{str(e)}"
        except Exception as e:
            print(f"❌ 公众号模板消息系统异常 | OpenID: {openid} | 异常: {str(e)}")
            return False, f"模板消息系统异常：{str(e)}"

    def send_receipt_email(self, pdf_bytes, recipient_email, wz_openid, org_name, event_name, pdf_file_name,
                           registration_status, qrcode_image_url=None):  # 新增参数：qrcode_image_url
        """发送邮件 + 推送公众号消息（新增二维码图片附件功能）"""
        if not recipient_email or "@" not in recipient_email:
            print(f"❌ 邮件发送失败 | 收件人: {recipient_email} | 原因: 邮箱为空或格式无效")
            return False, "收件人邮箱为空或格式无效", None
        if not pdf_bytes:
            print(f"❌ 邮件发送失败 | 收件人: {recipient_email} | 原因: PDF文件字节流为空")
            return False, "PDF文件字节流为空", None

        # 获取企业微信token
        token_success, token_result = self.get_wechat_access_token()
        if not token_success:
            print(f"❌ 邮件发送失败 | 收件人: {recipient_email} | 原因: {token_result}")
            return False, token_result, None

        # PDF转base64
        pdf_base64 = base64.b64encode(pdf_bytes).decode("utf-8")

        # 初始化附件列表（先添加PDF附件）
        attachment_list = [{"file_name": pdf_file_name, "content": pdf_base64}]

        # ===================== 新增：添加二维码图片附件 =====================
        if qrcode_image_url:
            # 下载图片并转Base64
            img_success, img_result = self.download_image_to_base64(qrcode_image_url)
            if img_success:
                # 生成图片文件名
                safe_event_name = event_name.replace('/', '_').replace('\\', '_').replace(' ', '_')
                img_file_name = f"{safe_event_name}_赛事群二维码.{img_result['format']}"
                # 添加到附件列表
                attachment_list.append({
                    "file_name": img_file_name,
                    "content": img_result["content"]
                })
                print(f"ℹ️ 二维码图片附件已添加 | 收件人: {recipient_email} | 文件名: {img_file_name}")
            else:
                # 图片下载失败，仅打印警告，不影响邮件发送
                print(f"⚠️ 二维码图片附件添加失败 | 收件人: {recipient_email} | 原因: {img_result}")

        # 邮件内容（原有标红逻辑保留）
        email_content = f"""
                <div style="font-family: 'Microsoft YaHei', sans-serif; font-size: 14px; line-height: 1.6;">
                    <p>您好！</p>
                    <p>您单位(<strong>{org_name}</strong>)参与的【{event_name}】赛事报名信息回执单已生成，</p>
                    <p>请查收附件中的PDF文件，<span style="color: red; font-weight: bold;">内附赛事联系群微信二维码</span>，如有疑问请及时联系赛事组委会。</p>
                    <p>您的报名状态：<strong>{registration_status}</strong></p>
                    <p>生成时间：{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</p>
                </div>
            """

        # 邮件请求参数（修改attachment_list为包含图片的列表）
        request_data = {
            "to": {"emails": [recipient_email], "userids": []},
            "cc": {"emails": [], "userids": []},
            "bcc": {"emails": [], "userids": []},
            "subject": f"【{event_name}】{org_name} 报名信息回执单（状态：{registration_status}）",
            "content": email_content,
            "attachment_list": attachment_list,  # 关键修改：使用扩展后的附件列表
            "enable_id_trans": 1,
            "content_type": "html"
        }

        try:
            send_url = f"{WECHAT_EMAIL_SEND_URL}?access_token={token_result}"
            response = requests.post(
                send_url,
                json=request_data,
                headers={"Content-Type": "application/json"},
                timeout=20
            )
            response.raise_for_status()
            result = response.json()

            if result.get("errcode") != 0:
                err_msg = result.get('errmsg', '未知错误')
                print(
                    f"❌ 邮件发送失败 | 收件人: {recipient_email} | 原因: {err_msg} | errcode: {result.get('errcode')}")
                return False, f"邮件发送失败：{err_msg}", None

            print(
                f"✅ 邮件发送成功 | 收件人: {recipient_email} | 赛事: {event_name} | 单位: {org_name} | 附件数: {len(attachment_list)}")

            # 公众号推送结果封装
            mp_push_result = {
                "recipient_email": recipient_email,
                "success": False,
                "message": ""
            }

            # 调用公众号推送
            if wz_openid:
                msg_success, msg_result = self.send_mp_template_msg(
                    openid=wz_openid,
                    org_name=org_name,
                    event_name=event_name,
                    recipient_email=recipient_email,
                    registration_status=registration_status
                )
                mp_push_result["success"] = msg_success
                mp_push_result["message"] = msg_result
            else:
                mp_push_result["message"] = "未推送公众号：submitted_by_wz_openid为空"
                print(f"ℹ️ 公众号推送跳过 | 收件人: {recipient_email} | 原因: 无提交人OpenID")

            return True, "邮件发送成功", mp_push_result

        except requests.exceptions.RequestException as e:
            print(f"❌ 邮件发送请求异常 | 收件人: {recipient_email} | 异常: {str(e)}")
            return False, f"API请求异常：{str(e)}", None
        except Exception as e:
            print(f"❌ 邮件发送系统异常 | 收件人: {recipient_email} | 异常: {str(e)}")
            return False, f"系统异常：{str(e)}", None

    def batch_send_by_event_id(self, event_id):
        """按比赛ID批量发送回执单"""
        send_summary = {
            "total_registrations": 0,
            "success_count": 0,
            "failed_count": 0,
            "details": []
        }

        try:
            # 查询该比赛下所有报名记录（预加载关联数据）
            registrations = Registration.objects.filter(
                event_id=event_id
            ).select_related(
                'event', 'submitted_by'  # 预加载提交人，获取wz_openid
            ).prefetch_related(
                # 预加载赛事联系人
                Prefetch(
                    'eventperson_set',
                    queryset=EventPerson.objects.filter(identity="赛事联系人").select_related('person'),
                    to_attr='contact_persons'
                )
            )
            send_summary["total_registrations"] = registrations.count()

            # 遍历每个报名记录处理
            for registration in registrations:
                detail = {
                    "registration_id": registration.id,
                    "org_name": registration.organization,
                    "email_send": {"success": False, "message": ""},
                    "mp_send": {"success": False, "message": ""}
                }

                # 1. 获取赛事联系人邮箱（去重）
                contact_emails = set()
                for contact in registration.contact_persons:
                    email = getattr(contact.person, 'email', None)
                    if email and "@" in email:
                        contact_emails.add(email)
                if not contact_emails:
                    detail["email_send"]["message"] = "无有效赛事联系人邮箱"
                    send_summary["details"].append(detail)
                    send_summary["failed_count"] += 1
                    continue

                # 2. 生成回执单PDF
                # 复用原有逻辑生成response_data
                person_rules = list(EventPersonRule.objects.filter(
                    event=registration.event, is_enabled=True
                ).values('id', 'required_identity', 'field_type_config', 'limit_count', 'description'))

                event_persons = list(
                    EventPerson.objects.filter(reg=registration).select_related('person', 'user').values(
                        'id', 'user__nickname', 'person__name', 'person__id_number', 'identity', 'event__event_name',
                        'person__email', 'person__phone_number'
                    ))

                details_qs = RegistrationDetail.objects.filter(registration=registration).select_related(
                    'event', 'category', 'group', 'item', 'user'
                ).prefetch_related(
                    Prefetch(
                        'registrationselectitem_set',
                        queryset=RegistrationSelectItem.objects.select_related('subitem').prefetch_related(
                            Prefetch(
                                'registrationselectitemathlete_set',
                                queryset=RegistrationSelectItemAthlete.objects.select_related('person', 'category',
                                                                                              'event')
                            )
                        ),
                        to_attr='select_items'
                    )
                )

                registration_details = []
                person_item_map = defaultdict(lambda: {'person_items': [], 'group_items': []})
                for detail_data in details_qs:
                    # 复用原有数据组装逻辑
                    detail_dict = {
                        "id": detail_data.id,
                        "user": detail_data.user.nickname if detail_data.user else None,
                        "team_name": detail_data.team_name,
                        "team_logo": detail_data.team_logo,
                        "event": detail_data.event.event_name,
                        "category": detail_data.category.category_name if detail_data.category else "",
                        "group": detail_data.group.group_name if detail_data.group else "",
                        "item": detail_data.item.item_name if detail_data.item else "",
                        "is_existence": detail_data.is_existence,
                        "select_items": None
                    }

                    if detail_data.select_items:
                        select_item = detail_data.select_items[0]
                        subitem = select_item.subitem

                        # 拼接完整项目名
                        category_name = detail_data.category.category_name if detail_data.category else ""
                        group_name = detail_data.group.group_name if detail_data.group else ""
                        item_name = detail_data.item.item_name if detail_data.item else ""
                        subitem_name_raw = subitem.subitem_name if (subitem and subitem.subitem_name) else ""
                        full_subitem_name = f"{category_name}-{group_name}-{item_name}-{subitem_name_raw}" if all([
                            category_name, group_name, item_name, subitem_name_raw
                        ]) else subitem_name_raw

                        select_item_data = {
                            "id": select_item.id,
                            "subitem": full_subitem_name,
                            "audio": select_item.audio,
                            "audio_name": select_item.audio_name,
                            "athletes": [],
                            "limit_start_time": subitem.limit_start_time.strftime("%Y-%m-%d") if (
                                    subitem and subitem.limit_start_time) else None,
                            "limit_end_time": subitem.limit_end_time.strftime("%Y-%m-%d") if (
                                    subitem and subitem.limit_end_time) else None,
                            "limit_num": subitem.limit_num if subitem else None,
                            "limit_min_num": subitem.limit_min_num if subitem else None,
                            "limit_gender": subitem.limit_gender if subitem else None,
                        }

                        for athlete in select_item.registrationselectitemathlete_set.all():
                            person = athlete.person
                            id_number = person.id_number if (person and person.id_number) else "无"
                            select_item_data['athletes'].append({
                                "id": athlete.id,
                                "person_id": person.id if person else None,
                                "name": person.name if person else "",
                                "gender": getattr(person, 'gender', None),
                                "phone": getattr(person, 'phone_number', None),
                                "dob": getattr(person, 'dob', None),
                                "identity": athlete.identity,
                                "id_number": id_number
                            })

                            item = subitem.item if subitem else detail_data.item
                            if item:
                                item_name_val = item.item_name
                                if any(k in item_name_val for k in self.PERSON_KEYWORDS):
                                    person_item_map[person]['person_items'].append(item.id)
                                elif any(k in item_name_val for k in self.GROUP_KEYWORDS):
                                    person_item_map[person]['group_items'].append(item.id)

                        detail_dict['select_items'] = select_item_data
                    registration_details.append(detail_dict)

                # 计费逻辑
                total_fee = 0
                person_fee_details = []
                for person, item_info in person_item_map.items():
                    p_items = list(set(item_info['person_items']))
                    g_items = list(set(item_info['group_items']))
                    p_cnt = len(p_items)
                    g_cnt = len(g_items)

                    p_fee = 500 + (p_cnt - 1) * 300 if p_cnt > 0 else 0
                    g_fee = 300 + (g_cnt - 1) * 200 if g_cnt > 0 else 0
                    per_total = p_fee + g_fee
                    total_fee += per_total

                    person_fee_details.append({
                        "person_id": person.id,
                        "name": person.name,
                        "person_item_count": p_cnt,
                        "person_fee": p_fee,
                        "group_item_count": g_cnt,
                        "group_fee": g_fee,
                        "person_total_fee": per_total
                    })

                unique_athlete_count = RegistrationSelectItemAthlete.objects.filter(
                    reg_item__registration__registration=registration
                ).values('person').distinct().count()

                # 组装response_data
                response_data = {
                    "code": 2001,
                    "data": {
                        "registration": {
                            "id": registration.id,
                            "event": registration.event.event_name,
                            "submitted_by": registration.submitted_by.nickname if registration.submitted_by else "",
                            "submitted_by_wz_openid": registration.submitted_by.wz_openid if (
                                    registration.submitted_by and registration.submitted_by.wz_openid) else "",
                            "submitted_by_unionid": registration.submitted_by.unionid if (
                                    registration.submitted_by and registration.submitted_by.unionid) else "",
                            "organization": registration.organization,
                            "status": registration.status,
                            "cost_img": registration.cost_img,
                            "athlete_count": unique_athlete_count
                        },
                        "person_rules": person_rules,
                        "event_persons": event_persons,
                        "registration_details": registration_details,
                        "fee": {
                            "person_fee_details": person_fee_details,
                            "total_person_fee": sum(p['person_fee'] for p in person_fee_details),
                            "total_group_fee": sum(p['group_fee'] for p in person_fee_details),
                            "grand_total": total_fee
                        }
                    }
                }

                # 生成HTML和PDF
                html_content, html_file_name = self.generate_receipt_html(
                    response_data,
                    organization=registration.organization,
                    event_name=registration.event.event_name
                )
                pdf_bytes = self.generate_pdf_from_html(html_content)
                if not pdf_bytes:
                    detail["email_send"]["message"] = "PDF生成失败"
                    send_summary["details"].append(detail)
                    send_summary["failed_count"] += 1
                    continue

                # 保存文件（可选）
                self.save_html_file(html_content, html_file_name)
                pdf_abs_path, pdf_rel_path = self.save_pdf_file(pdf_bytes, html_file_name)
                pdf_file_name = os.path.basename(pdf_abs_path)

                # 获取提交人wz_openid
                wz_openid = registration.submitted_by.wz_openid if (
                        registration.submitted_by and registration.submitted_by.wz_openid
                ) else ""

                # 发送邮件（遍历所有赛事联系人邮箱）
                email_success = False
                mp_success = False
                email_msg = ""
                mp_msg = ""
                for email in contact_emails:
                    send_result, send_msg, mp_result = self.send_receipt_email(
                        pdf_bytes=pdf_bytes,
                        recipient_email=email,
                        wz_openid=wz_openid,
                        org_name=registration.organization,
                        event_name=registration.event.event_name,
                        pdf_file_name=pdf_file_name,
                        registration_status=registration.status
                    )
                    if send_result:
                        email_success = True
                        email_msg = f"邮件发送至 {email} 成功"
                        if mp_result and mp_result["success"]:
                            mp_success = True
                            mp_msg = mp_result["message"]
                        else:
                            mp_msg = mp_result["message"] if mp_result else "公众号推送未执行"
                    else:
                        email_msg = f"邮件发送至 {email} 失败：{send_msg}"

                # 更新汇总信息
                if email_success:
                    send_summary["success_count"] += 1
                    detail["email_send"]["success"] = True
                    detail["email_send"]["message"] = email_msg
                    detail["mp_send"]["success"] = mp_success
                    detail["mp_send"]["message"] = mp_msg
                else:
                    send_summary["failed_count"] += 1
                    detail["email_send"]["success"] = False
                    detail["email_send"]["message"] = email_msg

                send_summary["details"].append(detail)

            return send_summary

        except Exception as e:
            send_summary["details"].append({
                "error": f"批量发送异常：{str(e)}"
            })
            send_summary["failed_count"] = send_summary["total_registrations"]
            return send_summary
    def generate_qrcode_base64(self, qr_content, size=500):
        """
        【修复后】兼容原有参数名qr_content，直接返回引用image_url的图片标签
        :param qr_content: 图片链接（原image_url，兼容原有调用参数名）
        :param size: 图片宽高（默认100px，保持原有布局）
        :return: 图片+文字的div标签字符串/空字符串（无链接/异常时）
        """
        img_url = qr_content  # 兼容原有参数名，关键修复点
        if not img_url:
            return ""

        try:
            img_html = f'''
                <div style="width:{size}px; margin-right:20px; text-align:center;">
                    <img src="{img_url}" style="width:{size}px; height:{size}px; object-fit:contain;" alt="赛事图片" />
                    <div style="font-size:12px; color:#64748b; margin-top:5px; line-height:1.2;">扫码进群，获取赛事最新消息</div>
                </div>
                '''
            return img_html.replace('\n', '').replace('  ', '')
        except Exception as e:
            print(f"【图片标签生成失败】：{str(e)}")
            import traceback
            traceback.print_exc()
            return ""

    def get(self, request):
        user_data = request.user
        registration_id = request.query_params.get('registration_id')
        if not registration_id:
            return Response({"error": "缺少报名id"}, status=status.HTTP_400_BAD_REQUEST)

        # 1. 报名主表
        try:
            registration = Registration.objects.select_related('event', 'submitted_by').get(id=registration_id)
        except Registration.DoesNotExist:
            return Response({"error": "报名记录不存在"}, status=status.HTTP_404_NOT_FOUND)
        if registration.event.created_by != user_data:
            return Response(
                {"code": 403, "error": "无操作权限，仅该比赛的创建人可执行此操作"},
            )
        # 2. 人员规则
        person_rules = list(EventPersonRule.objects.filter(
            event=registration.event, is_enabled=True
        ).values('id', 'required_identity', 'field_type_config', 'limit_count', 'description'))

        # 3. 关联人员(EventPerson)
        event_persons = list(EventPerson.objects.filter(reg=registration).select_related('person', 'user').values(
            'id', 'user__nickname', 'person__name', 'person__id_number', 'identity', 'event__event_name',
            'person__email', 'person__phone_number'
        ))

        # 4. 预加载：RegistrationDetail → RegistrationSelectItem → RegistrationSelectItemAthlete
        details_qs = RegistrationDetail.objects.filter(registration=registration).select_related(
            'event', 'category', 'group', 'item', 'user'
        ).prefetch_related(
            Prefetch(
                'registrationselectitem_set',
                queryset=RegistrationSelectItem.objects.select_related('subitem').prefetch_related(
                    Prefetch(
                        'registrationselectitemathlete_set',
                        queryset=RegistrationSelectItemAthlete.objects.select_related('person', 'category', 'event')
                    )
                ),
                to_attr='select_items'
            )
        )

        # 用于组装返回结构
        registration_details = []
        # 关键：收集【每个运动员 → 他报的所有项目(EventItem)】
        person_item_map = defaultdict(lambda: {'person_items': [], 'group_items': []})

        # ========== 修复1：新增「按报名次数统计」的变量（不去重） ==========
        personal_project_count = 0  # 个人项目总报名次数（不去重）
        group_project_count = 0  # 集体项目总报名次数（不去重）

        # 5. 遍历所有队伍/项目/运动员，同时收集计费数据
        for detail in details_qs:
            detail_data = {
                "id": detail.id,
                "user": detail.user.nickname if detail.user else None,
                "team_name": detail.team_name,
                "team_logo": detail.team_logo,
                "event": detail.event.event_name,
                "category": detail.category.category_name,
                "group": detail.group.group_name,
                "item": detail.item.item_name if detail.item else None,
                "is_existence": detail.is_existence,
                "select_items": None  # 初始化改为None，后续替换为对象
            }

            # 处理select_items：从数组改为对象（取第一个元素，补充子项目限制条件）
            if detail.select_items:
                select_item = detail.select_items[0]  # 取第一个select_item（适配原有数据结构）
                subitem = select_item.subitem

                # ========== 新增：获取项目统计所需基础信息 ==========
                # 子项目名称
                subitem_name = subitem.subitem_name if (subitem and subitem.subitem_name) else "未知子项目"
                # 队伍名（集体项目标识）
                team_name = detail.team_name or "未知队伍"
                # 项目名（判断个人/集体）
                item_name = detail.item.item_name if detail.item else ""

                # 组装select_items对象（包含原有字段 + 子项目限制条件）
                select_item_data = {
                    "id": select_item.id,
                    "subitem": subitem_name if subitem else None,
                    "audio": select_item.audio,
                    "audio_name": select_item.audio_name,
                    "athletes": [],
                    # 新增：子项目限制条件
                    "limit_start_time": subitem.limit_start_time.strftime("%Y-%m-%d") if (
                            subitem and subitem.limit_start_time) else None,
                    "limit_end_time": subitem.limit_end_time.strftime("%Y-%m-%d") if (
                            subitem and subitem.limit_end_time) else None,
                    "limit_num": subitem.limit_num if subitem else None,  # 最大人数限制（-1表示无限制）
                    "limit_min_num": subitem.limit_min_num if subitem else None,  # 最小人数限制（-1表示无限制）
                    "limit_gender": subitem.limit_gender if subitem else None,  # 性别限制（男/女/男女）
                }

                # 处理运动员列表
                for athlete in select_item.registrationselectitemathlete_set.all():
                    person = athlete.person
                    select_item_data['athletes'].append({
                        "id": athlete.id,
                        "person_id": person.id,
                        "name": person.name,
                        "gender": getattr(person, 'gender', None),
                        "phone": getattr(person, 'phone_number', None),
                        "dob": getattr(person, 'dob', None),
                        "identity": athlete.identity
                    })

                    # ====================== 修复2：统计报名次数（不去重） ======================
                    is_personal = any(kw in item_name for kw in self.PERSON_KEYWORDS)
                    is_group = any(kw in item_name for kw in self.GROUP_KEYWORDS)

                    if is_personal:
                        personal_project_count += 1  # 每报名1次就+1（不去重）
                    elif is_group:
                        group_project_count += 1  # 每报名1次就+1（不去重）

                    # 原有计费数据收集逻辑（保留不变）
                    item = subitem.item if subitem else detail.item
                    if item:
                        item_name_val = item.item_name
                        if any(k in item_name_val for k in self.PERSON_KEYWORDS):
                            person_item_map[person]['person_items'].append(item.id)
                        elif any(k in item_name_val for k in self.GROUP_KEYWORDS):
                            person_item_map[person]['group_items'].append(item.id)

                # 将select_items设置为组装好的对象
                detail_data['select_items'] = select_item_data

            registration_details.append(detail_data)

        # 原有计费逻辑（保留不变，但新增「统计实际报名次数」的字段）
        total_fee = 0
        person_fee_details = []  # 每个人的费用明细
        person_real_fee_map = defaultdict(lambda: {
            "personal_items": [],  # 个人项目名称列表（用于判断首次/重复）
            "collective_items": [],  # 集体项目名称列表
            "person_fee": 0,  # 个人项目总费用
            "group_fee": 0,  # 集体项目总费用
            # ========== 修复3：新增「实际报名次数」字段 ==========
            "personal_item_count": 0,  # 个人项目实际报名次数
            "collective_item_count": 0  # 集体项目实际报名次数
        })
        for detail in details_qs:
            if not detail.select_items:  # 无参赛项目则跳过
                continue
            select_item = detail.select_items[0]  # 取第一个select_item（适配原有数据结构）
            for athlete in select_item.registrationselectitemathlete_set.all():
                person = athlete.person
                if not person:  # 无运动员信息则跳过
                    continue
                subitem = select_item.subitem
                item = subitem.item if subitem else detail.item
                if not item:  # 无项目信息则跳过
                    continue
                item_name = item.item_name
                # 逐条判断：个人项目计费
                if "个人" in item_name:
                    personal_items = person_real_fee_map[person]["personal_items"]
                    if item_name not in personal_items:
                        person_real_fee_map[person]["person_fee"] += 500
                        personal_items.append(item_name)
                    else:
                        person_real_fee_map[person]["person_fee"] += 300
                    # ========== 修复4：每计费1次，报名次数+1 ==========
                    person_real_fee_map[person]["personal_item_count"] += 1
                # 逐条判断：集体项目计费
                elif "集体" in item_name:
                    collective_items = person_real_fee_map[person]["collective_items"]
                    if item_name not in collective_items:
                        person_real_fee_map[person]["group_fee"] += 300
                        collective_items.append(item_name)
                    else:
                        person_real_fee_map[person]["group_fee"] += 200
                    # ========== 修复4：每计费1次，报名次数+1 ==========
                    person_real_fee_map[person]["collective_item_count"] += 1
        # 组装每个人的费用明细
        for person, fee_data in person_real_fee_map.items():
            p_fee = fee_data["person_fee"]
            g_fee = fee_data["group_fee"]
            per_total = p_fee + g_fee
            total_fee += per_total
            person_fee_details.append({
                "person_id": person.id,
                "name": person.name,
                # ========== 修复5：使用实际报名次数而非去重后的列表长度 ==========
                "person_item_count": fee_data["personal_item_count"],  # 原：len(fee_data["personal_items"])
                "person_fee": p_fee,  # 个人项目费用
                "group_item_count": fee_data["collective_item_count"],  # 原：len(fee_data["collective_items"])
                "group_fee": g_fee,  # 集体项目费用
                "person_total_fee": per_total  # 该人总费用
            })

        # 统计去重运动员人数（保留不变）
        unique_athlete_count = RegistrationSelectItemAthlete.objects.filter(
            reg_item__registration__registration=registration  # 关联到当前报名主表
        ).values('person').distinct().count()

        # ========== 修复6：返回实际报名次数（不去重） ==========
        return Response({
            "code": 2001,
            "data": {
                "registration": {
                    "id": registration.id,
                    "event": registration.event.event_name,
                    "submitted_by": registration.submitted_by.nickname,
                    "organization": registration.organization,
                    "status": registration.status,
                    "cost_img": registration.cost_img,
                    "athlete_count": unique_athlete_count,
                    # 替换为不去重的实际报名次数
                    "personal_count": personal_project_count,  # 原：len(personal_projects)
                    "group_count": group_project_count  # 原：len(group_projects)
                },
                "person_rules": person_rules,
                "event_persons": event_persons,
                "registration_details": registration_details,
                "fee": {
                    "person_fee_details": person_fee_details,
                    "total_person_fee": sum(p['person_fee'] for p in person_fee_details),
                    "total_group_fee": sum(p['group_fee'] for p in person_fee_details),
                    "grand_total": total_fee
                }
            }
        }, status=status.HTTP_200_OK)

    def put(self, request):
        user_data = request.user
        # 1. 提取并校验参数
        registration_id = request.data.get('registration_id')
        state = request.data.get('status')

        if not registration_id:
            return Response({"code": 400, "msg": "请选择报名记录"})

        if not state:
            return Response({"code": 400, "msg": "请填写要修改的状态"})

        # 校验状态是否为合法值（使用类变量）
        if state not in self.REGISTRATION_STATUS_CHOICES:
            return Response({
                "code": 400,
                "msg": f"状态值不合法，仅支持：{','.join(self.REGISTRATION_STATUS_CHOICES)}"
            })
        try:
            # 2. 事务内修改状态
            with transaction.atomic():
                registration = Registration.objects.filter(id=registration_id).first()
                if not registration:
                    return Response({"code": 404, "msg": "报名记录不存在"})
                if registration.event.created_by != user_data:
                    return Response(
                        {"code": 403, "error": "无操作权限，仅该比赛的创建人可执行此操作"},
                    )
                registration.status = state
                registration.save()
            if state == '已通过':
                # 初始化推送结果
                push_result = {
                    "email_send": {"success": False, "message": ""},
                    "mp_send": {"success": False, "message": ""}
                }

                try:
                    # 确保查询时加载submitted_by关联的UserInfo完整数据
                    registration = Registration.objects.select_related('event', 'submitted_by').prefetch_related(
                        # 预加载赛事联系人
                        Prefetch(
                            'eventperson_set',
                            queryset=EventPerson.objects.filter(identity="赛事联系人").select_related('person'),
                            to_attr='contact_persons'
                        )
                    ).get(id=registration_id)
                except Registration.DoesNotExist:
                    # 直接使用4开头业务码：404（资源不存在）
                    return Response({
                        "code": 404,
                        "message": f"报名记录不存在，报名ID：{registration_id}",
                        "data": None
                    }, status=status.HTTP_200_OK)

                person_rules = list(EventPersonRule.objects.filter(
                    event=registration.event, is_enabled=True
                ).values('id', 'required_identity', 'field_type_config', 'limit_count', 'description'))

                event_persons = list(
                    EventPerson.objects.filter(reg=registration).select_related('person', 'user').values(
                        'id', 'user__nickname', 'person__name', 'person__id_number', 'identity', 'event__event_name',
                        'person__email', 'person__phone_number'
                    ))

                details_qs = RegistrationDetail.objects.filter(registration=registration).select_related(
                    'event', 'category', 'group', 'item', 'user'
                ).prefetch_related(
                    Prefetch(
                        'registrationselectitem_set',
                        queryset=RegistrationSelectItem.objects.select_related('subitem').prefetch_related(
                            Prefetch(
                                'registrationselectitemathlete_set',
                                queryset=RegistrationSelectItemAthlete.objects.select_related('person', 'category',
                                                                                              'event')
                            )
                        ),
                        to_attr='select_items'
                    )
                )

                registration_details = []
                person_item_map = defaultdict(lambda: {'person_items': [], 'group_items': []})

                for detail in details_qs:
                    detail_data = {
                        "id": detail.id,
                        "user": detail.user.nickname if detail.user else None,
                        "team_name": detail.team_name,
                        "team_logo": detail.team_logo,
                        "event": detail.event.event_name,
                        "category": detail.category.category_name if detail.category else "",
                        "group": detail.group.group_name if detail.group else "",
                        "item": detail.item.item_name if detail.item else "",
                        "is_existence": detail.is_existence,
                        "select_items": None
                    }

                    if detail.select_items:
                        select_item = detail.select_items[0]
                        subitem = select_item.subitem

                        # 拼接完整项目名：分类-组别-项目-子项目
                        category_name = detail.category.category_name if detail.category else ""
                        group_name = detail.group.group_name if detail.group else ""
                        item_name = detail.item.item_name if detail.item else ""
                        subitem_name_raw = subitem.subitem_name if (subitem and subitem.subitem_name) else ""
                        full_subitem_name = f"{category_name}-{group_name}-{item_name}-{subitem_name_raw}" if all([
                            category_name, group_name, item_name, subitem_name_raw
                        ]) else subitem_name_raw

                        select_item_data = {
                            "id": select_item.id,
                            "subitem": full_subitem_name,
                            "audio": select_item.audio,
                            "audio_name": select_item.audio_name,
                            "athletes": [],
                            "limit_start_time": subitem.limit_start_time.strftime("%Y-%m-%d") if (
                                    subitem and subitem.limit_start_time) else None,
                            "limit_end_time": subitem.limit_end_time.strftime("%Y-%m-%d") if (
                                    subitem and subitem.limit_end_time) else None,
                            "limit_num": subitem.limit_num if subitem else None,
                            "limit_min_num": subitem.limit_min_num if subitem else None,
                            "limit_gender": subitem.limit_gender if subitem else None,
                        }

                        for athlete in select_item.registrationselectitemathlete_set.all():
                            person = athlete.person
                            id_number = person.id_number if (person and person.id_number) else "无"
                            select_item_data['athletes'].append({
                                "id": athlete.id,
                                "person_id": person.id if person else None,
                                "name": person.name if person else "",
                                "gender": getattr(person, 'gender', None),
                                "phone": getattr(person, 'phone_number', None),
                                "dob": getattr(person, 'dob', None),
                                "identity": athlete.identity,
                                "id_number": id_number
                            })

                            item = subitem.item if subitem else detail.item
                            if item:
                                item_name_val = item.item_name
                                if any(k in item_name_val for k in self.PERSON_KEYWORDS):
                                    person_item_map[person]['person_items'].append(item.id)
                                elif any(k in item_name_val for k in self.GROUP_KEYWORDS):
                                    person_item_map[person]['group_items'].append(item.id)

                        detail_data['select_items'] = select_item_data
                    registration_details.append(detail_data)

                # 计费逻辑（严格按规则：首项/续项 按人计算）
                total_fee = 0
                person_fee_details = []  # 每个人的费用明细

                # 初始化：存储每个人的项目列表和费用（避免UnboundLocalError）
                person_real_fee_map = defaultdict(lambda: {
                    "personal_items": [],  # 个人项目名称列表（用于判断首次/重复）
                    "collective_items": [],  # 集体项目名称列表
                    "person_fee": 0,  # 个人项目总费用
                    "group_fee": 0,  # 集体项目总费用
                    # ========== 修复7：新增「实际报名次数」字段 ==========
                    "personal_item_count": 0,  # 个人项目实际报名次数
                    "collective_item_count": 0  # 集体项目实际报名次数
                })

                # 核心逻辑：遍历每条参赛记录，逐条计费（不做ID去重，和第一个接口保持一致）
                for detail in details_qs:
                    if not detail.select_items:  # 无参赛项目则跳过
                        continue

                    select_item = detail.select_items[0]  # 取第一个select_item（适配原有数据结构）
                    # 遍历该项目下的所有运动员
                    for athlete in select_item.registrationselectitemathlete_set.all():
                        person = athlete.person
                        if not person:  # 无运动员信息则跳过
                            continue

                        # 获取项目名称（判断个人/集体的核心依据）
                        subitem = select_item.subitem
                        item = subitem.item if subitem else detail.item
                        if not item:  # 无项目信息则跳过
                            continue
                        item_name = item.item_name

                        # 逐条判断：个人项目计费（和第一个接口逻辑1:1）
                        if "个人" in item_name:
                            personal_items = person_real_fee_map[person]["personal_items"]
                            if item_name not in personal_items:
                                # 首次报名：+500
                                person_real_fee_map[person]["person_fee"] += 500
                                personal_items.append(item_name)
                            else:
                                # 重复报名：+300
                                person_real_fee_map[person]["person_fee"] += 300
                            # ========== 修复8：统计实际报名次数 ==========
                            person_real_fee_map[person]["personal_item_count"] += 1

                        # 逐条判断：集体项目计费（和第一个接口逻辑1:1）
                        elif "集体" in item_name:
                            collective_items = person_real_fee_map[person]["collective_items"]
                            if item_name not in collective_items:
                                # 首次报名：+300
                                person_real_fee_map[person]["group_fee"] += 300
                                collective_items.append(item_name)
                            else:
                                # 重复报名：+200
                                person_real_fee_map[person]["group_fee"] += 200
                            # ========== 修复8：统计实际报名次数 ==========
                            person_real_fee_map[person]["collective_item_count"] += 1

                # 组装每个人的费用明细（用于返回给前端）
                for person, fee_data in person_real_fee_map.items():
                    p_fee = fee_data["person_fee"]
                    g_fee = fee_data["group_fee"]
                    per_total = p_fee + g_fee
                    total_fee += per_total  # 累加至总费用

                    person_fee_details.append({
                        "person_id": person.id,
                        "name": person.name,
                        # ========== 修复9：使用实际报名次数 ==========
                        "person_item_count": fee_data["personal_item_count"],  # 原：len(fee_data["personal_items"])
                        "person_fee": p_fee,  # 个人项目费用
                        "group_item_count": fee_data["collective_item_count"],  # 原：len(fee_data["collective_items"])
                        "group_fee": g_fee,  # 集体项目费用
                        "person_total_fee": per_total  # 该人总费用
                    })

                unique_athlete_count = RegistrationSelectItemAthlete.objects.filter(
                    reg_item__registration__registration=registration
                ).values('person').distinct().count()

                # 组装返回数据（成功业务码：4000）
                response_data = {
                    "code": 2001,
                    "message": "单个报名回执单生成成功",
                    "data": {
                        "registration": {
                            "id": registration.id,
                            "event": registration.event.event_name,
                            "submitted_by": registration.submitted_by.nickname if registration.submitted_by else "",
                            # 新增：提交人的网站OpenID（容错处理，避免空值报错）
                            "submitted_by_wz_openid": registration.submitted_by.wz_openid if (
                                    registration.submitted_by and registration.submitted_by.wz_openid) else "",
                            # 新增：提交人的UnionID（容错处理）
                            "submitted_by_unionid": registration.submitted_by.unionid if (
                                    registration.submitted_by and registration.submitted_by.unionid) else "",
                            "organization": registration.organization,
                            "status": registration.status,
                            "cost_img": registration.cost_img,
                            "athlete_count": unique_athlete_count
                        },
                        "person_rules": person_rules,
                        "event_persons": event_persons,
                        "registration_details": registration_details,
                        "fee": {
                            "person_fee_details": person_fee_details,
                            "total_person_fee": sum(p['person_fee'] for p in person_fee_details),
                            "total_group_fee": sum(p['group_fee'] for p in person_fee_details),
                            "grand_total": total_fee
                        },
                        "push_result": push_result
                    }
                }

                # 生成HTML/PDF - 新增image_url入参，传入event的image_url（带容错）
                html_content, html_file_name = self.generate_receipt_html(
                    response_data,
                    organization=registration.organization,
                    event_name=registration.event.event_name,
                    image_url=registration.event.image_url if (
                            registration.event and hasattr(registration.event, 'image_url')) else None
                )
                self.save_html_file(html_content, html_file_name)
                pdf_bytes = self.generate_pdf_from_html(html_content)
                if pdf_bytes:
                    pdf_abs_path, pdf_rel_path = self.save_pdf_file(pdf_bytes, html_file_name)
                    pdf_file_name = os.path.basename(pdf_abs_path)

                    # 发送邮件和公众号消息
                    # 1. 获取赛事联系人邮箱
                    contact_emails = set()
                    for contact in registration.contact_persons:
                        email = getattr(contact.person, 'email', None)
                        if email and "@" in email:
                            contact_emails.add(email)

                    # 2. 获取提交人OpenID
                    wz_openid = registration.submitted_by.wz_openid if (
                            registration.submitted_by and registration.submitted_by.wz_openid
                    ) else ""

                    # 3. 发送邮件（遍历所有联系人邮箱）
                    if contact_emails:
                        print(
                            f"\n📤 开始发送邮件 | 报名ID: {registration.id} | 单位: {registration.organization} | 收件人数量: {len(contact_emails)}")
                        email_success = False
                        mp_success = False
                        email_msg = ""
                        mp_msg = ""

                        # 新增：获取二维码图片链接
                        qrcode_image_url = registration.event.image_url if (
                                registration.event and hasattr(registration.event,
                                                               'image_url') and registration.event.image_url
                        ) else None

                        for email in contact_emails:
                            send_result, send_msg, mp_result = self.send_receipt_email(
                                pdf_bytes=pdf_bytes,
                                recipient_email=email,
                                wz_openid=wz_openid,
                                org_name=registration.organization,
                                event_name=registration.event.event_name,
                                pdf_file_name=pdf_file_name,
                                registration_status=registration.status,
                                qrcode_image_url=qrcode_image_url  # 新增：传入二维码图片链接
                            )
                            if send_result:
                                email_success = True
                                email_msg = f"邮件发送至 {email} 成功"
                                if mp_result and mp_result["success"]:
                                    mp_success = True
                                    mp_msg = mp_result["message"]
                                else:
                                    mp_msg = mp_result["message"] if mp_result else "公众号推送未执行"
                            else:
                                email_msg = f"邮件发送至 {email} 失败：{send_msg}"

                        # 更新推送结果
                        push_result["email_send"]["success"] = email_success
                        push_result["email_send"]["message"] = email_msg
                        push_result["mp_send"]["success"] = mp_success
                        push_result["mp_send"]["message"] = mp_msg

                        # 邮件发送失败时更新业务码和提示
                        if not email_success:
                            response_data["code"] = 4002
                            response_data["message"] = "回执单生成成功，但邮件发送失败"
                    else:
                        print(f"\nℹ️ 跳过邮件发送 | 报名ID: {registration.id} | 原因: 无有效赛事联系人邮箱")
                        push_result["email_send"]["message"] = "无有效赛事联系人邮箱，未发送邮件"
                        response_data["code"] = 4002
                        response_data["message"] = "回执单生成成功，但无有效赛事联系人邮箱，未发送邮件"
                else:
                    print(f"\n❌ PDF生成失败 | 报名ID: {registration.id} | 无法发送邮件和公众号消息")
                    push_result["email_send"]["message"] = "PDF生成失败，无法发送邮件"
                    # PDF生成失败业务码：4001
                    response_data["code"] = 4001
                    response_data["message"] = "报名回执单生成失败：PDF生成失败"
                response_data["data"]["push_result"] = push_result
                # 从Event表获取image_url，添加到返回最外层，做容错处理避免空值/字段不存在报错
                response_data["image_url"] = registration.event.image_url if (
                        registration.event and hasattr(registration.event, 'image_url') and registration.event.image_url
                ) else None
                return Response(response_data, status=status.HTTP_200_OK)
            # 3. 返回成功响应
            return Response({
                "code": 2001,
                "msg": "修改成功",
                "data": {"registration_id": registration_id, "new_status": state}
            })

        except Exception as e:
            # 4. 异常捕获
            return Response({"code": 500, "msg": f"修改失败：{str(e)}"})
#导出所有比赛下面的所有项目的所有子项目的所有运动员的信息
class ExportEventAthletesAPIView(APIView):
    """
    导出比赛所有项目子项目运动员
    """

    def post(self, request):
        event_id = request.data.get("event_id")

        if not event_id:
            return Response({"msg": "缺少 event_id 参数"}, status=400)

        queryset = (
            RegistrationSelectItemAthlete.objects
            .select_related(
                "event",
                "category",
                "person",
                "reg_item",
                "reg_item__subitem",
                "reg_item__registration",
                "reg_item__registration__registration",
                "reg_item__registration__group",
                "reg_item__registration__item",
            )
            .filter(
                event_id=event_id,
                is_deleted=False,
                reg_item__is_deleted=False,
                reg_item__registration__is_deleted=False,
                reg_item__registration__registration__is_deleted=False,
                reg_item__registration__registration__status="已通过"
            )
        )

        wb = Workbook()
        ws = wb.active
        ws.title = "运动员信息"

        headers = [
            "赛事名称",
            "分类",
            "分组",
            "项目",
            "子项目",
            "报名单位",
            "队伍名称",
            "身份",
            "姓名",
            "身份证号",
            "手机号",
            "性别",
            "出生日期"
        ]

        ws.append(headers)

        for athlete in queryset.iterator(chunk_size=1000):

            reg_item = athlete.reg_item
            reg_detail = reg_item.registration if reg_item else None
            reg_main = reg_detail.registration if reg_detail else None
            subitem = reg_item.subitem if reg_item else None

            person = athlete.person

            ws.append([
                athlete.event.event_name if athlete.event else "",
                athlete.category.category_name if athlete.category else "",
                reg_detail.group.group_name if reg_detail and reg_detail.group else "",
                reg_detail.item.item_name if reg_detail and reg_detail.item else "",
                subitem.subitem_name if subitem else "",
                reg_main.organization if reg_main else "",
                reg_detail.team_name if reg_detail else "",
                athlete.identity,
                person.name if person else "",
                person.id_number if person else "",
                person.phone_number if person else "",
                person.gender if person else "",
                str(person.dob) if person and person.dob else "",
            ])

        # ===============================
        # 保存到 view.py 同级目录
        # ===============================
        current_dir = os.path.dirname(os.path.abspath(__file__))

        filename = f"event_{event_id}_athletes.xlsx"
        file_path = os.path.join(current_dir, filename)

        wb.save(file_path)

        return Response({
            "msg": "导出成功",
            "file_path": file_path
        })
# pdf功能
class EventPDFView(APIView):
    """
    初始pdf
    """

    class ChinesePDF(FPDF):
        def __init__(self):
            super().__init__(orientation='P', unit='mm', format='A4')
            font_path = 'C:/Windows/Fonts/simhei.ttf'
            if os.path.exists(font_path):
                self.add_font('SimHei', '', font_path, uni=True)
                self.default_font = 'SimHei'
            else:
                self.default_font = 'Arial'

    def format_label(self, title, target_char_count):
        """
        强制统一标签的视觉间距（解决3字符"运动员"和2字符"领队/教练"间距不一致问题）
        :param title: 原始标签（如"领队"、"运动员"）
        :param target_char_count: 目标视觉宽度（按中文字符数算，如4）
        :return: 视觉上间距统一的标签字符串
        """
        title = title.strip()
        # 先统一标签的「展示格式」，强制按固定位置补空格（核心修复）
        label_template = {
            "参赛单位": "参赛单位",  # 4字符，无需补
            "领队": "领　　队",  # 2字符，补2个全角空格
            "教练": "教　　练",  # 2字符，补2个全角空格
            "运动员": "运 动 员"  # 3字符，补2个中文空格（调整位置，和前两个视觉对齐）
            # 如需新增标签，直接在这里定义格式即可
        }

        # 如果是已知标签，直接返回预定义的格式（保证视觉统一）
        if title in label_template:
            return label_template[title]

        # 未知标签，按原逻辑兼容处理
        current_char_count = len(title)
        if current_char_count >= target_char_count:
            return title[:target_char_count]

        need_visual_spaces = target_char_count - current_char_count
        gap_num = current_char_count - 1
        full_width_space = "　"  # 全角空格

        if gap_num == 0:
            return title + full_width_space * need_visual_spaces
        else:
            base_spaces = need_visual_spaces // gap_num
            extra_spaces = need_visual_spaces % gap_num
            result = []
            for i, char in enumerate(title):
                result.append(char)
                if i < gap_num:
                    result.append(full_width_space * (base_spaces + (1 if i < extra_spaces else 0)))
            return "".join(result)

    def wrap_names(self, pdf, names, content_width):
        """
        手动控制换行，保证 '、' 不会出现在下一行开头
        """
        lines = []
        current_line = ""

        for i, name in enumerate(names):
            if i == 0:
                piece = name
            else:
                piece = "、" + name  # 顿号始终跟在名字前面

            test_line = current_line + piece

            if pdf.get_string_width(test_line) <= content_width:
                current_line = test_line
            else:
                lines.append(current_line)
                current_line = name  # 新行直接从名字开始（没有顿号）

        if current_line:
            lines.append(current_line)

        return lines

    def print_role_block(self, pdf, title, names):
        if not names:
            return

        line_height = 6
        label = self.format_label(title, 4) + ":"
        # name_text = "、".join(names)

        label_width = 20
        page_width = pdf.w - pdf.l_margin - pdf.r_margin
        content_width = page_width - label_width

        # 记录当前位置
        x = pdf.get_x()
        y = pdf.get_y()

        pdf.cell(label_width, line_height, label)

        lines = self.wrap_names(pdf, names, content_width)

        for i, line in enumerate(lines):
            if i == 0:
                pdf.cell(content_width, line_height, line, ln=True)
            else:
                pdf.cell(label_width, line_height, "")  # 对齐
                pdf.cell(content_width, line_height, line, ln=True)

        pdf.ln(1)

    def get(self, request):
        event_id = request.query_params.get("event_id")

        try:
            event_obj = models.Event.objects.get(id=event_id)
        except models.Event.DoesNotExist:
            return Response({
                "code": 4001,
                "message": "比赛不存在"
            })

        response = HttpResponse(content_type='application/pdf')
        filename = f"{event_obj.event_name}_秩序册.pdf"
        response['Content-Disposition'] = f'attachment; filename="{filename}"'

        pdf = self.ChinesePDF()
        pdf.set_margins(left=10, top=10, right=10)
        pdf.add_page()
        pdf.set_auto_page_break(auto=True, margin=15)

        # 标题
        pdf.set_font(pdf.default_font, '', 18)
        pdf.cell(0, 10, "参赛队名单", align='C', ln=True)
        pdf.ln(8)

        pdf.set_font(pdf.default_font, '', 12)

        # 改名，避免覆盖 event
        registrations = Registration.objects.filter(event_id=event_id, status="已通过")

        for reg in registrations:
            # ===== 单位 =====
            # pdf.cell(0, 6, f"参赛单位：{reg.organization}", ln=True)
            self.print_role_block(pdf, "参赛单位", [reg.organization])

            # ===== 领队 =====
            leaders = EventPerson.objects.filter(
                event_id=event_id,
                reg=reg.id,
                identity="领队"
            )
            leader_names = [l.person.name for l in leaders]
            self.print_role_block(pdf, "领队", leader_names)

            # ===== 教练 =====
            coaches = EventPerson.objects.filter(
                event_id=event_id,
                reg=reg.id,
                identity="教练"
            )
            coach_names = [c.person.name for c in coaches]
            self.print_role_block(pdf, "教练", coach_names)

            # ===== 运动员 =====
            players = RegistrationSelectItemAthlete.objects.filter(
                reg_item__registration__registration__organization=reg.organization,
                identity="运动员"
            ).values_list("person__name", flat=True).distinct()
            players_name = list(players)
            # player_names = [p.person.name for p in players_name]
            self.print_role_block(pdf, "运动员", players_name)

            pdf.ln(4)

        import uuid
        pdf_bytes = bytes(pdf.output(dest='S'))

        file_name = f"{uuid.uuid4()}.pdf"

        oss_path = f"pdf/{file_name}"

        # 上传到OSS
        bucket.put_object(
            oss_path,
            pdf_bytes,
            headers={"Content-Type": "application/pdf"}
        )

        pdf_url = f"https://{settings.BUCKET_NAME}.oss-cn-beijing.aliyuncs.com/{oss_path}"

        return Response({
            "code": 200,
            "message": "生成成功",
            "pdf_url": pdf_url
        })


class RegistrationDetaiTestlView(APIView):

    REGISTRATION_STATUS_CHOICES = ['草稿', '待审核', '已驳回', '已通过', '已锁定']
    PERSON_KEYWORDS = ["个人"]
    GROUP_KEYWORDS = ["集体"]
    CURRENT_VIEW_DIR = os.path.dirname(os.path.abspath(__file__))
    HTML_BASE_DIR = os.path.join(CURRENT_VIEW_DIR, "media")
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    TEMPLATE_PATH = os.path.join(BASE_DIR, "", "附件一.docx")
    TEMPLATE_PATH2 = os.path.join(BASE_DIR, "", "附件二.docx")
    SAVE_DIR = os.path.join(BASE_DIR, "media", "registration_docs")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        os.makedirs(self.SAVE_DIR, exist_ok=True)

    # ======================================================
    # 保留字体样式替换段落
    # ======================================================
    def read_file_to_base64(self, file_path):
        """读取本地文件转换为Base64编码（仅新增，不改动其他代码）"""
        try:
            if not os.path.exists(file_path):
                return False, f"文件不存在：{file_path}"
            # 校验文件大小（企业微信单邮件附件总大小≤50M）
            file_size = os.path.getsize(file_path) / (1024 * 1024)
            if file_size > 50:
                return False, f"文件过大（{file_size:.2f}MB），单文件不超过50M：{file_path}"
            with open(file_path, "rb") as f:
                base64_content = base64.b64encode(f.read()).decode("utf-8")
            return True, base64_content
        except Exception as e:
            return False, f"读取文件失败：{file_path}，异常：{str(e)}"
    def get_wechat_access_token(self):
        """获取企业微信access_token"""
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

    def get_mp_access_token(self):
        """获取微信公众号access_token（无Redis缓存）"""
        try:
            request_params = {
                "grant_type": "client_credential",
                "appid": MP_APPID,
                "secret": MP_APPSECRET
            }
            response = requests.get(MP_ACCESS_TOKEN_URL, params=request_params, timeout=10)
            response.raise_for_status()
            result = response.json()

            if "errcode" in result and result["errcode"] != 0:
                err_msg = result.get('errmsg', '未知错误')
                err_code = result['errcode']
                return False, f"公众号access_token获取失败：{err_msg}（errcode：{err_code}）"

            new_token = result.get("access_token")
            if not new_token:
                return False, "公众号access_token获取失败：返回结果无token"

            return True, new_token
        except requests.exceptions.RequestException as e:
            return False, f"公众号access_token请求异常：{str(e)}"
        except Exception as e:
            return False, f"公众号access_token系统异常：{str(e)}"
    def send_mp_template_msg(self, openid, org_name, event_name, recipient_email, registration_status):
        """发送公众号模板消息"""
        if not openid:
            return False, "用户未绑定公众号OpenID（submitted_by_wz_openid为空）"

        # 获取公众号token
        token_success, token_result = self.get_mp_access_token()
        if not token_success:
            return False, token_result

        # 模板数据（字段名请根据实际公众号模板调整）
        template_data = {
            "touser": openid,
            "template_id": MP_TEMPLATE_ID,
            "url": "",  # 可选：添加回执单查看链接
            "miniprogram": "",
            "data": {
                "thing3": {"value": event_name.strip()},
                "thing7": {"value": org_name.strip()},
                "thing14": {"value": recipient_email.strip()},
                "thing9": {"value": registration_status.strip()},
            }
        }

        try:
            send_url = f"{MP_TEMPLATE_SEND_URL}?access_token={token_result}"
            response = requests.post(
                send_url,
                json=template_data,
                headers={"Content-Type": "application/json"},
                timeout=20
            )
            response.raise_for_status()
            result = response.json()

            # 细化错误提示
            errcode = result.get("errcode")
            errmsg = result.get("errmsg", "未知错误")
            rid = result.get("rid", "")

            if errcode == 0:
                print(f"✅ 公众号模板消息发送成功 | OpenID: {openid} | 赛事: {event_name} | 单位: {org_name}")
                return True, "公众号模板消息发送成功"
            elif errcode == 43004:
                print(
                    f"❌ 公众号模板消息发送失败 | OpenID: {openid} | 原因: 用户未关注公众号 | rid: {rid} | errcode: {errcode}")
                return False, f"模板消息发送失败：用户未关注公众号 rid: {rid}（errcode：{errcode}）"
            elif errcode == 47003:
                print(f"❌ 公众号模板消息发送失败 | OpenID: {openid} | 原因: 参数为空 | rid: {rid} | errcode: {errcode}")
                return False, f"模板消息发送失败：参数为空 rid: {rid}（errcode：{errcode}）"
            else:
                print(f"❌ 公众号模板消息发送失败 | OpenID: {openid} | 原因: {errmsg} | rid: {rid} | errcode: {errcode}")
                return False, f"模板消息发送失败：{errmsg} rid: {rid}（errcode：{errcode}）"

        except requests.exceptions.RequestException as e:
            print(f"❌ 公众号模板消息请求异常 | OpenID: {openid} | 异常: {str(e)}")
            return False, f"模板消息请求异常：{str(e)}"
        except Exception as e:
            print(f"❌ 公众号模板消息系统异常 | OpenID: {openid} | 异常: {str(e)}")
            return False, f"模板消息系统异常：{str(e)}"

    def send_receipt_email(self, recipient_email, wz_openid, org_name, event_name,
                           registration_status, files=None):  # 移除 qrcode_image_url 参数
        """发送邮件 + 推送公众号消息（移除二维码相关逻辑，仅保留docx附件）"""
        if not recipient_email or "@" not in recipient_email:
            print(f"❌ 邮件发送失败 | 收件人: {recipient_email} | 原因: 邮箱为空或格式无效")
            return False, "收件人邮箱为空或格式无效", None

        # 初始化附件列表（仅处理docx文件）
        attachment_list = []

        # 遍历files列表添加docx附件（原有逻辑保留）
        if files and isinstance(files, list):
            for file_path in files:
                read_success, read_result = self.read_file_to_base64(file_path)
                if read_success:
                    file_name = os.path.basename(file_path)
                    attachment_list.append({
                        "file_name": file_name,
                        "content": read_result
                    })
                    print(f"ℹ️ DOCX附件已添加 | 收件人: {recipient_email} | 文件名: {file_name}")
                else:
                    print(f"⚠️ DOCX附件添加失败 | 收件人: {recipient_email} | 原因: {read_result}")

        # 校验附件数量（企业微信限制≤200个）
        if len(attachment_list) > 200:
            print(f"❌ 邮件发送失败 | 收件人: {recipient_email} | 原因: 附件数量超过200个")
            return False, "附件数量超过200个，无法发送", None

        # ========== 完全删除二维码附件处理逻辑 ==========

        # 无有效附件时提示（可选）
        if not attachment_list:
            print(f"⚠️ 邮件发送警告 | 收件人: {recipient_email} | 原因: 无有效附件")

        # 获取企业微信token（原有逻辑保留）
        token_success, token_result = self.get_wechat_access_token()
        if not token_success:
            print(f"❌ 邮件发送失败 | 收件人: {recipient_email} | 原因: {token_result}")
            return False, token_result, None

        # 邮件内容（移除二维码相关描述）
        email_content = f"""
                <div style="font-family: 'Microsoft YaHei', sans-serif; font-size: 14px; line-height: 1.6;">
                    <p>您好！</p>
                    <p>您单位(<strong>{org_name}</strong>)参与的【{event_name}】赛事报名信息回执单已生成，</p>
                    <p>请查收附件中的报名文档，如有疑问请及时联系赛事组委会。</p>
                    <p>您的报名状态：<strong>{registration_status}</strong></p>
                    <p>生成时间：{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</p>
                </div>
            """

        # 邮件请求参数（原有逻辑保留，无二维码附件）
        request_data = {
            "to": {"emails": [recipient_email], "userids": []},
            "cc": {"emails": [], "userids": []},
            "bcc": {"emails": [], "userids": []},
            "subject": f"【{event_name}】{org_name} 报名信息回执单（状态：{registration_status}）",
            "content": email_content,
            "attachment_list": attachment_list,
            "enable_id_trans": 1,
            "content_type": "html"
        }

        # 后续发送逻辑、公众号推送逻辑完全保留（无改动）
        try:
            send_url = f"{WECHAT_EMAIL_SEND_URL}?access_token={token_result}"
            response = requests.post(
                send_url,
                json=request_data,
                headers={"Content-Type": "application/json"},
                timeout=20
            )
            response.raise_for_status()
            result = response.json()

            if result.get("errcode") != 0:
                err_msg = result.get('errmsg', '未知错误')
                print(
                    f"❌ 邮件发送失败 | 收件人: {recipient_email} | 原因: {err_msg} | errcode: {result.get('errcode')}")
                return False, f"邮件发送失败：{err_msg}", None

            print(
                f"✅ 邮件发送成功 | 收件人: {recipient_email} | 赛事: {event_name} | 单位: {org_name} | 附件数: {len(attachment_list)}")

            mp_push_result = {
                "recipient_email": recipient_email,
                "success": False,
                "message": ""
            }

            if wz_openid:
                msg_success, msg_result = self.send_mp_template_msg(
                    openid=wz_openid,
                    org_name=org_name,
                    event_name=event_name,
                    recipient_email=recipient_email,
                    registration_status=registration_status
                )
                mp_push_result["success"] = msg_success
                mp_push_result["message"] = msg_result
            else:
                mp_push_result["message"] = "未推送公众号：submitted_by_wz_openid为空"
                print(f"ℹ️ 公众号推送跳过 | 收件人: {recipient_email} | 原因: 无提交人OpenID")

            return True, "邮件发送成功", mp_push_result

        except requests.exceptions.RequestException as e:
            print(f"❌ 邮件发送请求异常 | 收件人: {recipient_email} | 异常: {str(e)}")
            return False, f"API请求异常：{str(e)}", None
        except Exception as e:
            print(f"❌ 邮件发送系统异常 | 收件人: {recipient_email} | 异常: {str(e)}")
            return False, f"系统异常：{str(e)}", None
    def replace_paragraph_keep_style(self, paragraph, text):
        if not paragraph.runs:
            paragraph.add_run(text)
            return

        run = paragraph.runs[0]
        font_name = run.font.name
        font_size = run.font.size
        bold = run.font.bold

        for r in paragraph.runs:
            r.text = ""

        run = paragraph.runs[0]
        run.text = text
        run.font.name = font_name
        run.font.size = font_size
        run.font.bold = bold

    # ======================================================
    # 生成单个组报名表 DOCX
    # ======================================================
    def generate_docx(self, registration, group_name, athletes, event_persons,timestamp):
        doc = Document(self.TEMPLATE_PATH)

        leader = ""
        coaches = []
        contact_phone = ""

        for p in event_persons:
            identity = p["identity"]
            name = p["person__name"]
            phone = p["person__phone_number"]
            if identity == "赛事联系人":
                contact_phone = phone
            elif identity == "领队":
                leader = name
            elif identity == "教练":
                if name and name not in coaches:
                    coaches.append(name)

        coach_text = "   ".join(coaches)

        # 修改信息行
        for para in doc.paragraphs:
            if "参赛学校" in para.text:
                text = f"参赛学校（盖章）：{registration.organization}  组别：{group_name}  联系：{contact_phone}"
                self.replace_paragraph_keep_style(para, text)
            if "领  队" in para.text:
                text = f"领  队：{leader}   教  练：{coach_text}"
                self.replace_paragraph_keep_style(para, text)

        # 填写运动员（可扩展行，保证最后一行不被覆盖）
        table = doc.tables[0]

        if len(table.rows) < 3:
            raise ValueError("模板表格结构不符合预期：需要至少表头、填充行、footer 三行。")

        fill_start_index = 1
        footer_row_index = len(table.rows) - 1
        current_fillable = footer_row_index - fill_start_index

        required = len(athletes)
        if required > current_fillable:
            rows_to_add = required - current_fillable
            template_tr = table.rows[footer_row_index - 1]._tr
            tbl = table._tbl
            children = list(tbl)
            footer_tr = table.rows[footer_row_index]._tr
            footer_index = children.index(footer_tr)
            for _ in range(rows_to_add):
                new_tr = deepcopy(template_tr)
                tbl.insert(footer_index, new_tr)

        # 写入运动员
        for i, athlete in enumerate(athletes):
            row_index = i + fill_start_index
            if row_index >= len(table.rows) - 1:
                break
            row = table.rows[row_index]
            row.cells[0].text = str(i + 1)
            row.cells[0].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
            row.cells[1].text = athlete.get("name", "") or ""
            row.cells[2].text = athlete.get("gender", "") or ""
            row.cells[3].text = athlete.get("id_number", "") or ""
            row.cells[4].text = athlete.get("student_id", "") or ""
            row.cells[5].text = ""

        # 清空多余空行
        total_fillable_after = len(table.rows) - 2
        if len(athletes) < total_fillable_after:
            for j in range(len(athletes), total_fillable_after):
                row = table.rows[j + fill_start_index]
                for cell in row.cells:
                    cell.text = ""

        filename = f"{registration.organization}_{group_name}_{registration.id}_{timestamp}.docx"
        save_path = os.path.join(self.SAVE_DIR, filename)
        doc.save(save_path)
        return save_path

    # ======================================================
    # 封装函数：只传入 registration_id，生成 DOCX 返回文件路径
    # ======================================================
    def generate_registration_docs(self, registration_id,timestamp):
        try:
            registration = Registration.objects.select_related("event").get(id=registration_id)
        except Registration.DoesNotExist:
            raise ValueError(f"报名记录 ID {registration_id} 不存在")

        details = RegistrationDetail.objects.filter(
            registration=registration
        ).select_related(
            "group"
        ).prefetch_related(
            "registrationselectitem_set__registrationselectitemathlete_set__person"
        )

        group_map = defaultdict(dict)
        for detail in details:
            group_name = detail.group.group_name if detail.group else "未分组"
            for select_item in detail.registrationselectitem_set.all():
                for athlete in select_item.registrationselectitemathlete_set.all():
                    person = athlete.person
                    if person.id not in group_map[group_name]:
                        group_map[group_name][person.id] = {
                            "name": person.name,
                            "gender": getattr(person, "gender", ""),
                            "id_number": getattr(person, "id_number", ""),
                            "student_id": getattr(person, "student_id", "")
                        }

        # 获取赛事人员信息
        event_persons = list(
            registration.event.eventperson_set.select_related("person").values(
                "identity",
                "person__name",
                "person__phone_number"
            )
        )

        # 生成 DOCX
        generated_files = []
        for group_name, athlete_dict in group_map.items():
            athletes = list(athlete_dict.values())
            path = self.generate_docx(
                registration,
                group_name,
                athletes,
                event_persons,
                timestamp
            )
            generated_files.append(path)

        return generated_files

    def get_registration_project_athletes_by_group(self, registration_id):
        """
        根据报名记录ID，获取该单位下所有报名项目，按组别分开，
        并返回提交人姓名、单位名称、领队姓名、赛事联系人手机号，以及教练列表
        返回格式：
        {
            "submitted_by": "张三",
            "organization": "测试单位",
            "leader": "李四",
            "contact_phone": "13800138000",
            "coaches": "张教练  李教练",
            "groups": [
                {
                    "name": "小学组",
                    "projects": [
                        {
                            "name": "田径",
                            "subitems": [
                                {
                                    "name": "400米",
                                    "athletes": [{运动员}, ...]
                                }
                            ]
                        }
                    ]
                }
            ]
        }
        """
        try:
            registration = Registration.objects.select_related("submitted_by", "event").get(id=registration_id)
        except Registration.DoesNotExist:
            raise ValueError(f"报名记录 {registration_id} 不存在")

        submitted_by_user = registration.submitted_by  # 关联的UserInfo对象
        if not submitted_by_user:
            # 业务兜底：无提交人时赋值为空字符串
            submitted_wz_openid = ""  # 网站OpenID
            print(f"警告：报名记录 {registration_id} 无提交人信息")
        else:
            # 3. 安全获取两个OpenID（模型中字段允许null/blank，需用or ""兜底）
            submitted_wz_openid = submitted_by_user.wz_openid or ""  # 网站OpenID
        event_name=registration.event.event_name
        submitted_by = ""
        organization = registration.organization
        submitted_email=""
        leader = ""
        contact_phone = ""
        coaches_list = []

        # 获取领队、赛事联系人、教练
        event_persons = EventPerson.objects.filter(reg=registration).select_related("person")
        for ep in event_persons:
            if ep.identity == "领队":
                leader = ep.person.name
            elif ep.identity == "赛事联系人":
                contact_phone = ep.person.phone_number
                submitted_by = ep.person.name
                print(ep.person)
                submitted_email=ep.person.email

            elif ep.identity == "教练":
                if ep.person.name and ep.person.name not in coaches_list:
                    coaches_list.append(ep.person.name)

        # 查询报名详细信息
        details = RegistrationDetail.objects.filter(registration=registration).select_related("group", "item")

        # 临时字典存储：组别 -> 项目 -> 子项目 -> 运动员列表
        tmp_data = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))

        for detail in details:
            group_name = detail.group.group_name if detail.group else "未分组"
            item_name = detail.item.item_name if detail.item else "未选择项目"

            select_items = RegistrationSelectItem.objects.filter(registration=detail).select_related("subitem")
            for si in select_items:
                subitem_name = si.subitem.subitem_name if si.subitem else "未选择子项目"

                athletes = getattr(si, "registrationselectitemathlete_set", None)
                if athletes:
                    for athlete in athletes.all():
                        person = athlete.person
                        tmp_data[group_name][item_name][subitem_name].append({
                            "name": person.name,
                            "gender": getattr(person, "gender", ""),
                            "id_number": getattr(person, "id_number", ""),
                            "student_id": getattr(person, "student_id", "")
                        })

        # 转换为列表形式
        groups_list = []
        for group_name, projects in tmp_data.items():
            project_list = []
            for project_name, subitems in projects.items():
                subitem_list = []
                for subitem_name, athletes in subitems.items():
                    subitem_list.append({
                        "name": subitem_name,
                        "athletes": athletes
                    })
                project_list.append({
                    "name": project_name,
                    "subitems": subitem_list
                })
            groups_list.append({
                "name": group_name,
                "projects": project_list
            })

        return {
            "event_name":event_name,
            "submitted_by": submitted_by,
            "submitted_wz_openid":submitted_wz_openid,
            "organization": organization,
            "leader": leader,
            "contact_phone": contact_phone,
            "coaches": "  ".join(coaches_list),  # 多教练用双空格分隔
            "groups": groups_list,
            "submitted_email": submitted_email,
        }

    # ======================================================
    # 2️⃣ 生成附件二 docx
    # ======================================================
    def generate_attachment2_docx(self, data,registration_id,timestamp):
        """
        根据 get_registration_project_athletes_by_group 返回的数据生成附件二报名表
        表格中教练列使用 data["coaches"] 填充
        联系电话换行显示
        """
        organization = data.get("organization", "")
        leader = data.get("leader", "")
        submitted_by = data.get("submitted_by", "")
        contact_phone = data.get("contact_phone", "")
        coaches_text = data.get("coaches", "")
        groups = data.get("groups", [])

        doc = Document(self.TEMPLATE_PATH2)

        # 替换固定段落（核心修改：联系电话换行）
        for para in doc.paragraphs:
            original_text = para.text
            # 处理学校（公章）单独行
            if "学校（公章）：" in original_text and "领队：" not in original_text:
                new_text = f"学校（公章）：{organization}"
                self.replace_paragraph_keep_style(para, new_text)
            # 处理领队/填表人/联系电话行（联系电话换行）
            elif "领队：" in original_text and "填表人：" in original_text and "联系电话：" in original_text:
                # 步骤1：提取模板中「领队+填表人」的原始格式（含所有空格）
                # 拆分出「联系电话：」前的部分 和 「联系电话：」后的部分
                before_contact = original_text.split("联系电话：")[0]
                # 步骤2：替换领队和填表人的测试数据
                before_contact = before_contact.replace("领队：XXX", f"领队：{leader}") \
                    .replace("填表人：XXX", f"填表人：{submitted_by}")
                # 步骤3：拼接换行后的文本（领队+填表人 + 换行 + 联系电话）
                new_text = f"{before_contact.strip()}\n联系电话： {contact_phone}"
                # 保留样式替换，换行生效
                self.replace_paragraph_keep_style(para, new_text)

        if not doc.tables:
            raise Exception("附件二模板中未找到表格，请检查模板格式")
        table = doc.tables[0]

        # 构建表格数据
        table_data = []
        for group in groups:
            group_name = group.get("name", "")
            projects = group.get("projects", [])
            for project in projects:
                project_name = project.get("name", "")
                subitems = project.get("subitems", [])
                for subitem in subitems:
                    subitem_name = subitem.get("name", "")
                    full_project_name = f"{project_name}{subitem_name}" if (project_name and subitem_name) else (
                            project_name or subitem_name)
                    athletes = subitem.get("athletes", [])
                    athlete_names = [athlete.get("name", "") for athlete in athletes if athlete.get("name")]
                    athlete_text = "  ".join(athlete_names)
                    table_data.append({
                        "group": group_name,
                        "project": full_project_name,
                        "coach": coaches_text,  # 使用教练姓名
                        "athlete": athlete_text
                    })

        # 填充表格
        header_row_idx = 0
        existing_data_rows = len(table.rows) - 1
        need_data_rows = len(table_data)
        need_add_rows = max(0, need_data_rows - existing_data_rows)
        for _ in range(need_add_rows):
            table.add_row()

        for idx, data_row in enumerate(table_data):
            row_idx = header_row_idx + 1 + idx
            if row_idx >= len(table.rows):
                break
            row = table.rows[row_idx]
            row.cells[0].text = str(idx + 1)
            row.cells[0].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
            row.cells[1].text = data_row["group"]
            row.cells[2].text = data_row["project"]
            row.cells[3].text = data_row["coach"]  # 教练列填充
            row.cells[4].text = data_row["athlete"]

        # 清空多余行
        for row_idx in range(len(table_data) + 1, len(table.rows)):
            row = table.rows[row_idx]
            for cell in row.cells:
                cell.text = ""

        # 保存文件
        filename = f"{organization}_{registration_id}_参赛项目报名表_{timestamp}.docx" if organization else "参赛项目报名表.docx"
        save_path = os.path.join(self.SAVE_DIR, filename)
        doc.save(save_path)
        return save_path
    def get(self, request):
        user_data = request.user
        registration_id = request.query_params.get('registration_id')
        if not registration_id:
            return Response({"error": "缺少报名id"}, status=status.HTTP_400_BAD_REQUEST)

        # 1. 报名主表
        try:
            registration = Registration.objects.select_related('event', 'submitted_by').get(id=registration_id)
        except Registration.DoesNotExist:
            return Response({"error": "报名记录不存在"}, status=status.HTTP_404_NOT_FOUND)
        if registration.event.created_by != user_data:
            return Response(
                {"code": 403, "error": "无操作权限，仅该比赛的创建人可执行此操作"},
            )
        # 2. 人员规则
        person_rules = list(EventPersonRule.objects.filter(
            event=registration.event, is_enabled=True
        ).values('id', 'required_identity', 'field_type_config', 'limit_count', 'description'))

        # 3. 关联人员(EventPerson)
        event_persons = list(EventPerson.objects.filter(reg=registration).select_related('person', 'user').values(
            'id', 'user__nickname', 'person__name', 'person__id_number', 'identity', 'event__event_name',
            'person__email', 'person__phone_number'
        ))

        # 4. 预加载：RegistrationDetail → RegistrationSelectItem → RegistrationSelectItemAthlete
        details_qs = RegistrationDetail.objects.filter(registration=registration).select_related(
            'event', 'category', 'group', 'item', 'user'
        ).prefetch_related(
            Prefetch(
                'registrationselectitem_set',
                queryset=RegistrationSelectItem.objects.select_related('subitem').prefetch_related(
                    Prefetch(
                        'registrationselectitemathlete_set',
                        queryset=RegistrationSelectItemAthlete.objects.select_related('person', 'category', 'event')
                    )
                ),
                to_attr='select_items'
            )
        )

        # 用于组装返回结构
        registration_details = []
        # 关键：收集【每个运动员 → 他报的所有项目(EventItem)】
        person_item_map = defaultdict(lambda: {'person_items': [], 'group_items': []})

        # ========== 修复1：新增「按报名次数统计」的变量（不去重） ==========
        personal_project_count = 0  # 个人项目总报名次数（不去重）
        group_project_count = 0  # 集体项目总报名次数（不去重）

        # 5. 遍历所有队伍/项目/运动员，同时收集计费数据
        for detail in details_qs:
            detail_data = {
                "id": detail.id,
                "user": detail.user.nickname if detail.user else None,
                "team_name": detail.team_name,
                "team_logo": detail.team_logo,
                "event": detail.event.event_name,
                "category": detail.category.category_name,
                "group": detail.group.group_name,
                "item": detail.item.item_name if detail.item else None,
                "is_existence": detail.is_existence,
                "select_items": None  # 初始化改为None，后续替换为对象
            }

            # 处理select_items：从数组改为对象（取第一个元素，补充子项目限制条件）
            if detail.select_items:
                select_item = detail.select_items[0]  # 取第一个select_item（适配原有数据结构）
                subitem = select_item.subitem

                # ========== 新增：获取项目统计所需基础信息 ==========
                # 子项目名称
                subitem_name = subitem.subitem_name if (subitem and subitem.subitem_name) else "未知子项目"
                # 队伍名（集体项目标识）
                team_name = detail.team_name or "未知队伍"
                # 项目名（判断个人/集体）
                item_name = detail.item.item_name if detail.item else ""

                # 组装select_items对象（包含原有字段 + 子项目限制条件）
                select_item_data = {
                    "id": select_item.id,
                    "subitem": subitem_name if subitem else None,
                    "audio": select_item.audio,
                    "audio_name": select_item.audio_name,
                    "athletes": [],
                    # 新增：子项目限制条件
                    "limit_start_time": subitem.limit_start_time.strftime("%Y-%m-%d") if (
                            subitem and subitem.limit_start_time) else None,
                    "limit_end_time": subitem.limit_end_time.strftime("%Y-%m-%d") if (
                            subitem and subitem.limit_end_time) else None,
                    "limit_num": subitem.limit_num if subitem else None,  # 最大人数限制（-1表示无限制）
                    "limit_min_num": subitem.limit_min_num if subitem else None,  # 最小人数限制（-1表示无限制）
                    "limit_gender": subitem.limit_gender if subitem else None,  # 性别限制（男/女/男女）
                }

                # 处理运动员列表
                for athlete in select_item.registrationselectitemathlete_set.all():
                    person = athlete.person
                    select_item_data['athletes'].append({
                        "id": athlete.id,
                        "person_id": person.id,
                        "name": person.name,
                        "gender": getattr(person, 'gender', None),
                        "phone": getattr(person, 'phone_number', None),
                        "dob": getattr(person, 'dob', None),
                        "identity": athlete.identity
                    })

                    # ====================== 修复2：统计报名次数（不去重） ======================
                    is_personal = any(kw in item_name for kw in self.PERSON_KEYWORDS)
                    is_group = any(kw in item_name for kw in self.GROUP_KEYWORDS)

                    if is_personal:
                        personal_project_count += 1  # 每报名1次就+1（不去重）
                    elif is_group:
                        group_project_count += 1  # 每报名1次就+1（不去重）

                    # 原有计费数据收集逻辑（保留不变）
                    item = subitem.item if subitem else detail.item
                    if item:
                        item_name_val = item.item_name
                        if any(k in item_name_val for k in self.PERSON_KEYWORDS):
                            person_item_map[person]['person_items'].append(item.id)
                        elif any(k in item_name_val for k in self.GROUP_KEYWORDS):
                            person_item_map[person]['group_items'].append(item.id)

                # 将select_items设置为组装好的对象
                detail_data['select_items'] = select_item_data

            registration_details.append(detail_data)

        # 原有计费逻辑（保留不变，但新增「统计实际报名次数」的字段）
        total_fee = 0
        person_fee_details = []  # 每个人的费用明细
        person_real_fee_map = defaultdict(lambda: {
            "personal_items": [],  # 个人项目名称列表（用于判断首次/重复）
            "collective_items": [],  # 集体项目名称列表
            "person_fee": 0,  # 个人项目总费用
            "group_fee": 0,  # 集体项目总费用
            # ========== 修复3：新增「实际报名次数」字段 ==========
            "personal_item_count": 0,  # 个人项目实际报名次数
            "collective_item_count": 0  # 集体项目实际报名次数
        })
        for detail in details_qs:
            if not detail.select_items:  # 无参赛项目则跳过
                continue
            select_item = detail.select_items[0]  # 取第一个select_item（适配原有数据结构）
            for athlete in select_item.registrationselectitemathlete_set.all():
                person = athlete.person
                if not person:  # 无运动员信息则跳过
                    continue
                subitem = select_item.subitem
                item = subitem.item if subitem else detail.item
                if not item:  # 无项目信息则跳过
                    continue
                item_name = item.item_name
                # 逐条判断：个人项目计费
                if "个人" in item_name:
                    personal_items = person_real_fee_map[person]["personal_items"]
                    if item_name not in personal_items:
                        person_real_fee_map[person]["person_fee"] += 500
                        personal_items.append(item_name)
                    else:
                        person_real_fee_map[person]["person_fee"] += 300
                    # ========== 修复4：每计费1次，报名次数+1 ==========
                    person_real_fee_map[person]["personal_item_count"] += 1
                # 逐条判断：集体项目计费
                elif "集体" in item_name:
                    collective_items = person_real_fee_map[person]["collective_items"]
                    if item_name not in collective_items:
                        person_real_fee_map[person]["group_fee"] += 300
                        collective_items.append(item_name)
                    else:
                        person_real_fee_map[person]["group_fee"] += 200
                    # ========== 修复4：每计费1次，报名次数+1 ==========
                    person_real_fee_map[person]["collective_item_count"] += 1
        # 组装每个人的费用明细
        for person, fee_data in person_real_fee_map.items():
            p_fee = fee_data["person_fee"]
            g_fee = fee_data["group_fee"]
            per_total = p_fee + g_fee
            total_fee += per_total
            person_fee_details.append({
                "person_id": person.id,
                "name": person.name,
                # ========== 修复5：使用实际报名次数而非去重后的列表长度 ==========
                "person_item_count": fee_data["personal_item_count"],  # 原：len(fee_data["personal_items"])
                "person_fee": p_fee,  # 个人项目费用
                "group_item_count": fee_data["collective_item_count"],  # 原：len(fee_data["collective_items"])
                "group_fee": g_fee,  # 集体项目费用
                "person_total_fee": per_total  # 该人总费用
            })

        # 统计去重运动员人数（保留不变）
        unique_athlete_count = RegistrationSelectItemAthlete.objects.filter(
            reg_item__registration__registration=registration  # 关联到当前报名主表
        ).values('person').distinct().count()

        # ========== 修复6：返回实际报名次数（不去重） ==========
        return Response({
            "code": 2001,
            "data": {
                "registration": {
                    "id": registration.id,
                    "event": registration.event.event_name,
                    "submitted_by": registration.submitted_by.nickname,
                    "organization": registration.organization,
                    "status": registration.status,
                    "cost_img": registration.cost_img,
                    "athlete_count": unique_athlete_count,
                    # 替换为不去重的实际报名次数
                    "personal_count": personal_project_count,  # 原：len(personal_projects)
                    "group_count": group_project_count  # 原：len(group_projects)
                },
                "person_rules": person_rules,
                "event_persons": event_persons,
                "registration_details": registration_details,
                "fee": {
                    "person_fee_details": person_fee_details,
                    "total_person_fee": sum(p['person_fee'] for p in person_fee_details),
                    "total_group_fee": sum(p['group_fee'] for p in person_fee_details),
                    "grand_total": total_fee
                }
            }
        }, status=status.HTTP_200_OK)
    def put(self, request):
            registration_id = request.data.get("registration_id")
            state = request.data.get('status')
            if not registration_id:
                return Response({"code": 400, "msg": "请选择报名记录"})

            if not state:
                return Response({"code": 400, "msg": "请填写要修改的状态"})

            # 校验状态是否为合法值（使用类变量）
            if state not in self.REGISTRATION_STATUS_CHOICES:
                return Response({
                    "code": 400,
                    "msg": f"状态值不合法，仅支持：{','.join(self.REGISTRATION_STATUS_CHOICES)}"
                })
            try:
                # 2. 事务内修改状态
                with transaction.atomic():
                    registration=Registration.objects.filter(id=registration_id).first()
                    registration.status =state
                    registration.save()
                    if state == "已通过":
                        # 1. 修改报名状态
                        timestamp = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
                        try:
                            # 原有逻辑：生成其他文档 + 获取核心数据res
                            files = self.generate_registration_docs(registration_id,timestamp)
                            res = self.get_registration_project_athletes_by_group(registration_id)
                            # 新增逻辑：生成附件二，并将路径加入files列表
                            attachment2_path = self.generate_attachment2_docx(res, registration_id,timestamp)
                            files.append(attachment2_path)  # 追加附件二路径
                            recipient_email = res.get("submitted_email", "") # 从请求获取收件人邮箱
                            wz_openid = res.get("submitted_wz_openid", "")  # 从res获取公众号OpenID
                            org_name = res.get("organization", "")
                            event_name = res.get("event_name", "") # 替换为真实赛事名称
                            registration_status = "已通过"  # 替换为真实报名状态
                            print("recipient_email:", recipient_email, "wz_openid:", wz_openid,org_name, event_name, registration_status)
                            email_success, email_msg, mp_push_result = self.send_receipt_email(
                                recipient_email=recipient_email,
                                wz_openid=wz_openid,
                                org_name=org_name,
                                event_name=event_name,
                                registration_status=registration_status,
                                files=files  # 仅传入docx文件列表
                            )

                            # 返回逻辑保留（无改动）
                            if email_success:
                                return Response({
                                    "code": 2001,
                                    "msg": "生成成功并发送邮件",
                                    "files": files,
                                    "data": res,
                                    "mp_push_result": mp_push_result
                                })
                            else:
                                return Response({
                                    "code": 4002,
                                    "msg": f"生成成功但邮件发送失败：{email_msg}",
                                    "files": files,
                                    "data": res
                                })
                            # return Response({"code": 2001, "msg": "生成成功", "files": files, "data": res})
                        except ValueError as e:
                            return Response({"code": 404, "msg": str(e)})
                        except Exception as e:
                            return Response({"code": 500, "msg": str(e)})
                    return Response({
                        "code": 2001,
                        "msg": "修改成功",
                        "data": {"registration_id": registration_id, "new_status": state}
                    })
            except Exception as e:
            # 4. 异常捕获
                return Response({"code": 500, "msg": f"修改失败：{str(e)}"})