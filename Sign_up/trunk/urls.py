from django.urls import path
from . import views
from rest_framework.routers import DefaultRouter
from rest_framework_jwt.views import obtain_jwt_token

urlpatterns = [
    # Cos桶接口
    path('moment/', views.MomentAPIView.as_view()),
    # ================= 登录认证 =================
    path('user/login/', views.UserLogin.as_view()),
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
    # ================= 创建比赛:检测用户当前步骤=================
    path('event/check/', views.EventProgressCheckView.as_view()),
    # ================= 获取比赛报名统计信息 =================
    path('event/registration/statistics/', views.EventRegistrationStatisticsAPIView.as_view()),
    # ================= 获取所有已经发布的比赛列表 =================
    path('event/list/', views.EventListAPIView.as_view()),
    # ================= 报名第一步：获取比赛分组 =================
    path('registration/group/', views.EventRegistrationGroupAPIView.as_view()),
    # ================= 报名第二步：获取分组-项目-子项目 =================
    path('registration/items/', views.EventRegistrationAPIView.as_view()),
    # ================= 报名第三步：获取当前账号可管理人员 =================
    path('registration/persons/', views.EventRegistrationPersonAPIView.as_view()),
    # ================= 报名第四步：获取已报名项目 =================
    path('registration/detail/', views.EventRegistrationDetailAPIView.as_view()),
    # ================= 报名第一步：创建报名主表 =================
    path('registration/create/', views.RegistrationAPIView.as_view()),
    # 报名第二步：创建 / 获取队伍信息
    path('registration/team/', views.RegistrationDetailAPIView.as_view()),
    # ================= 比赛报名创建---创建领队、教练、等信息-单独接口() =================
    path('person/create/', views.PersonCreateAPIView.as_view()),

]

router = DefaultRouter()
# router.register('api/user', views.UserLogin)
urlpatterns += router.urls
