from django.urls import path
from . import views
from rest_framework.routers import DefaultRouter
from rest_framework_jwt.views import obtain_jwt_token

urlpatterns = [
    # Cos桶接口
    path('moment/', views.MomentAPIView.as_view()),
    # ================= 登录认证 =================
    path('user/login/', views.UserLogin.as_view()),
    #用户修改用户信息
    path('user/info/', views.UserInfoApi.as_view()),
    #用户信息修改（all）
    path('user/info/all/', views.UserInfoAllApi.as_view()),
    # token换取用户信息
    path('TokenApi/', views.UserInfoApiByToken.as_view()),
    # ================= 首页 =================
    path('index/info/', views.IndexInfo.as_view()),
    # ================= 创建比赛第一步：比赛基本信息 =================
    path('event/', views.EventAPIView.as_view()),
    # ================= 创建比赛第二步：比赛分类 =================
    path('event/category/', views.EventCategoryAPIView.as_view()),
    # ================= 创建比赛第三步：比赛规则 =================
    path('event/PersonRule/', views.EventPersonRuleAPIView.as_view()),
    # ================= 创建比赛第四步：比赛分组 =================
    path('event/group/', views.EventGroupAPIView.as_view()),
    # ================= 创建比赛第五步：比赛项目 =================
    path('event/item/', views.EventItemAPIView.as_view()),
    # ================= 创建比赛第六步：比赛子项目 =================
    path('event/subitem/', views.EventSubItemAPIView.as_view()),
    #校验比赛分组规则的合规性
    path('event/rule/verify/', views.EventRuleVerifyAPIView.as_view()),
    #获取分组-项目-子项目联合数据
    path('event/GroupItem/', views.EventGroupItemAPIView.as_view()),
    #比赛联合数据检验
    path('event/GroupItem/verify/', views.EventGroupItemCheckAPIView.as_view()),
    #比赛项目发布前的检验
    path('event/item/verify/', views.CheckEventCompleteAPI.as_view()),
    # ================= 创建比赛:检测用户当前步骤=================
    path('event/check/', views.EventProgressCheckView.as_view()),
    # ================= 获取比赛报名统计信息 =================
    path('event/registration/statistics/', views.EventRegistrationStatisticsAPIView.as_view()),
    # ================= 获取所有已经发布的比赛列表 =================
    path('event/list/', views.EventListAPIView.as_view()),
    #获取历史比赛列表
    path('event/history/list/', views.EventHistoryListAPIView.as_view()),
    # ================= 报名第一步：获取比赛分组 =================
    path('registration/group/', views.EventRegistrationGroupAPIView.as_view()),
    # ================= 报名第二步：获取分组-项目-子项目 =================
    path('registration/items/', views.EventRegistrationAPIView.as_view()),
    # ================= 报名第三步：获取当前账号可管理人员 =================
    path('registration/persons/', views.EventRegistrationPersonAPIView.as_view()),
    # ================= 报名第四步：获取已报名项目 =================
    path('registration/detail/', views.EventRegistrationDetailAPIView.as_view()),
    #校验接口，校验当前比赛存在并可以报名，以及是否已有报名记录
    path('registration/check/', views.RegistrationVerifyAPIView.as_view()),
    # ================= 报名第一步：创建报名主表 =================
    path('registration/create/', views.RegistrationAPIView.as_view()),
    #获取比赛三级级联的数据（分类-分组-项目）
    path('registration/cascade/', views.RegistrationGetThreeLevelAPIView.as_view()),
    # 报名第二步：创建 / 获取队伍信息
    path('registration/team/', views.RegistrationDetailAPIView.as_view()),
    #根据队伍获取相关人员配置规则
    path('registration/team/rule/', views.RegistrationTeamPersonAPIView.as_view()),
    #校验报名身份信息的合规性
    path('registration/team/rule/verify/', views.TeamPersonComplianceCheckAPIView.as_view()),
    # #子项目管理
    # path('registration/subitem/', views.TeamSubItemCRUDApiView.as_view()),
    #子项目提交相关音频文件
    path('RegistrationSelectItemApi/', views.TeamSubItemAudioAPIView.as_view()),
    # #请求对应队伍已报名的子项目列表
    # path('registration/team/subitem/', views.TeamSubItemListAPIView.as_view()),
    #队伍-子项目人员管理
    path('registration/team/subitem/person/', views.TeamSubItemPersonAPIView.as_view()),
    #报名最终校验接口
    path('registration/verify/', views.RegistrationFinalVerifyAPIView.as_view()),
    #根据比赛ID请求比赛基础信息以及比赛所属子项目列表
    path('registration/info/', views.RegistrationInfoAPIView.as_view()),
    #获取首页和轮播图比赛数据
    path('HomeCarouselAPI/', views.HomeCarouselAPIView.as_view()),
    ##获取报名比赛数量，报名比赛已结束数量，比赛获奖数量
    path('EventRegistrationCountAPI/', views.EventRegistrationCountAPIView.as_view()),
    #校验当前用户是否拥有邮箱
    path('UserEmailVerifyAPI/', views.UserEmailVerifyAPIView.as_view()),
    #用户对比赛的收藏的CRUD
    path('UserCollectionAPI/', views.UserCollectionAPIView.as_view()),
    #用户获奖记录获取
    path('UserAwardAPI/', views.UserAwardedAPIView.as_view()),
    #检查单个子项目报名规则
    path('RegistrationSubItemRuleVerifyAPI/', views.CheckSingleSubItemAPIView.as_view()),
    #批量检查子项目报名规则
    path('CheckBatchSubItemAPI/', views.CheckBatchSubItemAPIView.as_view()),
    # ================= 比赛报名创建---创建领队、教练、等信息-单独接口() =================
    path('person/create/', views.PersonCreateAPIView.as_view()),
    #人员库CRUD
    path('person/', views.PersonAPIView.as_view()),
    #根据报名记录ID请求人员列表（分页），人员人数
    path('person/list/', views.PersonListByRegistrationIdView.as_view()),
    #根据子项目id请求人员列表
    path('person/subitem/', views.PersonListBySubItemIdView.as_view()),
    #队伍-子项目人员管理(新）
    path('registration/team/subitem/person/new/', views.TeamSubItemPersonNewAPIView.as_view()),
    #统计用户报名收费
    path('UserRegistrationChargeAPI/', views.UserRegistrationChargeAPIView.as_view()),
    #上传缴费凭证
    path('UserRegistrationReceiptsAPI/', views.UserRegistrationReceiptsAPIView.as_view()),
    #密钥管理
    path('RegistrationSecretAPI/', views.RegistrationSecretAPIView.as_view()),
    #密钥换取用户token和比赛id
    path('RegistrationSecretGetTokenAPI/', views.RegistrationSecretTokenAPIView.as_view()),
    #比赛数据汇总
    path('RegistrationSummaryAPI/', views.RegistrationSummaryAPIView.as_view()),
    #根据记录id获取对应报名记录的人员配置信息，报名基础信息，项目列表（以及对应的人员列表），缴费费用，缴费图片
    # path('RegistrationDetailAPI/', views.RegistrationDetailView.as_view()),
    #修改图片（群聊的）
    path('EventImageUpdateAPI/', views.EventImageUpdateAPIView.as_view()),
    #获取用户已报名的记录列表
    path('ExportEventAthletesAPI/', views.ExportEventAthletesAPIView.as_view()),
    #获取秩序册生成pdf
    path('event/pdf/',views.EventPDFView.as_view()),
    #生产docx文档
    path('RegistrationDetailAPI/', views.RegistrationDetaiTestlView.as_view()),

]

router = DefaultRouter()
# router.register('api/user', views.UserLogin)
urlpatterns += router.urls
