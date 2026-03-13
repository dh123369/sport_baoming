from django.db import models

from django.db import models
from django.contrib.auth.models import User


class ActiveManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().filter(is_deleted=False)


class BaseModel(models.Model):
    created_at = models.DateTimeField(verbose_name='创建时间', auto_now_add=True)
    updated_at = models.DateTimeField(verbose_name='更新时间', auto_now=True)
    is_deleted = models.BooleanField(verbose_name='是否删除', default=False)

    objects = ActiveManager()
    all_objects = models.Manager()

    class Meta:
        abstract = True


# 平台用户表
class UserInfo(BaseModel):
    nickname = models.CharField('昵称', max_length=64, blank=True, null=True)
    phone = models.CharField('手机号', max_length=20, blank=True, null=True)
    avatar = models.CharField('头像', max_length=255, blank=True, null=True)
    email = models.EmailField('邮箱', blank=True, null=True)
    wz_openid = models.CharField('网站OpenID', max_length=64, blank=True, null=True)
    gzh_openid = models.CharField('公众号OpenID', max_length=64, blank=True, null=True)
    unionid = models.CharField('UnionID', max_length=64, blank=True, null=True)
    name_type = models.CharField('权限类型', max_length=16, default='认证用户', blank=True, null=True)
    status = models.CharField('状态', max_length=16, default='正常')

    class Meta:
        db_table = 'UserInfo'
        verbose_name = '平台用户'
        verbose_name_plural = verbose_name


# UnionID映射表
class UnionIDMap(BaseModel):
    wz_openid = models.CharField('网站OpenID', max_length=64, blank=True, null=True)
    gzh_openid = models.CharField('公众号OpenID', max_length=64, blank=True, null=True)
    unionid = models.CharField('UnionID', max_length=64, blank=True, null=True)

    class Meta:
        db_table = 'UnionIDMap'
        verbose_name = 'UnionID映射表'
        verbose_name_plural = verbose_name


# 人员表
class Person(BaseModel):
    name = models.CharField('姓名', max_length=128)
    id_number = models.CharField('身份证号', max_length=50, blank=True, null=True)
    student_id=models.CharField('学籍号', max_length=128, blank=True, null=True)
    phone_number = models.CharField('手机号', max_length=20, blank=True, null=True)
    email = models.CharField('邮箱',max_length=128, blank=True, null=True)
    gender = models.CharField('性别', max_length=16, blank=True, null=True)
    dob = models.CharField('出生日期',max_length=128, blank=True, null=True)
    event = models.ForeignKey('Event', on_delete=models.CASCADE, verbose_name='比赛', related_name='persons')
    identity = models.CharField('身份', max_length=20)

    class Meta:
        db_table = 'person'
        verbose_name = '人员'
        verbose_name_plural = verbose_name


# 用户-人员关系表
class UserPerson(BaseModel):
    userinfo = models.ForeignKey(UserInfo, on_delete=models.CASCADE, verbose_name='用户')
    person = models.ForeignKey(Person, on_delete=models.CASCADE, verbose_name='人员')
    relation_type = models.CharField('关系类型', max_length=32, choices=[('self', '本人'), ('manager', '管理')])

    class Meta:
        db_table = 'user_person'
        verbose_name = '用户人员关系'
        verbose_name_plural = verbose_name
        unique_together = ('userinfo', 'person')


# 比赛主表
class Event(BaseModel):
    created_by = models.ForeignKey(UserInfo, on_delete=models.CASCADE, verbose_name='创建人')
    event_name = models.CharField('比赛名称', max_length=128)
    undertake_info = models.TextField('承办方信息', blank=True, null=True)
    organizer_info = models.TextField('举办方信息', blank=True, null=True)
    sponsor_info = models.TextField('赞助方信息', blank=True, null=True)
    contact_name = models.CharField('联系人姓名', max_length=128)
    start_end_time = models.CharField('比赛时间段', max_length=255, blank=True, null=True)
    contact_info = models.CharField('联系方式', max_length=255, blank=True, null=True)
    registration_start_time = models.CharField('报名开始时间', max_length=255, blank=True, null=True)
    registration_end_time = models.CharField('报名结束时间', max_length=255, blank=True, null=True)
    event_category = models.CharField('比赛分类', max_length=32, choices=[('校园', '校园'), ('社会', '社会')])
    event_poster = models.TextField('宣传图')
    event_location = models.CharField('比赛地点', max_length=255)
    event_description = models.TextField('比赛介绍')
    status = models.CharField('状态', max_length=16, default="草稿")  # 草稿、发布、进行中、结束、暂停、取消、审核中、审核通过、审核驳回、锁定
    payment_code=models.TextField('收款码图片', blank=True, null=True)
    image_url=models.TextField('图片地址', blank=True, null=True)
    is_carousel=models.BooleanField('是否轮播', default=False)
    is_home=models.BooleanField('是否首页', default=False)

    class Meta:
        db_table = 'event'
        verbose_name = '比赛'
        verbose_name_plural = verbose_name

#比赛类型表
class EventCategory(BaseModel):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, verbose_name='比赛', related_name='categories')
    category_name = models.CharField('分类名称', max_length=128)
    description = models.TextField('分类介绍', blank=True, null=True)

    class Meta:
        db_table = 'event_category'
        verbose_name = '比赛类型'
        verbose_name_plural = verbose_name

#比赛分类规则
class EventPersonRule(BaseModel):
    # 1. 人员身份枚举（可根据你的业务扩展）
    IDENTITY_CHOICES = [('队长', '队长'),('领队', '领队'),  ('运动员', '运动员'), ('教练', '教练'),
                        ('裁判', '裁判'),('随从裁判', '随从裁判'),('工作人员', '工作人员'), ]
    # 2. 人员信息字段枚举（对应Person表的字段）
    PERSON_FIELD_CHOICES = [('name', '姓名'), ('id_number', '身份证号'), ('phone_number', '手机号'), ('email', '邮箱'),
                            ('gender', '性别'), ('dob', '出生日期'), ]
    event = models.ForeignKey('Event', on_delete=models.CASCADE, verbose_name='比赛', related_name='person_rules')
    # category = models.ForeignKey(EventCategory, on_delete=models.CASCADE, verbose_name='分类', related_name='person_rules')
    # 核心规则字段
    required_identity = models.CharField('必须的身份', max_length=32, choices=IDENTITY_CHOICES)
    field_type_config = models.JSONField('字段填写类型配置',
                                         help_text='格式示例：[{name:name,type:string},...]',blank=True, null=True)
    limit_count = models.IntegerField('限制数量', help_text='限制该分类下的人员数量，0表示不限制')
    is_enabled = models.BooleanField('是否启用规则', default=True)
    description = models.TextField('规则描述', blank=True, null=True, help_text='补充说明该规则的适用场景')

    class Meta:
        db_table = 'event_person_rule'
        verbose_name = '比赛报名人员规则'
# 比赛分组表
class EventGroup(BaseModel):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, verbose_name='比赛', related_name='groups')
    category = models.ForeignKey(EventCategory, on_delete=models.CASCADE, verbose_name='分类', related_name='groups')
    group_name = models.CharField('分组名称', max_length=128)
    description = models.TextField('分组介绍', blank=True, null=True)

    class Meta:
        db_table = 'event_group'
        verbose_name = '比赛分组'
        verbose_name_plural = verbose_name
# 比赛项目表
class EventItem(BaseModel):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, verbose_name='比赛', related_name='items')
    category = models.ForeignKey(EventCategory, on_delete=models.CASCADE, verbose_name='分类', related_name='items')
    group = models.ForeignKey(EventGroup, on_delete=models.CASCADE, verbose_name='分组', related_name='items')
    item_name = models.CharField('项目名称', max_length=128)
    description = models.TextField('项目介绍', blank=True, null=True)

    class Meta:
        db_table = 'event_item'
        verbose_name = '比赛项目'
        verbose_name_plural = verbose_name
# 比赛子项目表
class EventSubItem(BaseModel):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, verbose_name='比赛', related_name='subitems')
    category = models.ForeignKey(EventCategory, on_delete=models.CASCADE, verbose_name='分类', related_name='subitems')
    group = models.ForeignKey(EventGroup, on_delete=models.CASCADE, verbose_name='分组', related_name='subitems')
    item = models.ForeignKey(EventItem, on_delete=models.CASCADE, verbose_name='项目', related_name='subitems')
    subitem_name = models.CharField('子项目名称', max_length=128)
    description = models.TextField('子项目介绍', blank=True, null=True)
    limit_start_time = models.DateTimeField('限制开始时间', blank=True, null=True)
    limit_end_time = models.DateTimeField('限制结束时间', blank=True, null=True)
    limit_num = models.IntegerField('限制最大人数',default=-1)
    limit_min_num=models.IntegerField('限制最小人数',default=-1)
    limit_gender = models.CharField('限制性别', max_length=16,blank=True, null=True,
                                    choices=[('男', '男'), ('女', '女'), ('男女', '男女')])

    class Meta:
        db_table = 'event_subitem'
        verbose_name = '比赛子项目'
        verbose_name_plural = verbose_name
# 报名主表-比赛报名记录
class Registration(BaseModel):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, verbose_name='比赛')
    submitted_by = models.ForeignKey(UserInfo, on_delete=models.CASCADE, verbose_name='提交人')
    organization = models.CharField('报名单位', max_length=128)
    status = models.CharField('报名状态', max_length=16,
                              choices=[('草稿', '草稿'), ('待审核', '待审核'),
                                       ('已驳回', '已驳回'), ('已通过', '已通过'), ('已锁定', '已锁定')])
    cost_img=models.TextField('缴费凭证', blank=True, null=True)

    class Meta:
        db_table = 'registration'
        verbose_name = '报名主表'
        verbose_name_plural = verbose_name
# 报名队伍表
class RegistrationDetail(BaseModel):
    user = models.ForeignKey(UserInfo, on_delete=models.CASCADE, verbose_name='用户')
    registration = models.ForeignKey(Registration, on_delete=models.CASCADE, verbose_name='报名记录')
    event = models.ForeignKey(Event, on_delete=models.CASCADE, verbose_name='外健比赛信息表')
    category = models.ForeignKey(EventCategory, on_delete=models.CASCADE, verbose_name='分类')
    group = models.ForeignKey(EventGroup, on_delete=models.CASCADE, verbose_name='比赛分组-甲组、乙组、丙组')
    item = models.ForeignKey(EventItem, on_delete=models.CASCADE,
                             verbose_name='比赛项目-田径、篮球、足球、网球、羽毛球、乒乓球、其他', blank=True, null=True)
    is_existence=models.BooleanField('是否存在子类', default=True)
    team_name = models.CharField('队伍名称', max_length=255)
    team_logo = models.CharField('队徽', max_length=255, blank=True, null=True)

    class Meta:
        db_table = 'registration_detail'
        verbose_name = '报名详细信息'
        verbose_name_plural = verbose_name
# 报名队伍与比赛与项目关联表
class RegistrationSelectItem(BaseModel):
    user = models.ForeignKey(UserInfo, on_delete=models.CASCADE, verbose_name='用户')
    registration = models.ForeignKey(RegistrationDetail, on_delete=models.CASCADE, verbose_name='报名基础信息-队伍')
    subitem = models.ForeignKey(EventSubItem, on_delete=models.CASCADE, verbose_name='比赛子项目-田径（400米）',
                                blank=True, null=True)
    audio=models.TextField('音频文件', blank=True, null=True)
    audio_name=models.CharField('音频文件名称', max_length=255, blank=True, null=True)

    class Meta:
        db_table = 'registration_select_item'
        verbose_name = '报名选择项目'
        verbose_name_plural = verbose_name
# 比赛项目与用户与队伍-教练关联表
class EventPerson(BaseModel):
    user = models.ForeignKey(UserInfo, on_delete=models.CASCADE, verbose_name='提交用户')
    event = models.ForeignKey(Event, on_delete=models.CASCADE, verbose_name='比赛')
    person = models.ForeignKey(Person, on_delete=models.CASCADE, verbose_name='人员')
    reg = models.ForeignKey(Registration, on_delete=models.CASCADE,
                                 verbose_name='外键-比赛主表关联表')
    identity = models.CharField('身份', max_length=11)
    class Meta:
        db_table = 'EventPerson'
        verbose_name = '比赛教练关联表'
        verbose_name_plural = verbose_name
#比赛项目与用户与队伍-子项目关联表
class RegistrationSelectItemAthlete(BaseModel):
    user = models.ForeignKey(UserInfo, on_delete=models.CASCADE, verbose_name='提交用户')
    event = models.ForeignKey(Event, on_delete=models.CASCADE, verbose_name='比赛')
    category = models.ForeignKey(EventCategory, on_delete=models.CASCADE, verbose_name='分类')
    person = models.ForeignKey(Person, on_delete=models.CASCADE, verbose_name='人员')
    reg_item = models.ForeignKey(RegistrationSelectItem, on_delete=models.CASCADE,
                                 verbose_name='外键-报名队伍与比赛与项目关联表')
    identity = models.CharField('身份', max_length=11)
    class Meta:
        db_table = 'RegistrationSelectItemAthlete'
        verbose_name = '比赛运动员关联表'
        verbose_name_plural = verbose_name
#用户比赛收藏
class UserEventCollection(BaseModel):
    user = models.ForeignKey(UserInfo, on_delete=models.CASCADE, verbose_name='用户')
    event = models.ForeignKey(Event, on_delete=models.CASCADE, verbose_name='比赛')
    class Meta:
        db_table = 'user_event_collection'
        verbose_name = '用户比赛收藏'
        verbose_name_plural = verbose_name

#比赛密钥
class EventKey(BaseModel):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, verbose_name='比赛')
    key = models.CharField('密钥', max_length=255)
    end_time = models.DateTimeField('截止时间')
    class Meta:
        db_table = 'event_key'
        verbose_name = '比赛密钥'
        verbose_name_plural = verbose_name


# 审核记录表
class AuditRecord(models.Model):
    target_type = models.CharField('审核对象类型', max_length=32)
    target_id = models.IntegerField('对象ID')
    auditor = models.ForeignKey(UserInfo, on_delete=models.CASCADE, verbose_name='审核人')
    result = models.CharField('结果', max_length=16, choices=[('approved', '通过'), ('rejected', '驳回')])
    comments = models.TextField('审核意见')
    audit_time = models.DateTimeField('审核时间', auto_now_add=True)

    class Meta:
        db_table = 'audit_record'
        verbose_name = '审核记录'
        verbose_name_plural = verbose_name


# 轮播图表
class CarouselBanner(BaseModel):
    title = models.CharField('主标题', max_length=128)
    subtitle = models.CharField('副标题', max_length=256, blank=True, null=True)
    image = models.ImageField('轮播图片', upload_to='carousel/')
    link = models.URLField('跳转链接', blank=True, null=True)
    sort = models.IntegerField('排序值', default=0)
    status = models.CharField('状态', max_length=16, default='开启')

    class Meta:
        db_table = 'carousel_banner'
        verbose_name = '轮播图'
        verbose_name_plural = verbose_name


# 用户Token存储表
class UserProToken(models.Model):
    student = models.ForeignKey(UserInfo, on_delete=models.CASCADE, verbose_name='学生id',
                                related_name='UserProTo')
    current_token = models.CharField(max_length=255, blank=True, null=True)
    cid = models.CharField(verbose_name='用户cid', max_length=64, blank=True, null=True)
    user_ip = models.CharField(verbose_name='ip', max_length=64, blank=True, null=True)
    joined_at = models.DateTimeField(auto_now_add=True)  # 登入时间

    class Meta:
        db_table = 'UserProToken'
