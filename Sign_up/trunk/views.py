# 生成验证码
import datetime
import hashlib
import json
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

# 微信公众好
import requests
import xmltodict
from django.contrib.auth.hashers import check_password
from django.core.cache import cache
from django.core.exceptions import ObjectDoesNotExist
from django.db import transaction, IntegrityError
from django.db.models import Count, Prefetch, Q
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

# cos密钥
# 认证信息
# 权限控制
from . import models
from . import serializers
from .auth import MyThrottlingIP
from .models import Event, EventCategory, EventGroup, EventItem, EventSubItem

jwt_payload_handler = api_settings.JWT_PAYLOAD_HANDLER
jwt_encode_handler = api_settings.JWT_ENCODE_HANDLER

#Cos桶密钥
class MomentAPIView(APIView):
    """COSf临时密钥生成"""
    def get(self, request, *args, **kwargs):
        global datas
        user_obj = models.UserInfo.objects.get(student_id=request.user.id)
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
        appid = 'wxa5ee736f8bc46f51'
        secret = '1419a8c336ceaeb7c633a4aafaff0454'
        url = f'https://api.weixin.qq.com/sns/oauth2/access_token?appid={appid}&secret={secret}&code={code}&grant_type=authorization_code'
        # 修正：微信该接口要求GET请求，原POST会获取失败
        response = requests.get(url)
        datas = response.json()
        # 返回完整数据，包含openid、unionid（若有），方便后续存储
        return datas
    # 获取微信token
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
            "subject": "健行校园 | 邮箱登录验证码",
            "content": f"""
    <div style='font-family:Arial,Helvetica,sans-serif; max-width:600px; margin:auto; padding:20px; border:1px solid #e5e5e5; border-radius:10px; background:#f9fafb;'>
        <h2 style='color:#2b6cb0; margin-bottom:10px;'>健行校园 · 邮箱登录验证码</h2>
        <p>您好，</p>
        <p>您正在登录 <strong>健行校园 App</strong> </p>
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
        # try:
        #     user = models.UserInfo.objects.get(id=2)
        # except models.UserInfo.DoesNotExist:
        #     return Response({"code": 2002, "message": "用户不存在"})
        # datas = self.Token(user, cid, ip)
        # return Response(datas)
        # 获取Redis连接
        if code:
            # 1. 获取微信返回的完整数据（openid + unionid 等）
            wx_data = self.WxLogin(code)
            wz_openid = wx_data.get('openid')
            unionid = wx_data.get('unionid')  # 提取UnionID（若微信返回）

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
                # 4. 不存在用户：执行自动注册逻辑（核心修改点，适配UserInfo模型）
                # 4.1 创建新的UserInfo实例，填充模型对应字段
                user = models.UserInfo(
                    wz_openid=wz_openid,
                    nickname=f"微信用户_{wz_openid[-6:]}",  # 生成默认昵称（模型中是nickname字段）
                    unionid=unionid,  # 存储UnionID（若有）
                    # 其他字段使用模型默认值（status='正常'，name_type='认证用户'）
                )
                # 4.2 保存新用户到数据库
                user.save()

                # 4.3 可选：同步创建UnionID映射记录（完善数据完整性）
                if unionid:
                    models.UnionIDMap.objects.update_or_create(
                        unionid=unionid,
                        defaults={'wz_openid': wz_openid}
                    )

                # 4.4 注册完成后，复用登录逻辑，返回一致格式的数据
                datas = self.Token(user, cid, ip)
                return Response(datas)
        if email:
            user = models.UserInfo.objects.get(email=email)
            datas = self.Token(user, cid, ip)
            return Response(datas)
            # if captcha:
                # redis_conn = get_redis_connection("default")
                # key = f"email_code:{email}"
                # real_code = redis_conn.get(key)
                # if not real_code:
                #     return Response({"code": 4003, "msg": "验证码已过期，请重新获取"})
                # real_code = real_code.decode("utf-8")
                # print(real_code, captcha)
                # if real_code == captcha:
                #     user = models.UserInfo.objects.get(email=email)
                #     datas = self.Token(user, cid, ip)
                #     return Response(datas)
                # else:
                #     return Response({"code": 4004, "msg": "验证码不正确"})
            # code = self.get_email_code(email)
            # access_token = self.get_access_wx_token()
            # result = self.send_email(code, access_token, email)
            # return Response({"code": 2001, "msg": "验证码已发送至邮箱"})
        else:
            return Response({"code": 4002, "msg": "参数错误"})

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
        return Response({"code": 2001, "message": "获取成功", "data": serializer.data})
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
        return Response({"code": 2001, "message": "获取成功", "data": serializer.data})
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
        # 1. 获取并校验前端传递的过滤参数
        event_id = request.query_params.get('event_id')
        category_id = request.query_params.get('category_id')

        # 参数校验：如果传递了参数，必须是整数，无则为None
        try:
            event_id = int(event_id) if event_id else None
            category_id = int(category_id) if category_id else None
        except ValueError:
            return Response(
                {"error": "event_id和category_id必须为整数"},
                status=status.HTTP_400_BAD_REQUEST
            )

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
        return Response({"code": 2001, "groups": result})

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
        qs = models.Event.objects.filter(
            is_deleted=False,
            status="发布"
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


# 比赛报名第一步---创建基本信息（表Registration）
class RegistrationAPIView(APIView):
    """
    比赛报名第一步：创建 / 获取当前用户在该比赛下的报名主记录
    """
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
            submitted_by=user
        ).exclude(status__in=['rejected']).order_by('-id').first()
        if reg:
            return Response({
                "id": reg.id,
                "event": reg.event_id,
                "organization": reg.organization,
                "status": reg.status
            })
        # ② 新建草稿报名
        reg = models.Registration.objects.create(
            event_id=event_id,
            submitted_by=user,
            organization=organization,
            status='draft'
        )
        return Response({
            "code": 2001,
            "message": "创建成功",
            "id": reg.id,
            "event": reg.event_id,
            "organization": reg.organization,
            "status": reg.status
        })


# 比赛报名第二步---创建队伍信息（）
class RegistrationDetailAPIView(APIView):
    """
    比赛报名第二步：创建 / 获取队伍信息
    """
    def get(self, request):
        user = request.user
        registration_id = request.query_params.get("registration_id")
        if not registration_id:
            return Response({"code":4001,"error": "请传入 registration_id"}, status=400)

        qs = models.RegistrationDetail.objects.filter(
            is_deleted=False,
            user=user,
            registration_id=registration_id
        ).order_by("-id")

        serializer = serializers.RegistrationDetailTeamSerializer(qs, many=True)
        return Response(serializer.data)

    def post(self, request):
        user = request.user
        data = request.data
        registration_id = data.get("registration")
        team_name = data.get("team_name")
        team_logo = data.get("team_logo")
        if not registration_id or not team_name:
            return Response({"code":4001,"error": "registration 和 team_name 必填"}, status=400)

        reg = models.Registration.objects.filter(
            id=registration_id,
            submitted_by=user,
            is_deleted=False
        ).first()
        if not reg:
            return Response({"code":400,"error": "报名主记录不存在"}, status=404)

        # 防止重复创建同名队伍
        if models.RegistrationDetail.objects.filter(
                is_deleted=False,
                registration=reg,
                team_name=team_name
        ).exists():
            return Response({"code":400,"error": "该队伍已存在"}, status=400)
        team = models.RegistrationDetail.objects.create(
            user=user,
            registration=reg,
            event=reg.event,
            team_name=team_name,
            team_logo=team_logo
        )
        return Response({
            "code": 2001,
            "msg": "队伍创建成功",
            "id": team.id,
            "team_name": team.team_name
        })


# 比赛报名创建---创建领队、教练、等信息-单独接口()
class PersonCreateAPIView(APIView):
    def post(self, request):
        data = request.data
        if models.Person.objects.filter(id_number=data.get("id_number")).exists():
            return Response({"code":400,"error": "该身份证号已存在"}, status=400)
        person = models.Person.objects.create(
            name=data.get("name"),
            id_number=data.get("id_number"),
            phone_number=data.get("phone_number"),
            email=data.get("email"),
            gender=data.get("gender"),
            dob=data.get("dob")
        )
        return Response({
            "code": 2001,
            "id": person.id,
            "name": person.name
        })

# 比赛报名第三步---创建项目信息（）
class RegistrationSelectItemAPIView(APIView):
    def post(self, request):
        pass
# 比赛报名第四步---创建教练、领队、随队裁判信息（）
# 比赛报名第五步---创建子项目信息（）
# 比赛报名第六步---创建报名人员信息（）
