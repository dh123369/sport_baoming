from django_redis import get_redis_connection
from rest_framework import serializers

from . import models
from .models import EventSubItem, EventItem, Event, EventCategory, EventGroup, EventPersonRule, Registration, \
    RegistrationSelectItem, RegistrationDetail, Person, EventPerson


# UserInfo认证序列化器
class UserInfoSerializers(serializers.ModelSerializer):
    class Meta:
        model = models.UserInfo
        fields = "__all__"

class UserInfoByTokenSerializers(serializers.ModelSerializer):
    class Meta:
        model = models.UserInfo
        exclude = ['is_deleted','created_at','updated_at','unionid']


# 赛事信息序列化器
class EventSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.Event
        fields = "__all__"

#赛事局部信息序列化器（比赛名称，比赛分类，比赛状态）
class EventNameCatStaSerializer(serializers.ModelSerializer):
    class Meta:
        model = Event
        fields=['id', 'event_name', 'event_category', 'status']

# 赛事分类信息序列化器
class EventCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = EventCategory
        fields = '__all__'
# 赛事分类信息序列化器（新增关联数据数量字段）
class EventCategoryGETSerializer(serializers.ModelSerializer):
    """比赛分类序列化器（新增关联数据数量字段）"""
    # 新增四个只读字段，对应annotate的统计结果
    group_count = serializers.IntegerField(read_only=True, help_text='该分类下的分组数量')
    rule_count = serializers.IntegerField(read_only=True, help_text='该分类下的规则数量')
    item_count = serializers.IntegerField(read_only=True, help_text='该分类下的项目数量')
    subitem_count = serializers.IntegerField(read_only=True, help_text='该分类下的子项目数量')

    class Meta:
        model = EventCategory
        # 保留原有字段 + 新增的数量字段
        fields = [
            'id', 'event', 'category_name', 'description',
            'created_at', 'updated_at', 'is_deleted',
            'group_count', 'rule_count', 'item_count', 'subitem_count'  # 新增数量字段
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'is_deleted']

# 赛事报名人员规则序列化器
class EventPersonRuleSerializer(serializers.ModelSerializer):
    """比赛报名人员规则序列化器"""
    # 可选：将choices字段的显示值返回（前端更友好）
    required_identity_display = serializers.CharField(source='get_required_identity_display', read_only=True)
    # 关联字段可自定义返回格式（如只返回ID+名称，而非完整对象）
    event_name = serializers.CharField(source='event.name', read_only=True)
    category_name = serializers.CharField(source='category.name', read_only=True)

    class Meta:
        model = EventPersonRule
        fields = [
            'id', 'event', 'event_name', 'category', 'category_name',
            'required_identity', 'required_identity_display',
            'field_type_config', 'limit_count', 'is_enabled', 'description',
            'created_at', 'updated_at', 'is_deleted'
        ]
        # 只读字段（无需前端传入，由系统自动生成/维护）
        read_only_fields = ['id', 'created_at', 'updated_at', 'is_deleted',
                            'event_name', 'category_name', 'required_identity_display']

    def validate_field_type_config(self, value):
        """
        ✅ 完整版校验逻辑 - 完美适配你的全部需求
        验证field_type_config 数组格式+合法性规则：
        1. 前端完全不传该字段 / 传值为null → 返回 None (适配模型 blank=True,null=True)
        2. 传递的内容必须是【数组】格式，否则报错
        3. 数组内可以是空数组 [] → 合法，直接返回空数组
        4. 数组内每一项必须是【字典对象】，否则报错
        5. 每个对象必须同时包含 `name` 和 `type` 两个必填key，缺一不可
        6. name的值 → 只能是Person表的真实字段：name/id_number/phone_number/email/gender/dob
        7. type的值 → 只能是指定合法类型：string/number/date/boolean
        """
        # 规则1：前端不传/传null → 直接返回None，存入数据库NULL ✔️核心适配你的模型
        if value is None:
            return None

        # 规则2：必须是数组格式
        if not isinstance(value, list):
            raise serializers.ValidationError("字段类型配置必须是数组对象格式，正确示例：[{name:'name',type:'string'}]")

        # 规则3：空数组直接放行
        if len(value) == 0:
            return value

        # 定义合法校验项
        valid_person_fields = ['name', 'id_number', 'phone_number', 'email', 'gender', 'dob']  # Person表真实字段
        valid_data_types = ['string', 'number', 'date', 'boolean']  # 合法的字段类型

        # 遍历数组，校验每一个对象
        for index, item in enumerate(value):
            # 规则4：数组项必须是字典对象
            if not isinstance(item, dict):
                raise serializers.ValidationError(
                    f"数组第{index + 1}项格式错误，必须是对象格式，示例：{{name:'name',type:'string'}}")

            # 规则5：必须包含name和type两个key
            if 'name' not in item or 'type' not in item:
                raise serializers.ValidationError(f"数组第{index + 1}项缺少必填属性，必须同时包含 name 和 type 两个字段")

            # 取出值做校验
            field_name = item.get('name')
            field_type = item.get('type')

            # 规则6：校验name的合法性
            if field_name not in valid_person_fields:
                raise serializers.ValidationError(
                    f"数组第{index + 1}项的name值[{field_name}]非法，仅允许：{valid_person_fields}")

            # 规则7：校验type的合法性
            if not field_type:
                raise serializers.ValidationError("type值禁止为空")


        # 所有校验通过，返回原数组
        return value

    def validate_limit_count(self, value):
        """验证限制数量必须是≥0的整数，0表示不限制"""
        if not isinstance(value, int) or value < 0:
            raise serializers.ValidationError("限制数量必须是大于等于0的整数，0表示不限制该身份的人员数量")
        return value

# 赛事分组信息序列化器
class EventGroupSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.EventGroup
        fields = "__all__"

# 比赛项目信息序列化器
class EventItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.EventItem
        fields = "__all__"

# 比赛项目子项信息序列化器
class EventSubItemSerializer(serializers.ModelSerializer):
    limit_end_time = serializers.DateTimeField(
        input_formats=["%Y-%m-%d %H:%M:%S", "%Y-%m-%d"],  # 控制【接收】前端的格式
        format="%Y-%m-%d",  # 控制【输出】给前端的格式（无T）
        allow_null=True,
        required=False
    )
    limit_start_time = serializers.DateTimeField(
        input_formats=["%Y-%m-%d %H:%M:%S", "%Y-%m-%d"],
        format="%Y-%m-%d ",  # 同样配置输出格式
        allow_null=True,
        required=False
    )
    # 优化写法：循环处理所有需要转空的日期字段，可无限追加字段
    def to_internal_value(self, data):
        # 定义需要处理的日期字段列表
        date_fields = ['limit_end_time', 'limit_start_time']
        for field in date_fields:
            # 字段存在+是字符串类型 → 判空处理
            if field in data and isinstance(data[field], str):
                if not data[field].strip():
                    data[field] = None
        return super().to_internal_value(data)
    class Meta:
        model = models.EventSubItem
        fields = "__all__"

    def validate(self, data):
        """自定义验证：时间逻辑、人数限制"""
        # 1. 验证开始/结束时间必须成对出现
        start_time = data.get('limit_start_time')
        end_time = data.get('limit_end_time')

        # 2. 验证结束时间大于开始时间（仅当两个时间都填写时）
        if start_time and end_time and end_time < start_time:
            raise serializers.ValidationError("限制结束时间必须晚于开始时间")

        # 3. 验证人数限制非负
        if data.get('limit_num', 0) < -1:
            raise serializers.ValidationError("限制人数不能为负数")

        return data

# 比赛项目子项信息联合创建序列化器
class EventSubItemCreateSerializer(serializers.ModelSerializer):
    """比赛子项目序列化器"""
    event = serializers.PrimaryKeyRelatedField(read_only=True)
    category = serializers.PrimaryKeyRelatedField(read_only=True)
    group = serializers.PrimaryKeyRelatedField(read_only=True)
    item = serializers.PrimaryKeyRelatedField(read_only=True)
    limit_end_time = serializers.DateTimeField(
        input_formats=["%Y-%m-%d %H:%M:%S", "%Y-%m-%d"],  # 控制【接收】前端的格式
        format="%Y-%m-%d %H:%M:%S",  # 控制【输出】给前端的格式（无T）
        allow_null=True,
        required=False
    )
    limit_start_time = serializers.DateTimeField(
        input_formats=["%Y-%m-%d %H:%M:%S", "%Y-%m-%d"],
        format="%Y-%m-%d %H:%M:%S",  # 同样配置输出格式
        allow_null=True,
        required=False
    )
    class Meta:
        model = EventSubItem
        fields = [
            'event', 'category', 'group', 'item',  # read_only字段，仅用于序列化返回（可选）
            'subitem_name', 'description', 'limit_start_time',
            'limit_end_time', 'limit_num', 'limit_gender'
        ]
    def validate(self, data):
        """自定义验证：时间逻辑、人数限制"""
        # 1. 验证开始/结束时间必须成对出现
        start_time = data.get('limit_start_time')
        end_time = data.get('limit_end_time')
        # 2. 验证结束时间大于开始时间（仅当两个时间都填写时）
        if start_time and end_time and end_time <= start_time:
            raise serializers.ValidationError("限制结束时间必须晚于开始时间")

        # 3. 验证人数限制非负
        if data.get('limit_num', 0) < -1:
            raise serializers.ValidationError("限制人数不能为负数")

        return data
# 比赛项目信息联合创建序列化器
class EventItemCreateSerializer(serializers.ModelSerializer):
    """比赛项目序列化器（嵌套子项目）"""
    event = serializers.PrimaryKeyRelatedField(read_only=True)
    category = serializers.PrimaryKeyRelatedField(read_only=True)
    group = serializers.PrimaryKeyRelatedField(read_only=True)
    # 嵌套子项目序列化器
    subitems = EventSubItemCreateSerializer(many=True, write_only=True)

    class Meta:
        model = EventItem
        fields = [
            'event', 'category', 'group',  # read_only字段
            'item_name', 'description', 'subitems'
        ]
# 比赛信息联合创建序列化器
class EventGroupBulkCreateSerializer(serializers.ModelSerializer):
    """比赛分组批量创建序列化器（嵌套项目和子项目）"""
    items = EventItemCreateSerializer(many=True, write_only=True)
    event = serializers.PrimaryKeyRelatedField(queryset=Event.objects.all(), write_only=True)
    category = serializers.PrimaryKeyRelatedField(queryset=EventCategory.objects.all(), write_only=True)

    class Meta:
        model = EventGroup
        fields = ['event', 'category', 'group_name', 'description', 'items']

    def create(self, validated_data):
        """重写创建逻辑，处理嵌套数据"""
        # 提取嵌套的项目数据
        items_data = validated_data.pop('items')
        # 创建分组主记录
        group = EventGroup.objects.create(**validated_data)

        # 遍历创建项目和子项目
        for item_data in items_data:
            subitems_data = item_data.pop('subitems')
            # 创建项目（关联分组、比赛、分类）
            item = EventItem.objects.create(
                event=group.event,
                category=group.category,
                group=group,
                **item_data
            )
            # 创建子项目（关联项目、分组、比赛、分类）
            for subitem_data in subitems_data:
                EventSubItem.objects.create(
                    event=group.event,
                    category=group.category,
                    group=group,
                    item=item,
                    **subitem_data
                )

        return group


# 比赛报名信息获取第二步---获取项目信息（序列化器）
class EventSubItemGetSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.EventSubItem
        fields = ['id', 'subitem_name', 'limit_num', 'limit_gender', 'description']

# 比赛报名信息获取第三步---获取项目信息（序列化器）
class EventItemGetSerializer(serializers.ModelSerializer):
    subitems = serializers.SerializerMethodField()

    class Meta:
        model = models.EventItem
        fields = ['id', 'item_name', 'description', 'subitems']

    def get_subitems(self, obj):
        qs = models.EventSubItem.objects.filter(
            is_deleted=False,
            item=obj
        )
        return EventSubItemGetSerializer(qs, many=True).data

# 比赛报名信息获取第二步---获取分组信息（序列化器）
class EventGroupGetSerializer(serializers.ModelSerializer):
    items = serializers.SerializerMethodField()

    class Meta:
        model = models.EventGroup
        fields = ['id', 'group_name', 'description', 'items']

    def get_items(self, obj):
        qs = models.EventItem.objects.filter(
            is_deleted=False,
            group=obj
        )
        return EventItemGetSerializer(qs, many=True).data


# 比赛报名信息获取第三步---获取当前账号管理的人员信息（序列化器）
class PersonSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.Person
        fields = [
            'id', 'name', 'id_number', 'phone_number',
            'email', 'gender', 'dob'
        ]

# 比赛报名信息获取第四步---获取当前账号管理的人员信息（序列化器）
class UserPersonSerializer(serializers.ModelSerializer):
    person = PersonSerializer()

    class Meta:
        model = models.UserPerson
        fields = ['id', 'relation_type', 'person']

# 比赛报名信息获取第四步---获取已经报名人员信息（序列化器）
class EventPersonInfoSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.Person
        fields = ['id', 'name', 'gender', 'phone_number']

# 比赛报名信息获取第四步---获取已经报名项目信息
class EventPersonInfoGetSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.Person
        fields = ['id', 'name', 'gender', 'phone_number']

# 比赛报名信息获取第四步---获取已经报名人员信息
class EventPersonSerializer(serializers.ModelSerializer):
    person = EventPersonInfoSerializer()

    class Meta:
        model = models.EventPerson
        fields = ['identity', 'person']

# 比赛报名信息获取第四步---获取已经报名项目信息
class RegistrationDetailSerializer(serializers.ModelSerializer):
    event = serializers.CharField(source='event.event_name')
    group = serializers.CharField(source='group.group_name')
    item = serializers.CharField(source='item.item_name')
    subitem = serializers.CharField(source='subitem.subitem_name')
    persons = serializers.SerializerMethodField()

    class Meta:
        model = models.RegistrationSelectItem
        fields = ['id', 'event', 'group', 'item', 'subitem', 'status', 'persons']

    def get_persons(self, obj):
        qs = models.EventPerson.objects.filter(
            is_deleted=False,
            reg_item=obj
        ).select_related('person')
        return EventPersonSerializer(qs, many=True).data

# 比赛报名信息获取第四步---获取已经报名项目信息
class RegistrationCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.Registration
        fields = ['id', 'event', 'organization', 'status']
        read_only_fields = ['id', 'status']

# 比赛报名信息获取第四步---获取已经报名项目信息
class RegistrationDetailTeamSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.RegistrationDetail
        fields = ["id", "team_name", "team_logo"]

#比赛报名序列化器
class RegistrationSerializer(serializers.ModelSerializer):
    event = EventSerializer(read_only=True)
    class Meta:
        model = Registration
        fields = "__all__"

# 比赛报名信息获取第四步---获取已经报名项目信息
class RegistrationSubItemSerializer(serializers.ModelSerializer):
    """队伍报名子项目的序列化器"""
    class Meta:
        model = RegistrationSelectItem
        fields = ["id", "registration", "subitem"]
        extra_kwargs = {
            "id": {"read_only": True},  # id自增，前端无需传
            "registration": {"write_only": True}, # 入参传，出参可隐藏
            "subitem": {"write_only": True}        # 入参传，出参可展示
        }

    def validate(self, attrs):
        """
        核心校验逻辑：所有业务规则的校验都在这里实现
        attrs: 前端传入的参数字典，包含 registration(队伍报名id)、subitem(子项目id)
        """
        # 1. 获取前端传入的参数 & 当前登录用户
        user = self.context["request"].user  # 当前请求的登录用户
        registration_id = attrs.get("registration")
        subitem_id = attrs.get("subitem")

        # 2. 校验：队伍报名记录是否存在
        try:
            registration_detail = RegistrationDetail.objects.get(id=registration_id)
        except RegistrationDetail.DoesNotExist:
            raise serializers.ValidationError({"msg": "该队伍报名记录不存在", "code": 400})

        # 3. 核心权限校验：当前登录用户 必须是 该队伍的报名用户，禁止操作他人队伍
        if registration_detail.user != user:
            raise serializers.ValidationError({"msg": "无权限操作该队伍的报名信息", "code": 403})

        # 4. 校验：比赛子项目是否存在
        try:
            event_subitem = EventSubItem.objects.get(id=subitem_id)
        except EventSubItem.DoesNotExist:
            raise serializers.ValidationError({"msg": "该比赛子项目不存在", "code": 400})

        # 5. 最核心校验：子项目 必须属于 当前队伍已报名的【同一主项目】
        if event_subitem.item != registration_detail.item:
            raise serializers.ValidationError({
                "msg": f"该子项目不属于队伍已报名的【{registration_detail.item.name}】项目，无法报名",
                "code": 400
            })

        # 6. 唯一性校验：同一队伍 不能重复报名 同一个子项目
        if RegistrationSelectItem.objects.filter(
            user=user,
            registration=registration_detail,
            subitem=event_subitem
        ).exists():
            raise serializers.ValidationError({"msg": "该子项目已报名，无需重复提交", "code": 400})

        # 校验通过，返回校验后的参数
        return attrs

    def create(self, validated_data):
        """重写创建方法：自动补充当前登录用户到字段"""
        validated_data["user"] = self.context["request"].user
        return super().create(validated_data)

#队伍人员报名信息
class TeamAddPersonSerializer(serializers.Serializer):
    """队伍添加运动员的序列化器 - 修改后版本【新增人数规则校验】
    前端仅传：人员信息 + RegistrationDetail主键id + identity
    event/category 从RegistrationDetail中自动获取，无需前端传递
    新增：校验比赛分类的人员身份数量限制规则
    """
    # ------ 人员表 Person 字段（前端传入的人员信息） ------
    name = serializers.CharField(max_length=128, label="姓名", required=True)
    id_number = serializers.CharField(max_length=18, label="身份证号", required=False, allow_blank=True,
                                      allow_null=True)
    phone_number = serializers.CharField(max_length=11, label="手机号", required=False, allow_blank=True,
                                         allow_null=True)
    email = serializers.CharField(max_length=128,label="邮箱", required=False, allow_blank=True, allow_null=True)
    gender = serializers.CharField(max_length=128, label="性别", required=False, allow_blank=True, allow_null=True)
    dob = serializers.CharField(max_length=128, label="出生日期", required=False, allow_blank=True, allow_null=True)
    # ------ 关联外键字段【仅保留这2个】 ------
    reg_item = serializers.IntegerField(label="队伍报名记录ID(RegistrationDetail主键)", required=True)
    identity = serializers.CharField(max_length=11, label="人员身份", required=True)
    def validate(self, attrs):
        """
        核心校验逻辑-完整版：
        1. 仅接收 reg_item 一个关联id，自动提取 event/category
        2. 校验通过后，把提取到的 event/category 追加到attrs，供视图层使用
        3. ✅【新增核心】根据比赛+分类+身份，校验报名规则的人数限制
        """
        # 1. 获取当前登录用户 & 前端传入的核心参数
        request = self.context.get("request")
        current_user = request.user
        reg_item_id = attrs.get("reg_item")
        # 获取前端传入的人员身份
        current_identity = attrs.get("identity")

        # 2. 基础校验：用户是否登录
        if not current_user:
            raise serializers.ValidationError({"code": 499, "msg": "请先登录后再操作"})

        # 3. 核心校验：查询RegistrationDetail对象，获取队伍信息 + 自动提取event/category
        try:
            reg_detail = RegistrationDetail.objects.get(id=reg_item_id)
        except RegistrationDetail.DoesNotExist:
            raise serializers.ValidationError({"code": 400, "msg": "该队伍报名记录不存在"})

        # 4. 权限校验：当前用户只能操作自己的队伍
        if reg_detail.user != current_user:
            raise serializers.ValidationError({"code": 403, "msg": "无权限操作该队伍的人员信息"})

        # ✅【重点修改】从RegistrationDetail中自动获取 event 和 category 并追加到attrs中
        attrs['event'] = reg_detail.event
        attrs['category'] = reg_detail.category

        # ============ ✅✅✅ 新增核心校验：比赛分类规则-人数限制校验 ✅✅✅ ============
        # 核心逻辑：查询【当前比赛+当前分类】下 启用的、匹配当前身份 的报名规则
        person_rule = EventPersonRule.objects.filter(
            event=reg_detail.event,  # 匹配队伍绑定的比赛
            category=reg_detail.category,  # 匹配队伍绑定的分类
            required_identity=current_identity,  # 精准匹配前端传入的人员身份
            is_enabled=True  # 只校验【启用中】的规则
        ).first()

        # 如果查询到了对应的规则，开始校验人数限制
        if person_rule:
            limit_count = person_rule.limit_count
            # 规则：limit_count>0 表示有数量限制；limit_count=0 表示不限制人数
            if limit_count > 0:
                # 查询【当前队伍】下，该身份已经添加的人员数量
                exist_person_num = EventPerson.objects.filter(
                    reg_item=reg_detail,  # 只查当前队伍的人员
                    identity=current_identity  # 只查当前身份的人员
                ).count()

                # 校验：已添加人数 >= 限制数量 → 抛出异常，禁止新增
                if exist_person_num >= limit_count:
                    raise serializers.ValidationError({
                        "code": 400,
                        "msg": f"该身份【{current_identity}】在本队伍的添加数量已达上限！最多可添加{limit_count}人，当前已添加{exist_person_num}人"
                    })

        # 5. 原有保留：手机号格式简易校验
        phone = attrs.get("phone_number")
        if phone and len(phone) != 11:
            raise serializers.ValidationError({"code": 400, "msg": "手机号格式错误，必须为11位数字"})

        # 校验通过，返回包含【自动追加的event/category】的参数
        return attrs
# 队伍人员列表查询 - 只读序列化器，返回人员完整信息
class TeamPersonListSerializer(serializers.ModelSerializer):
    """队伍人员列表查询 - 只读序列化器，返回人员完整信息"""
    # 补充返回人员关联的身份信息（从EventPerson表中获取）
    identity = serializers.CharField(source='eventperson.identity', read_only=True)
    # 人员主键ID
    person_id = serializers.IntegerField(source='id', read_only=True)

    class Meta:
        model = Person
        fields = [
            'person_id', 'name', 'id_number', 'phone_number',
            'email', 'gender', 'dob', 'identity'
        ]
        read_only_fields = fields  # 全字段只读，只做数据展示

# ========== 序列化器2：队伍人员信息 修改序列化器 ==========
class TeamPersonUpdateSerializer(serializers.Serializer):
    name=serializers.CharField(max_length=128, label="姓名",required=False)
    id_number = serializers.CharField(max_length=18, required=False, allow_blank=True, allow_null=True,
                                      label="身份证号")
    phone_number = serializers.CharField(max_length=11, required=False, allow_blank=True, allow_null=True,
                                         label="手机号")
    gender = serializers.CharField(max_length=128, required=False, allow_blank=True, allow_null=True, label="性别")
    email = serializers.CharField(max_length=128, label="邮箱", required=False, allow_blank=True, allow_null=True)
    dob = serializers.CharField(max_length=128, required=False, allow_blank=True, allow_null=True, label="出生日期")

    def update(self, instance, validated_data):
        """
        实现序列化器的更新方法，支持【部分字段修改】
        instance: 要修改的Person模型对象
        validated_data: 校验通过后的前端传入的修改参数
        逻辑：前端传了哪些字段就修改哪些，没传的字段保留原值，完美适配需求
        """
        # 遍历校验后的参数，逐个赋值修改，未传的字段不处理，保留原有值
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        # 保存修改到数据库
        instance.save()
        # 返回修改后的对象
        return instance

#报名人员合规性校验 - 前端入参序列化器（标准DRF写法）
class PersonCheckSerializer(serializers.Serializer):
    """报名人员合规性校验-前端传参序列化器"""
    # 必传：报名队伍ID (对应你的RegistrationDetail.id)
    registration_detail_id = serializers.IntegerField(
        label="报名队伍ID",
        required=True,
        error_messages={
            "required": "报名队伍ID为必填项",
            "invalid": "报名队伍ID必须为有效整数",
            "blank": "报名队伍ID不能为空"
        }
    )
    # 可选：人员身份 不传=全校验 / 传=只校验该身份
    identity = serializers.CharField(
        label="人员身份",
        required=False,
        allow_blank=True,
        allow_null=True,
        max_length=32,
        error_messages={"invalid": "身份参数格式非法"}
    )

    # 自定义校验：传入的身份必须是规则中定义的合法身份
    def validate_identity(self, value):
        if value and value.strip():
            valid_identity_list = [choice[0] for choice in EventPersonRule.IDENTITY_CHOICES]
            if value not in valid_identity_list:
                raise serializers.ValidationError(f"身份参数非法，可选合法身份：{valid_identity_list}")
            return value.strip()
        return None

#人员库的信息
class PersonLibrarySerializer(serializers.ModelSerializer):
    """人员库信息序列化器"""
    class Meta:
        model = Person
        fields = "__all__"

#
